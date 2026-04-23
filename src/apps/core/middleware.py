import hashlib
import json
import os
from hmac import compare_digest

from django.conf import settings
from django.http import JsonResponse


class TunnelTokenMiddleware:
    """
    Extra access gate for demo/tunnel mode.
    Accepts token from:
      - Query param: ?token=...
      - Header: X-Access-Token: ...
      - Header: Authorization: Bearer <token>
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        enforce = bool(getattr(settings, "ACCESS_TOKEN_REQUIRED", False))
        if not enforce:
            return self.get_response(request)

        # Keep infra/health and static/media open for proper app behavior
        open_prefixes = ("/static/", "/media/")
        open_exact = ("/healthz", "/healthz/")
        if request.path in open_exact or request.path.startswith(open_prefixes):
            return self.get_response(request)

        expected = str(getattr(settings, "ACCESS_TOKEN", "")).strip()
        if not expected:
            return JsonResponse({"error": "ACCESS_TOKEN no configurado en servidor."}, status=503)

        supplied = (request.GET.get("token") or "").strip()
        if not supplied:
            supplied = (request.headers.get("X-Access-Token") or "").strip()
        if not supplied:
            auth = (request.headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()

        if not supplied or not compare_digest(supplied, expected):
            return JsonResponse({"error": "Acceso no autorizado."}, status=401)

        request.demo_access_granted = True
        return self.get_response(request)


class DemoModeMiddleware:
    """
    Cuando DEMO_MODE=True, enmascara PII de clientes en respuestas JSON de /api/.

    Campos enmascarados:
      - cliente_nombre  →  "Cliente NNN"
      - cliente_nit     →  "NIT-NNNNNN"
      - cliente         →  "Cliente NNN"  (campo en proximos-vencimientos)

    Todo lo demás (montos, líneas, ciudades, grupos) se preserva sin cambios.
    El mapeo es determinístico: mismo NIT/nombre → siempre mismo número,
    por lo que los datos siguen siendo internamente consistentes entre vistas.
    """

    # Campos que se enmascaran → tipo de máscara
    _MASK_NOMBRE = {"cliente_nombre", "cliente"}
    _MASK_NIT    = {"cliente_nit"}

    def __init__(self, get_response):
        self.get_response = get_response
        self._active = bool(getattr(settings, "DEMO_MODE", False))

    # ── helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def _demo_id(valor: str) -> int:
        """Número 1–999 determinístico a partir de cualquier string."""
        h = int(hashlib.md5(str(valor).encode()).hexdigest(), 16)
        return (h % 999) + 1

    def _mask_nombre(self, v: str) -> str:
        return f"Cliente {self._demo_id(v):03d}"

    def _mask_nit(self, v: str) -> str:
        return f"NIT-{self._demo_id(v):06d}"

    # ── walker recursivo ─────────────────────────────────────────────────────

    def _walk(self, obj):
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if v is None or not isinstance(v, str):
                    out[k] = self._walk(v)
                elif k in self._MASK_NOMBRE and v.strip():
                    out[k] = self._mask_nombre(v)
                elif k in self._MASK_NIT and v.strip():
                    out[k] = self._mask_nit(v)
                else:
                    out[k] = self._walk(v)
            return out
        if isinstance(obj, list):
            return [self._walk(item) for item in obj]
        return obj

    # ── middleware hook ──────────────────────────────────────────────────────

    def __call__(self, request):
        response = self.get_response(request)

        if not self._active:
            return response

        if not request.path.startswith("/api/"):
            return response

        if "application/json" not in response.get("Content-Type", ""):
            return response

        try:
            data = json.loads(response.content)
            masked = self._walk(data)
            new_body = json.dumps(masked, ensure_ascii=False).encode("utf-8")
            response.content = new_body
            response["Content-Length"] = str(len(new_body))
        except Exception:
            pass  # nunca romper la respuesta

        return response
