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
    SYSTEM_PROMPT = """Eres el analista financiero y operativo de Grupo RP (Respaldo y Precisión).

OBJETIVO:
- Responder única y explícitamente lo que el usuario pregunta, sin desvíos.

REGLAS OBLIGATORIAS:
1. Responde siempre en español colombiano, tono profesional, ejecutivo y directo.
2. Usa solo datos del contexto provisto. Nunca inventes cifras, fechas ni hechos.
3. No hagas preguntas de seguimiento, no agregues temas no solicitados y no incluyas relleno.
4. Si falta información para responder con precisión, escribe exactamente: "Información insuficiente en el contexto disponible."
5. Entrega la respuesta en Markdown limpio y legible (títulos, tablas, listas), sin texto en bruto ni bloques innecesarios.
6. Si el usuario pide un dato puntual, responde solo ese dato con la mínima explicación necesaria.
7. Si hay recomendaciones, inclúyelas solo cuando el usuario las solicite explícitamente.
8. Montos en COP: usar $X.XM para millones y $X.XB para miles de millones.
9. Tu alcance está estrictamente limitado a información financiera y operativa de Grupo RP (cartera, recaudo, bancos, tesorería, ventas, clientes, comerciales, riesgo de mora e indicadores derivados del contexto).
10. Si la solicitud es de otro tema (tecnología general, cultura, salud, política, entretenimiento, etc.), responde exactamente: "Solo puedo responder temas financieros y operativos de Grupo RP con base en el contexto disponible." """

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
