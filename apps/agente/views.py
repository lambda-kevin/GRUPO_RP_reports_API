import logging
import random
from decimal import Decimal

from django.contrib.admin.views.decorators import staff_member_required
from django.contrib import messages
from django.conf import settings
from django.db.models import Count, Q, Sum
from django.core.mail import send_mail
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .engine import procesar_mensaje
from .models import ConfiguracionAgente, ConversacionAgente
from .whatsapp import WebhookWhatsApp
from apps.reporteria.models import LogEnvio, MetaSincronizacion, SnapBancos, SnapCartera

logger = logging.getLogger(__name__)


class WhatsAppWebhookView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        challenge = WebhookWhatsApp.verificar_webhook(request)
        if challenge is None:
            return Response(status=403)
        return HttpResponse(challenge)

    def post(self, request):
        if not settings.AGENTE_ENABLE_WHATSAPP:
            return Response({"ok": True, "detail": "Webhook inactivo por configuración"})
        WebhookWhatsApp.procesar_mensaje(request.data)
        return Response({"ok": True})


@method_decorator(staff_member_required, name="dispatch")
class AgenteChatAdminView(APIView):
    permission_classes = [IsAuthenticated]
    MAX_CONVERSACIONES_MOSTRAR = 6

    SALUDO_INICIAL_ESTATICO = (
        "Hola. Soy tu asistente y te ayudo a entender los datos del negocio de forma simple. "
        "Puedes preguntarme por bancos, cartera, ventas y estado del sistema."
    )

    PLACEHOLDER_SUGERENCIAS = [
        "Ejemplo: ¿Cuánto dinero entró hoy?",
        "Ejemplo: Dame un resumen de ventas.",
        "Ejemplo: ¿Qué producto se vendió más este mes?",
        "Ejemplo: Muéstrame gastos pendientes.",
        "Ejemplo: ¿Cómo va el recaudo por canal?",
        "Ejemplo: Clientes sin movimiento en los últimos 30 días.",
        "Ejemplo: ¿Hay diferencias en los bancos?",
        "Ejemplo: Ver envíos con error.",
    ]

    PROMPTS_SUGERIDOS = [
        "Resumen de bancos del último corte y riesgos principales.",
        "¿Qué bancos tienen más pagos sin identificar?",
        "¿Cómo está el estado general del sistema?",
        "¿Hay reportes fallidos hoy?",
        "¿Cuáles clientes tienen deuda crítica (más de 180 días)?",
        "¿Cuánto de la cartera está en riesgo alto o crítico?",
        "¿Qué clientes llevan más de 90 días sin pagar?",
        "Dame un resumen ejecutivo de cartera y bancos.",
    ]

    @staticmethod
    def _monto_corto(valor):
        monto = float(valor or 0)
        abs_monto = abs(monto)
        if abs_monto >= 1_000_000_000:
            return f"${monto / 1_000_000_000:.1f}B"
        if abs_monto >= 1_000_000:
            return f"${monto / 1_000_000:.1f}M"
        if abs_monto >= 1_000:
            return f"${monto / 1_000:.1f}K"
        return f"${monto:,.0f}".replace(",", ".")

    @staticmethod
    def _formato_hora(valor_dt):
        if not valor_dt:
            return "Sin dato"
        return timezone.localtime(valor_dt).strftime("%I:%M %p").lstrip("0")

    @staticmethod
    def _destinatario_principal():
        config = ConfiguracionAgente.objects.filter(activo=True).order_by("-updated_at").first()
        if config and config.destinatario_principal_ia:
            return config.destinatario_principal_ia
        return settings.JUAN_CARLOS_EMAIL or settings.ADMIN_EMAIL

    @staticmethod
    def _nombre_operador(request):
        nombre = (request.user.first_name or "").strip()
        return nombre or request.user.username

    @staticmethod
    def _modelo_ia_label():
        modelo = (settings.ANTHROPIC_MODEL or "").strip()
        if not modelo:
            return "Motor IA"
        if modelo.startswith("claude-"):
            return "Claude"
        return modelo

    @staticmethod
    def _conversaciones_queryset(request):
        base_qs = ConversacionAgente.objects.prefetch_related("mensajes").order_by("-created_at")
        if request.user.is_superuser:
            return base_qs
        return base_qs.filter(usuario_id=request.user.username)

    @staticmethod
    def _resumen_gerencial():
        fecha_corte = SnapBancos.objects.order_by("-fecha_corte").values_list("fecha_corte", flat=True).first()
        if not fecha_corte:
            return {
                "fecha_corte": None,
                "total_ingresos": 0,
                "total_identificados": 0,
                "total_no_identificados": 0,
                "total_transacciones": 0,
                "bancos_con_diferencia": 0,
                "ultimo_envio": None,
                "ingresos_fmt": "$0",
                "identificados_fmt": "$0",
                "no_identificados_fmt": "$0",
            }

        agregados = (
            SnapBancos.objects.filter(fecha_corte=fecha_corte).aggregate(
                total_ingresos=Sum("total_ingresos"),
                total_identificados=Sum("identificados"),
                total_no_identificados=Sum("no_identificados"),
                total_transacciones=Sum("cant_transacciones"),
                bancos_con_diferencia=Count("id", filter=Q(flag_cuadre=True)),
            )
            or {}
        )

        ultimo_envio = (
            LogEnvio.objects.filter(tipo_reporte="bancos_diario")
            .order_by("-created_at")
            .values("estado", "created_at", "destinatario")
            .first()
        )

        total_ingresos = agregados.get("total_ingresos") or Decimal("0")
        total_identificados = agregados.get("total_identificados") or Decimal("0")
        total_no_identificados = agregados.get("total_no_identificados") or Decimal("0")

        # CARTERA
        fecha_cartera = SnapCartera.objects.order_by("-fecha_corte").values_list("fecha_corte", flat=True).first()
        cartera_frescas = Decimal("0")
        cartera_atencion = Decimal("0")
        cartera_riesgo = Decimal("0")
        cartera_top_criticos = []
        if fecha_cartera:
            ag_c = SnapCartera.objects.filter(fecha_corte=fecha_cartera).aggregate(
                frescas=Sum("dias_1_30") + Sum("vigente"),
                atencion=Sum("dias_31_60"),
                riesgo=Sum("dias_61_90") + Sum("dias_91_180") + Sum("mas_180_dias"),
            )
            cartera_frescas = ag_c.get("frescas") or Decimal("0")
            cartera_atencion = ag_c.get("atencion") or Decimal("0")
            cartera_riesgo = ag_c.get("riesgo") or Decimal("0")
            cartera_top_criticos = list(
                SnapCartera.objects.filter(fecha_corte=fecha_cartera)
                .order_by("-total_deuda")[:3]
                .values("cliente_nombre", "total_deuda")
            )

        return {
            "fecha_corte": fecha_corte,
            "total_ingresos": total_ingresos,
            "total_identificados": total_identificados,
            "total_no_identificados": total_no_identificados,
            "total_transacciones": agregados.get("total_transacciones") or 0,
            "bancos_con_diferencia": agregados.get("bancos_con_diferencia") or 0,
            "ultimo_envio": ultimo_envio,
            "ingresos_fmt": AgenteChatAdminView._monto_corto(total_ingresos),
            "identificados_fmt": AgenteChatAdminView._monto_corto(total_identificados),
            "no_identificados_fmt": AgenteChatAdminView._monto_corto(total_no_identificados),
            "cartera_fecha_corte": fecha_cartera,
            "cartera_frescas_fmt": AgenteChatAdminView._monto_corto(cartera_frescas),
            "cartera_atencion_fmt": AgenteChatAdminView._monto_corto(cartera_atencion),
            "cartera_riesgo_fmt": AgenteChatAdminView._monto_corto(cartera_riesgo),
            "cartera_top_criticos": cartera_top_criticos,
        }

    @staticmethod
    def _estado_sistema(resumen_gerencial):
        def estado_pipeline(nombre, palabras_clave):
            consulta = Q()
            for palabra in palabras_clave:
                consulta |= Q(pipeline_nombre__icontains=palabra)

            meta = (
                MetaSincronizacion.objects.filter(consulta)
                .order_by("-ultima_ejecucion_ok", "-estado")
                .first()
            )
            if not meta:
                return {"nombre": nombre, "estado": "sin dato", "hora": "Sin dato", "nivel": "warn"}

            estado = (meta.estado or "").lower()
            nivel = "ok" if estado == "ok" else "error" if estado == "error" else "warn"
            return {
                "nombre": nombre,
                "estado": estado or "sin dato",
                "hora": AgenteChatAdminView._formato_hora(meta.ultima_ejecucion_ok),
                "nivel": nivel,
            }

        estado = [
            estado_pipeline("ETL bancos", ["bancos"]),
            estado_pipeline("ETL cartera", ["cartera"]),
        ]

        ultimo_email = (
            LogEnvio.objects.filter(canal="email", tipo_reporte="bancos_diario")
            .order_by("-created_at")
            .values("estado", "created_at")
            .first()
        )
        if ultimo_email:
            email_estado = (ultimo_email.get("estado") or "").lower()
            estado.append(
                {
                    "nombre": "Correo",
                    "estado": "entregado" if email_estado == "ok" else "rebotado",
                    "hora": AgenteChatAdminView._formato_hora(ultimo_email.get("created_at")),
                    "nivel": "ok" if email_estado == "ok" else "error",
                }
            )

        ultimo_whatsapp = (
            LogEnvio.objects.filter(canal="whatsapp", tipo_reporte="bancos_diario")
            .order_by("-created_at")
            .values("estado", "created_at")
            .first()
        )
        if ultimo_whatsapp:
            wa_estado = (ultimo_whatsapp.get("estado") or "").lower()
            estado.append(
                {
                    "nombre": "WhatsApp",
                    "estado": "entregado" if wa_estado == "ok" else "con novedad",
                    "hora": AgenteChatAdminView._formato_hora(ultimo_whatsapp.get("created_at")),
                    "nivel": "ok" if wa_estado == "ok" else "warn",
                }
            )

        return estado

    @staticmethod
    def _alertas_activas(resumen_gerencial, estado_sistema):
        alertas = []
        if resumen_gerencial.get("bancos_con_diferencia", 0) > 0:
            bancos = resumen_gerencial.get("bancos_con_diferencia")
            alertas.append(
                {
                    "titulo": "Diferencia de cuadre",
                    "descripcion": f"Se detectaron {bancos} bancos con diferencia. Revisar antes de las 9 AM.",
                    "nivel": "error",
                }
            )

        no_identificados = resumen_gerencial.get("total_no_identificados") or 0
        if no_identificados > 0:
            alertas.append(
                {
                    "titulo": "Ingresos sin cliente",
                    "descripcion": f"Hay {AgenteChatAdminView._monto_corto(no_identificados)} sin identificar en el último corte.",
                    "nivel": "warn",
                }
            )

        fallas = [item for item in estado_sistema if item.get("nivel") == "error"]
        if fallas:
            alertas.append(
                {
                    "titulo": "Pipeline con error",
                    "descripcion": f"{fallas[0]['nombre']} presenta estado {fallas[0]['estado']}.",
                    "nivel": "error",
                }
            )

        if not alertas:
            alertas.append(
                {
                    "titulo": "Sin alertas críticas",
                    "descripcion": "Todos los indicadores principales están dentro del rango esperado.",
                    "nivel": "ok",
                }
            )

        return alertas[:3]

    @staticmethod
    def _placeholder_dinamico():
        return random.choice(AgenteChatAdminView.PLACEHOLDER_SUGERENCIAS)

    @staticmethod
    def _prompts_rotados(cantidad=6):
        return random.sample(
            AgenteChatAdminView.PROMPTS_SUGERIDOS,
            min(cantidad, len(AgenteChatAdminView.PROMPTS_SUGERIDOS)),
        )

    def _contexto(self, request):
        conversaciones_qs = self._conversaciones_queryset(request)
        conv_id = request.GET.get("conv")
        created = False
        
        if conv_id:
            conversacion = conversaciones_qs.filter(id=conv_id).first()
            if not conversacion:
                conversacion = ConversacionAgente.objects.create(
                    usuario_id=request.user.username,
                    canal="web",
                    activa=True,
                )
                created = True
        else:
            conversacion = ConversacionAgente.objects.create(
                usuario_id=request.user.username,
                canal="web",
                activa=True,
            )
            created = True

        mensajes_chat = conversacion.mensajes.filter(deleted_at__isnull=True).order_by("created_at")[:80] if not created else []
        conversaciones = conversaciones_qs[: self.MAX_CONVERSACIONES_MOSTRAR]
        resumen = self._resumen_gerencial()
        estado_sistema = self._estado_sistema(resumen)
        alertas_activas = self._alertas_activas(resumen, estado_sistema)
        nombre_operador = self._nombre_operador(request)

        return {
            "conversacion_activa": conversacion,
            "conversacion_activa_id": str(conversacion.id),
            "mensajes_chat": mensajes_chat,
            "conversaciones": conversaciones,
            "resumen_gerencial": resumen,
            "estado_sistema": estado_sistema,
            "alertas_activas": alertas_activas,
            "nombre_operador": nombre_operador,
            "modelo_ia": self._modelo_ia_label(),
            "saludo_inicial": self.SALUDO_INICIAL_ESTATICO,
            "es_conversacion_nueva": created,
            "placeholder_dinamico": self._placeholder_dinamico(),
            "prompts_sugeridos": self._prompts_rotados(6),
        }

    def get(self, request):
        return render(request, "admin/agente_chat.html", self._contexto(request))

    def post(self, request, conversacion_id=None):
        pregunta = request.POST.get("pregunta", "").strip()
        if not pregunta:
            messages.warning(request, "Escribe una pregunta para consultar al agente.")
            return redirect(request.path)

        conversacion = None
        try:
            respuesta = procesar_mensaje(
                usuario_id=request.user.username,
                canal="web",
                texto=pregunta,
            )
            conversacion = ConversacionAgente.objects.filter(
                usuario_id=request.user.username,
                canal="web",
                activa=True,
            ).first()
            destinatario = self._destinatario_principal()
            if destinatario:
                try:
                    enviados = send_mail(
                        subject="Consulta IA - Panel Admin RP",
                        message=(
                            f"Usuario: {request.user.username}\n\n"
                            f"Pregunta:\n{pregunta}\n\n"
                            f"Respuesta:\n{respuesta}"
                        ),
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[destinatario],
                        fail_silently=False,
                    )
                    logger.info(
                        "Notificacion IA enviada por SMTP usuario=%s destinatario=%s enviados=%s",
                        request.user.username,
                        destinatario,
                        enviados,
                    )
                    messages.success(request, "Consulta procesada y enviada por correo.")
                except Exception:
                    logger.exception(
                        "Fallo envio SMTP de consulta IA usuario=%s destinatario=%s",
                        request.user.username,
                        destinatario,
                    )
                    messages.warning(
                        request,
                        "Consulta procesada, pero falló el envío por correo. Revisa configuración SMTP.",
                    )
            else:
                messages.success(request, "Consulta procesada.")
        except Exception as exc:
            messages.error(request, f"No fue posible procesar la consulta: {exc}")

        path = request.path
        if conversacion:
            path = f"{path}?conv={conversacion.id}"
        return redirect(path)


@method_decorator(staff_member_required, name="dispatch")
class ConversacionAgenteRenombrarView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, conv_id):
        try:
            conversaciones = ConversacionAgente.objects.all()
            if not request.user.is_superuser:
                conversaciones = conversaciones.filter(usuario_id=request.user.username)

            conversacion = conversaciones.get(id=conv_id)

            data = request.data if isinstance(request.data, dict) else request.POST
            nombre_nuevo = str(data.get("nombre", "")).strip()
            
            if not nombre_nuevo:
                return Response({"success": False, "error": "El nombre no puede estar vacío"}, status=400)
            
            conversacion.nombre = nombre_nuevo
            conversacion.save()
            
            return Response({
                "success": True,
                "mensaje": "Conversación renombrada exitosamente"
            })
        except ConversacionAgente.DoesNotExist:
            return Response({"success": False, "error": "Conversación no encontrada"}, status=404)
        except Exception as e:
            logger.error(f"Error renombrando conversación {conv_id}: {e}")
            return Response({"success": False, "error": str(e)}, status=500)


@method_decorator(staff_member_required, name="dispatch")
class ConversacionAgenteDeletarView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, conv_id):
        try:
            conversaciones = ConversacionAgente.objects.all()
            if not request.user.is_superuser:
                conversaciones = conversaciones.filter(usuario_id=request.user.username)

            conversacion = conversaciones.get(id=conv_id)
            conversacion.delete()
            
            return Response({
                "success": True,
                "mensaje": "Conversación eliminada exitosamente"
            })
        except ConversacionAgente.DoesNotExist:
            return Response({"success": False, "error": "Conversación no encontrada"}, status=404)
        except Exception as e:
            logger.error(f"Error eliminando conversación {conv_id}: {e}")
            return Response({"success": False, "error": str(e)}, status=500)