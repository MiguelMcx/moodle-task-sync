"""Configuración común."""
import os
import sys
from pathlib import Path

import requests

AQUI = Path(__file__).resolve().parent
ESTADO = AQUI / "sesion" / "estado.json"   # cookies de tu sesión (privado)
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


def ws_llamar(token: str, funcion: str, cabeceras: dict | None = None, **params) -> dict | list:
    """Llama a una función de Moodle Web Services (/webservice/rest/server.php)."""
    payload = {
        "wstoken": token,
        "wsfunction": funcion,
        "moodlewsrestformat": "json",
    }
    for k, v in params.items():
        _aplanar(k, v, payload)
    r = requests.post(f"{BASE_URL}/webservice/rest/server.php", data=payload, headers=cabeceras, timeout=30)
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code} al llamar a {funcion}")
    cuerpo = r.json()
    if isinstance(cuerpo, dict) and cuerpo.get("exception"):
        codigo = cuerpo.get("errorcode", "")
        if codigo in ("invalidtoken", "expiredtoken"):
            raise TokenInvalido(cuerpo.get("message", codigo))
        raise RuntimeError(f"Moodle devolvió error en {funcion} ({codigo}): {cuerpo.get('message', cuerpo)}")
    return cuerpo


def _sesskey(pagina) -> str | None:
    pagina.goto(f"{BASE_URL}/my/", wait_until="domcontentloaded")
    if "/login/" in pagina.url:
        return None
    return pagina.evaluate("() => (window.M && M.cfg && M.cfg.sesskey) || null")


def renovar_con_token(contexto, pagina) -> str:
    """Abre una sesión web nueva con el token móvil (autologin, como la app de Moodle)."""
    if not TOKEN.exists():
        raise SesionCaducada("no hay sesion/token.json")
    import json
    datos = json.loads(TOKEN.read_text(encoding="utf-8"))
    if not datos.get("privatetoken") or not datos.get("userid"):
        raise SesionCaducada("token.json no tiene privatetoken/userid")
    # Moodle solo da claves de autologin a la app móvil (lo mira en el User-Agent).
    try:
        r = ws_llamar(datos["token"], "tool_mobile_get_autologin_key",
                      cabeceras={"User-Agent": "MoodleMobile moodle-task-sync"},
                      privatetoken=datos["privatetoken"])
    except TokenInvalido as e:
        raise SesionCaducada(f"el token móvil ya no vale ({e})")
    except RuntimeError as e:
        raise SesionCaducada(f"Moodle no dio clave de autologin ({e})")
    url = r.get("autologinurl") or f"{BASE_URL}/admin/tool/mobile/autologin.php"
    pagina.goto(f"{url}?userid={datos['userid']}&key={r['key']}&urlto={BASE_URL}/my/",
                wait_until="domcontentloaded")
    sesskey = _sesskey(pagina)
    if not sesskey:
        raise SesionCaducada("el autologin con el token no abrió sesión")
    ESTADO.parent.mkdir(exist_ok=True)
    contexto.storage_state(path=str(ESTADO))
    try:
        os.chmod(ESTADO, 0o600)
    except OSError:
        pass
    print("Sesión web renovada con el token móvil.")
    return sesskey


def iniciar_sesion(contexto, pagina) -> str:
    """Devuelve el sesskey: primero con las cookies guardadas y, si caducaron, con el token."""
    sesskey = _sesskey(pagina)
    return sesskey or renovar_con_token(contexto, pagina)


def nuevo_contexto(navegador):
    return navegador.new_context(storage_state=str(ESTADO) if ESTADO.exists() else None)


def hay_credenciales() -> bool:
    return ESTADO.exists() or TOKEN.exists()
