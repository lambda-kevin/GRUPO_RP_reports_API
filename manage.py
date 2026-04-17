#!/usr/bin/env python
import os
import sys


def main():
    # src/ wrapper: add to path so "apps.*" and "config.*" imports resolve
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError("Django no esta instalado o no es accesible") from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()