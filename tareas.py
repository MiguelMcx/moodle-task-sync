"""Saca tus tareas y fechas de Moodle usando la sesión guardada por login.py.

Uso:
    python tareas.py                # próximos 60 días
    python tareas.py --dias 120     # próximos 120 días
    python tareas.py --pasadas 14   # incluye lo vencido en los últimos 14 días
"""
import argparse
import csv
import json
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

from moodle import BASE_URL, ESTADO, SALIDA

ZONA = ZoneInfo("Europe/Madrid")
DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
POR_PAGINA = 50


class SesionCaducada(Exception):
    pass


def formatear(ts: int) -> str:
    d = datetime.fromtimestamp(ts, ZONA)
    return f"{DIAS[d.weekday()]} {d.day:02d} {MESES[d.month - 1]} {d.year} {d:%H:%M}"


def llamar_servicio(contexto, sesskey: str, metodo: str, args: dict) -> dict:
    """Llama al servicio interno de Moodle (el mismo que usa la web)."""
    url = f"{BASE_URL}/lib/ajax/service.php?sesskey={sesskey}&info={metodo}"
    r = contexto.request.post(
        url,
        data=json.dumps([{"index": 0, "methodname": metodo, "args": args}]),
        headers={"Content-Type": "application/json"},
    )
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status} al llamar a {metodo}")
    cuerpo = r.json()
    if isinstance(cuerpo, list):
        cuerpo = cuerpo[0]
    if cuerpo.get("error"):
        exc = cuerpo.get("exception", {})
        raise RuntimeError(f"Moodle devolvió error en {metodo}: {exc.get('message', cuerpo)}")
    return cuerpo["data"]


def pedir_eventos(contexto, sesskey: str, desde: int, hasta: int) -> list[dict]:
    eventos, vistos, despues = [], set(), None
    for _ in range(40):  # tope de seguridad
        args = {
            "limitnum": POR_PAGINA,
            "timesortfrom": desde,
            "timesortto": hasta,
            "limittononsuspendedevents": True,
        }
        if despues:
            args["aftereventid"] = despues
        data = llamar_servicio(contexto, sesskey, "core_calendar_get_action_events_by_timesort", args)
        lote = data.get("events", [])
        for e in lote:
            if e["id"] not in vistos:
                vistos.add(e["id"])
                eventos.append(e)
        if len(lote) < POR_PAGINA or not data.get("lastid"):
            break
        despues = data["lastid"]
    return eventos


def normalizar(eventos: list[dict]) -> list[dict]:
    filas = []
    for e in eventos:
        accion = e.get("action") or {}
        ts = e.get("timesort") or e.get("timestart") or 0
        filas.append(
            {
                "fecha": formatear(ts),
                "timestamp": ts,
                "curso": (e.get("course") or {}).get("fullname", ""),
                "tarea": e.get("activityname") or e.get("name", ""),
                "evento": e.get("name", ""),
                "tipo": e.get("eventtype", ""),
                "accion": accion.get("name", ""),
                "pendiente": bool(accion.get("actionable")),
                "url": e.get("url", ""),
            }
        )
    filas.sort(key=lambda f: f["timestamp"])
    return filas


def guardar(filas: list[dict]) -> None:
    SALIDA.mkdir(exist_ok=True)
    (SALIDA / "tareas.json").write_text(json.dumps(filas, ensure_ascii=False, indent=2), encoding="utf-8")
    campos = ["fecha", "curso", "tarea", "tipo", "accion", "pendiente", "url"]
    with open(SALIDA / "tareas.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore", delimiter=";")
        w.writeheader()
        w.writerows(filas)


def imprimir(filas: list[dict]) -> None:
    if not filas:
        print("No hay tareas en ese rango.")
        return
    for f in filas:
        marca = "•" if f["pendiente"] else " "
        print(f"{marca} {f['fecha']}  [{f['curso']}]  {f['evento']}")
    print(f"\n{len(filas)} eventos. Guardado en {SALIDA}/tareas.json y tareas.csv")


def main() -> int:
    ap = argparse.ArgumentParser(description="Tareas y fechas de Moodle")
    ap.add_argument("--dias", type=int, default=60, help="días hacia delante (por defecto 60)")
    ap.add_argument("--pasadas", type=int, default=0, help="incluir los últimos N días ya vencidos")
    ap.add_argument("--telegram", action="store_true", help="avisar por Telegram si la sesión ha caducado")
    a = ap.parse_args()

    if not ESTADO.exists():
        print("No hay sesión guardada. Ejecuta primero:  python login.py")
        return 1

    ahora = int(time.time())
    desde, hasta = ahora - a.pasadas * 86400, ahora + a.dias * 86400

    with sync_playwright() as p:
        navegador = p.chromium.launch(headless=True)
        contexto = navegador.new_context(storage_state=str(ESTADO))
        pagina = contexto.new_page()
        try:
            pagina.goto(f"{BASE_URL}/my/", wait_until="domcontentloaded")
            sesskey = pagina.evaluate("() => (window.M && M.cfg && M.cfg.sesskey) || null")
            if "/login/" in pagina.url or not sesskey:
                raise SesionCaducada()
            filas = normalizar(pedir_eventos(contexto, sesskey, desde, hasta))
        except SesionCaducada:
            print("La sesión ha caducado. Vuelve a ejecutar:  python login.py")
            if a.telegram:
                import telegram_aviso
                telegram_aviso.avisar_caducada()
            return 1
        finally:
            navegador.close()

    if a.telegram:
        import telegram_aviso
        telegram_aviso.sesion_ok()
    guardar(filas)
    imprimir(filas)
    return 0


if __name__ == "__main__":
    sys.exit(main())
