"""Configuración común."""
import os
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
ESTADO = AQUI / "sesion" / "estado.json"   # cookies de tu sesión (privado)
SALIDA = AQUI / "salida"                   # tareas.json y tareas.csv


def cargar_env() -> None:
    """Carga las variables de .env sin pisar las que ya existan en el entorno."""
    f = AQUI / ".env"
    if f.exists():
        for linea in f.read_text(encoding="utf-8").splitlines():
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                k, v = linea.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


cargar_env()

# Obligatoria: la dirección del Moodle de tu centro (en .env o como variable de entorno)
BASE_URL = os.environ.get("MOODLE_URL", "").rstrip("/")
if not BASE_URL:
    sys.exit("Falta MOODLE_URL. Ponla en .env (mira .env.example) o como variable de entorno.")
