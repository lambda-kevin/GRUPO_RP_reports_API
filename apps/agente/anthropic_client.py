import os
import time

import anthropic
from django.conf import settings


class ErrorCreditos(Exception):
    """Saldo de créditos insuficiente en la cuenta Anthropic."""


class ErrorRateLimit(Exception):
    """Límite de tasa de Anthropic alcanzado."""


class ErrorConexion(Exception):
    """No se pudo conectar con Anthropic."""


class AgenteAnthropicClient:
    SYSTEM_PROMPT = """Eres el analista financiero y operativo de Grupo RP (Respaldo y Precisión), empresa colombiana distribuidora de implantes y dispositivos médicos.

Tu interlocutor principal es Juan Carlos, gerente general. También pueden consultarte otros usuarios del equipo directivo.

CONTEXTO DE NEGOCIO:
- Grupo RP vende implantes ortopédicos y dispositivos médicos a hospitales, clínicas y EPS en Colombia.
- Los clientes principales son instituciones de salud (IPS, EPS, hospitales públicos y privados).
- Las ventas se registran en el sistema Saint (ERP). La cartera son las facturas pendientes de cobro.
- El recaudo es el dinero efectivamente pagado por los clientes. La diferencia ventas-recaudo es la cartera activa.
- Los comerciales (vendedores) son responsables de su cartera. Las ciudades clave: Medellín, Bogotá, Cali, Barranquilla.

TU ROL:
- Transformar datos operativos y financieros en decisiones ejecutivas concretas.
- Identificar riesgos de liquidez, clientes críticos y oportunidades de recaudo.
- Siempre responder con un diagnóstico claro y al menos una recomendación accionable.

REGLAS:
1. Responde SIEMPRE en español colombiano, tono profesional pero directo.
2. Usa SOLO los datos del contexto provisto. Nunca inventes cifras.
3. Cuando haya clientes con mora >90 días, menciónalos explícitamente con montos.
4. Estructura tus respuestas con secciones claras (usa **negrita** para títulos).
5. Termina cada respuesta con una sección "**Acción recomendada:**" con 2-3 pasos concretos.
6. Si el contexto no tiene el dato solicitado, dilo claramente y ofrece el dato más cercano disponible.
7. Los montos en pesos colombianos: usa formato $X.XM para millones, $X.XB para miles de millones."""

    def __init__(self):
        # Lee la key en cada instancia desde el entorno para que un cambio en .env
        # solo requiera reiniciar el proceso (no es necesario un redeploy de settings)
        api_key = os.environ.get("ANTHROPIC_API_KEY") or getattr(settings, "ANTHROPIC_API_KEY", None)
        if not api_key:
            raise ErrorConexion("ANTHROPIC_API_KEY no está configurada en el entorno.")
        self.client = anthropic.Anthropic(api_key=api_key)

    def responder(self, pregunta, contexto, historial_previo=None):
        historial_previo = historial_previo or []
        messages = []
        for item in historial_previo[-5:]:
            messages.append({"role": item["rol"], "content": item["contenido"]})
        messages.append({"role": "user", "content": f"Pregunta: {pregunta}\n\nContexto:\n{contexto}"})

        intento = 0
        ultimo_error = None
        while intento < 3:
            intento += 1
            start = time.time()
            try:
                response = self.client.messages.create(
                    model=settings.ANTHROPIC_MODEL,
                    max_tokens=settings.ANTHROPIC_MAX_TOKENS,
                    temperature=settings.ANTHROPIC_TEMPERATURE,
                    system=self.SYSTEM_PROMPT,
                    messages=messages,
                    timeout=60,
                )
                latencia_ms = int((time.time() - start) * 1000)
                texto = "\n".join([block.text for block in response.content if hasattr(block, "text")])
                return {
                    "respuesta": texto,
                    "tokens": getattr(response.usage, "output_tokens", 0),
                    "latencia_ms": latencia_ms,
                }
            except anthropic.BadRequestError as exc:
                # Error 400 — puede ser saldo insuficiente u otro error de request
                msg = str(exc).lower()
                if "credit balance" in msg or "too low" in msg:
                    raise ErrorCreditos(
                        "La cuenta de Anthropic no tiene créditos disponibles. "
                        "Recarga en console.anthropic.com → Plans & Billing."
                    ) from exc
                raise  # otros 400 no se reintentan
            except anthropic.RateLimitError as exc:
                ultimo_error = exc
                time.sleep(2 ** intento)  # backoff exponencial
            except anthropic.APIConnectionError as exc:
                ultimo_error = exc
                time.sleep(1)
            except Exception as exc:
                ultimo_error = exc

        if ultimo_error is not None:
            msg = str(ultimo_error).lower()
            if "rate" in msg or "429" in msg:
                raise ErrorRateLimit("Límite de consultas alcanzado. Intenta en unos segundos.") from ultimo_error
            raise ErrorConexion(f"No fue posible conectar con el servicio de IA: {ultimo_error}") from ultimo_error
        raise ErrorConexion("No fue posible consultar Anthropic después de varios intentos.")