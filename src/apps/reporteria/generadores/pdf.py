from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.utils import timezone


def generar_pdf(template_name, context, output_path):
    from weasyprint import HTML

    logo_file = Path(settings.BASE_DIR) / "static" / "branding" / "grupo-rp-noback.png"
    report_context = {
        **context,
        "generado_at": timezone.now(),
        "empresa": "RP Dental S.A.S.",
        "logo_url": logo_file.resolve().as_uri() if logo_file.exists() else "",
    }
    html_content = render_to_string(template_name, report_context)
    out_path = Path(output_path)
    if not out_path.is_absolute():
        out_path = Path(settings.MEDIA_ROOT) / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html_content).write_pdf(str(out_path))
    return str(out_path)