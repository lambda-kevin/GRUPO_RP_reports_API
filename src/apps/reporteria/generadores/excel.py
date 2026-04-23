from pathlib import Path

from django.conf import settings


def generar_excel(df, output_path):
    out_path = Path(output_path)
    if not out_path.is_absolute():
        out_path = Path(settings.MEDIA_ROOT) / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_excel(out_path, index=False)
    return str(out_path)