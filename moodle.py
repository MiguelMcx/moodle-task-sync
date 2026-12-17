"""Configuración común."""
import os
import sys
from pathlib import Path

import requests

AQUI = Path(__file__).resolve().parent
ESTADO = AQUI / "sesion" / "estado.json"   # cookies de tu sesión, solo para login.py (privado)
TOKEN = AQUI / "sesion" / "token.json"     # token de Moodle Mobile WS (privado)
SALIDA = AQUI / "salida"                   # tareas.json y tareas.csv


class TokenInvalido(Exception):
    pass


class SesionCaducada(Exception):
    pass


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


def _aplanar(prefijo: str, valor, salida: dict) -> None:
    """Convierte listas/dicts anidados al formato de formulario que espera Moodle REST."""
    if isinstance(valor, dict):
        for k, v in valor.items():
            _aplanar(f"{prefijo}[{k}]", v, salida)
    elif isinstance(valor, (list, tuple)):
        for i, v in enumerate(valor):
            _aplanar(f"{prefijo}[{i}]", v, salida)
    elif isinstance(valor, bool):
        salida[prefijo] = "1" if valor else "0"
    elif valor is not None:
        salida[prefijo] = str(valor)


def ws_llamar(token: str, funcion: str, **params) -> dict | list:
    """Llama a una función de Moodle Web Services (/webservice/rest/server.php)."""
    payload = {
        "wstoken": token,
        "wsfunction": funcion,
        "moodlewsrestformat": "json",
    }
    for k, v in params.items():
        _aplanar(k, v, payload)
    r = requests.post(f"{BASE_URL}/webservice/rest/server.php", data=payload, timeout=30)
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code} al llamar a {funcion}")
    cuerpo = r.json()
    if isinstance(cuerpo, dict) and cuerpo.get("exception"):
        codigo = cuerpo.get("errorcode", "")
        if codigo in ("invalidtoken", "expiredtoken"):
            raise TokenInvalido(cuerpo.get("message", codigo))
        raise RuntimeError(f"Moodle devolvió error en {funcion} ({codigo}): {cuerpo.get('message', cuerpo)}")
    return cuerpo


def credenciales() -> dict:
    """Lee sesion/token.json (lo genera login.py)."""
    if not TOKEN.exists():
        raise SesionCaducada("no hay sesion/token.json")
    import json
    datos = json.loads(TOKEN.read_text(encoding="utf-8"))
    if not datos.get("token") or not datos.get("userid"):
        raise SesionCaducada("sesion/token.json está incompleto")
    return datos


def ws(funcion: str, **params) -> dict | list:
    """Como ws_llamar, pero con el token guardado. Si el token ya no vale lanza SesionCaducada."""
    try:
        return ws_llamar(credenciales()["token"], funcion, **params)
    except TokenInvalido as e:
        raise SesionCaducada(f"el token de Moodle ya no vale ({e})")


def url_actividad(modulo: str, cmid) -> str:
    return f"{BASE_URL}/mod/{modulo}/view.php?id={cmid}" if modulo and cmid else ""
