import os
import sys
from pathlib import Path

# src/ is the PYTHONPATH root; add it so "apps.*" and "config.*" resolve
_src = Path(__file__).resolve().parent.parent
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()