"""Inicia sesión UNA vez a mano y guarda la sesión para los siguientes usos.

Google bloquea el login desde navegadores controlados por automatización, así que
este script abre tu Chrome (o Edge) normal, con un perfil propio, y después se
conecta a él solo para guardar las cookies. Tú entras a mano (Google, doble
factor...). El script nunca ve tu contraseña.
"""
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from moodle import AQUI, BASE_URL, ESTADO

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
            navegador.close()
    finally:
        proc.terminate()
    print(f"Sesión guardada en {ESTADO}")
    print("Ahora ejecuta:  python tareas.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
