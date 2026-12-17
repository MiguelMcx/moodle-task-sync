"""Inicia sesión UNA vez a mano y guarda la sesión para los siguientes usos.

Google bloquea el login desde navegadores controlados por automatización, así que
este script abre tu Chrome (o Edge) normal, con un perfil propio, y después se
conecta a él solo para guardar las cookies. Tú entras a mano (Google, doble
factor...). El script nunca ve tu contraseña.
"""
import base64
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from moodle import AQUI, BASE_URL, ESTADO, TOKEN, ws_llamar

PERFIL = AQUI / "sesion" / "perfil_chrome"

JS_LOGUEADO = """(base) =>
  location.href.startsWith(base) &&
  !location.pathname.includes('/login/') &&
  window.M && M.cfg && M.cfg.sesskey &&
  !document.body.classList.contains('notloggedin')
"""


def buscar_navegador() -> str | None:
    candidatos = []
    if sys.platform == "win32":
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                candidatos.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
                candidatos.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    elif sys.platform == "darwin":
        candidatos = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    else:
        for nombre in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            ruta = shutil.which(nombre)
            if ruta:
                candidatos.append(ruta)
    return next((c for c in candidatos if os.path.exists(c)), None)


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def esperar_cdp(puerto: int, segundos: int = 30) -> bool:
    fin = time.time() + segundos
    while time.time() < fin:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{puerto}/json/version", timeout=1)
            return True
        except Exception:
            time.sleep(0.5)
    return False


def obtener_token_movil(contexto) -> dict | None:
    """Pide un token permanente de Moodle Mobile aprovechando la sesión recién iniciada."""
    passport = secrets.token_hex(8)
    url = f"{BASE_URL}/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport={passport}&urlscheme=moodlemobile"
    destino = None
    for _ in range(5):
        r = contexto.request.get(url, max_redirects=0)
        loc = r.headers.get("location", "")
        if loc.startswith("moodlemobile://"):
            destino = loc
            break
        if r.status in (301, 302, 303, 307, 308) and loc:
            url = loc if loc.startswith("http") else f"{BASE_URL}{loc}"
            continue
        if r.ok:
            m = re.search(r"moodlemobile://token=([A-Za-z0-9+/=_-]+)", r.text())
            if m:
                destino = f"moodlemobile://token={m.group(1)}"
        break
    if not destino or "token=" not in destino:
        return None
    b64 = destino.split("token=", 1)[1].split("&", 1)[0]
    b64 += "=" * (-len(b64) % 4)
    partes = base64.b64decode(b64).decode("utf-8").split(":::")
    if len(partes) < 2 or not partes[1]:
        return None
    token = partes[1]
    privatetoken = partes[2] if len(partes) > 2 else ""
    info = ws_llamar(token, "core_webservice_get_site_info")
    return {
        "token": token,
        "privatetoken": privatetoken,
        "userid": info.get("userid"),
        "username": info.get("username", ""),
        "fullname": info.get("fullname", ""),
        "sitename": info.get("sitename", ""),
        "obtenido_en": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def main() -> int:
    exe = buscar_navegador()
    if not exe:
        print("No encuentro Chrome ni Edge. Instala Google Chrome e inténtalo otra vez.")
        return 1

    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    puerto = puerto_libre()
    proc = subprocess.Popen(
        [
            exe,
            f"--remote-debugging-port={puerto}",
            f"--user-data-dir={PERFIL}",
            "--no-first-run",
            "--no-default-browser-check",
            f"{BASE_URL}/login/index.php",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        if not esperar_cdp(puerto):
            print("No se pudo conectar con el navegador. Cierra otras ventanas de Chrome e inténtalo de nuevo.")
            return 1
        with sync_playwright() as p:
            navegador = p.chromium.connect_over_cdp(f"http://127.0.0.1:{puerto}")
            contexto = navegador.contexts[0]
            print("Inicia sesión en la ventana de Chrome que se ha abierto (tienes 5 minutos)...")
            try:
                # Espera en cualquier pestaña a que Moodle muestre la sesión iniciada
                fin = time.time() + 300
                pagina_ok = None
                while time.time() < fin and not pagina_ok:
                    for pg in contexto.pages:
                        try:
                            if pg.evaluate(JS_LOGUEADO, BASE_URL):
                                pagina_ok = pg
                                break
                        except Exception:
                            pass  # la página está navegando
                    time.sleep(1)
                if not pagina_ok:
                    raise PWTimeout("sin login")
            except PWTimeout:
                print("Tiempo agotado: no se detectó el inicio de sesión.")
                return 1
            contexto.storage_state(path=str(ESTADO))
            try:
                os.chmod(ESTADO, 0o600)
            except OSError:
                pass
            token_info = None
            try:
                token_info = obtener_token_movil(contexto)
            except Exception as e:
                print(f"Aviso: no pude obtener el token móvil ({e})")
            if token_info:
                TOKEN.write_text(json.dumps(token_info, ensure_ascii=False, indent=2), encoding="utf-8")
                try:
                    os.chmod(TOKEN, 0o600)
                except OSError:
                    pass
            navegador.close()
    finally:
        proc.terminate()
    print(f"Sesión guardada en {ESTADO}")
    if token_info:
        print(f"Token móvil guardado en {TOKEN} (usuario: {token_info.get('fullname') or token_info.get('username')})")
    else:
        print("ERROR: no se pudo obtener el token móvil, y los scripts lo necesitan. "
              "Comprueba que entraste bien en Moodle y vuelve a ejecutar  python login.py")
        return 1
    print("Ahora ejecuta:  python tareas.py   (en el servidor copia sesion/token.json)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
