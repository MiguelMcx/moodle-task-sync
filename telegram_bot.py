"""Bot de Telegram que responde comandos con datos de Moodle en directo (usa sesion/token.json).

Comandos:
    /tareasfalta   tareas que aún no has entregado
    /tareashechas  tareas que ya has entregado (con la nota si la hay)
    /examenes      cuestionarios y exámenes que están puestos (también /exames)

Solo responde a tu chat (TELEGRAM_CHAT_ID de .env).

Uso:
    python telegram_bot.py                        # se queda escuchando (en el servidor va como servicio)
    python telegram_bot.py --probar tareasfalta   # muestra la respuesta en pantalla sin Telegram
"""
import argparse
import html
import os
import re
import sys
import time
from datetime import datetime, timedelta

import requests

from moodle import SesionCaducada, TokenInvalido, ws_llamar
from moodle import credenciales as credenciales_moodle
from notion_sync import ZONA, cargar_env, cargar_modulos
from telegram_aviso import MESES, api, corto, cuando, etiqueta, limpiar_token, trocear

VENCIDAS_DIAS = 60          # en /tareasfalta, las vencidas más antiguas solo se cuentan
EXAMEN = re.compile(r"\b(examen|exámenes|prueba|parcial|control|recuperaci[oó]n|test)\b", re.I)


# ---------- Moodle (Web Services con el token móvil) ----------

def credenciales() -> dict:
    try:
        return credenciales_moodle()
    except SesionCaducada as e:
        raise TokenInvalido(str(e))


def cursos(t: str, userid: int) -> dict[int, str]:
    return {c["id"]: c["fullname"] for c in ws_llamar(t, "core_enrol_get_users_courses", userid=userid)}


def fecha(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, ZONA) if ts else None


def limpiar_nota(texto: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", texto or "")).split())


def leer_tareas() -> list[dict]:
    d = credenciales()
    t = d["token"]
    nombres = cursos(t, d["userid"])
    datos = ws_llamar(t, "mod_assign_get_assignments", courseids=list(nombres))
    filas = []
    for c in datos.get("courses", []):
        for a in c.get("assignments", []):
            s = ws_llamar(t, "mod_assign_get_submission_status", assignid=a["id"])
            sub = (s.get("lastattempt") or {}).get("submission") or {}
            nota = limpiar_nota((s.get("feedback") or {}).get("gradefordisplay", ""))
            filas.append({
                "curso": nombres.get(a["course"], ""),
                "nombre": a["name"],
                "fecha": fecha(a.get("duedate")),
                "entregada": sub.get("status") == "submitted",
                "nota": nota if nota not in ("", "-") else "",
            })
    return filas


def leer_examenes(ahora: datetime) -> list[dict]:
    d = credenciales()
    t = d["token"]
    nombres = cursos(t, d["userid"])
    ids = list(nombres)
    filas = []
    # 1) Cuestionarios (Moodle "quiz") que todavía no han cerrado
    for q in ws_llamar(t, "mod_quiz_get_quizzes_by_courses", courseids=ids).get("quizzes", []):
        abre, cierra = fecha(q.get("timeopen")), fecha(q.get("timeclose"))
        if (cierra or abre) and (cierra or abre) >= ahora:
            filas.append({"curso": nombres.get(q["course"], ""), "nombre": q["name"], "fecha": abre or cierra,
                          "cierra": cierra, "tipo": "cuestionario"})
    # 2) Eventos del calendario que parecen exámenes (puestos a mano por el profesor, o tareas "Prueba ...")
    eventos = ws_llamar(t, "core_calendar_get_calendar_events",
                        options={"timestart": int(ahora.timestamp()) - 3600,
                                 "timeend": int((ahora + timedelta(days=365)).timestamp()),
                                 "userevents": 1, "siteevents": 1},
                        events={"courseids": ids}).get("events", [])
    for e in eventos:
        if e.get("modulename") == "quiz":
            continue  # ya salen arriba
        nombre = re.sub(r"^(Vencimiento de|Se abre|Se cierra)\s+", "", e["name"])
        if not EXAMEN.search(nombre):
            continue
        filas.append({"curso": nombres.get(e.get("courseid"), ""), "nombre": nombre,
                      "fecha": fecha(e["timestart"]), "cierra": None, "tipo": "evento"})
    return sorted(filas, key=lambda f: f["fecha"])


# ---------- Mensajes ----------

def linea(f: dict, ahora: datetime, modulos: list[dict], extra: str = "") -> str:
    esc = html.escape
    cuando_txt = f" — {cuando(f['fecha'], ahora)} ({corto(f['fecha'])})" if f.get("fecha") else ""
    return f"• <b>{esc(f['nombre'])}</b> [{esc(etiqueta(f['curso'], modulos))}]{cuando_txt}{extra}"


def texto_falta(ahora: datetime) -> str:
    modulos = cargar_modulos()
    falta = [f for f in leer_tareas() if not f["entregada"] and not f["nota"]]
    proximas = sorted([f for f in falta if not f["fecha"] or f["fecha"] >= ahora],
                      key=lambda f: f["fecha"] or datetime.max.replace(tzinfo=ZONA))
    limite = ahora - timedelta(days=VENCIDAS_DIAS)
    vencidas = sorted([f for f in falta if f["fecha"] and limite <= f["fecha"] < ahora], key=lambda f: f["fecha"])
    antiguas = [f for f in falta if f["fecha"] and f["fecha"] < limite]
    partes = [f"📝 <b>Tareas sin entregar · {ahora.day} {MESES[ahora.month - 1]}</b>"]
    if proximas:
        partes += ["\n⏰ <b>Pendientes</b>"] + [linea(f, ahora, modulos) for f in proximas]
    if vencidas:
        partes += ["\n⚠️ <b>Vencidas</b>"] + [linea(f, ahora, modulos) for f in vencidas]
    if antiguas:
        partes.append(f"\n<i>Y {len(antiguas)} más vencidas hace más de {VENCIDAS_DIAS} días.</i>")
    if not (proximas or vencidas or antiguas):
        partes.append("\n✅ No te falta ninguna tarea.")
    return "\n".join(partes)


def texto_hechas(ahora: datetime) -> str:
    modulos = cargar_modulos()
    hechas = [f for f in leer_tareas() if f["entregada"] or f["nota"]]
    partes = [f"✅ <b>Tareas entregadas ({len(hechas)})</b>"]
    por_curso: dict[str, list[dict]] = {}
    for f in hechas:
        por_curso.setdefault(etiqueta(f["curso"], modulos), []).append(f)
    for curso, lista in sorted(por_curso.items()):
        partes.append(f"\n<b>{html.escape(curso)}</b>")
        for f in sorted(lista, key=lambda x: x["fecha"] or datetime.min.replace(tzinfo=ZONA)):
            nota = f" — nota <b>{html.escape(f['nota'])}</b>" if f["nota"] else ""
            dia = f" ({f['fecha'].day} {MESES[f['fecha'].month - 1]})" if f["fecha"] else ""
            partes.append(f"• {html.escape(f['nombre'])}{dia}{nota}")
    if not hechas:
        partes.append("\nTodavía no has entregado ninguna tarea.")
    return "\n".join(partes)


def texto_examenes(ahora: datetime) -> str:
    modulos = cargar_modulos()
    filas = leer_examenes(ahora)
    partes = ["🧪 <b>Exámenes puestos</b>"]
    for f in filas:
        if f["tipo"] == "cuestionario" and f["fecha"] < ahora:   # ya abierto
            extra = f" — <b>abierto</b>, cierra {corto(f['cierra'])}" if f["cierra"] else " — <b>abierto</b>"
            partes.append(linea({**f, "fecha": None}, ahora, modulos, extra))
        else:
            extra = f", cierra {corto(f['cierra'])}" if f["cierra"] and f["cierra"] != f["fecha"] else ""
            partes.append(linea(f, ahora, modulos, extra))
    if not filas:
        partes.append("\nNo hay ningún examen puesto ahora mismo.")
    return "\n".join(partes)


COMANDOS = {
    "tareasfalta": (texto_falta, "Tareas que aún no has entregado"),
    "tareashechas": (texto_hechas, "Tareas que ya has entregado"),
    "examenes": (texto_examenes, "Exámenes y cuestionarios puestos"),
}
ALIAS = {"exames": "examenes", "exámenes": "examenes"}
AYUDA = ("Comandos:\n/tareasfalta — tareas sin entregar\n/tareashechas — tareas entregadas\n"
         "/examenes — exámenes puestos")


def responder(comando: str) -> str:
    comando = ALIAS.get(comando, comando)
    if comando not in COMANDOS:
        return AYUDA
    try:
        return COMANDOS[comando][0](datetime.now(ZONA))
    except TokenInvalido as e:
        return (f"⚠️ El token de Moodle no vale ({html.escape(str(e))}). En tu PC ejecuta python login.py "
                "y copia sesion/token.json al servidor.")
    except (RuntimeError, requests.RequestException) as e:
        return f"⚠️ No pude consultar Moodle: {html.escape(str(e))}"


# ---------- Bucle de Telegram ----------

def sin_token(texto, token: str) -> str:
    """Los errores de requests incluyen la URL, que lleva el token del bot: nunca al log."""
    return str(texto).replace(token, "<token>")


def escuchar(token: str, chat: str) -> None:
    api(token, "setMyCommands", {"commands": [{"command": c, "description": d} for c, (_, d) in COMANDOS.items()]})
    print("Bot escuchando. Ctrl+C para salir.", flush=True)
    offset = None
    while True:
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/getUpdates",
                              json={"timeout": 50, "offset": offset, "allowed_updates": ["message"]}, timeout=60)
            r.raise_for_status()
            updates = r.json().get("result", [])
        except requests.RequestException as e:
            print(f"Error leyendo Telegram: {sin_token(e, token)}", flush=True)
            time.sleep(10)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            m = u.get("message") or {}
            if str((m.get("chat") or {}).get("id")) != str(chat):
                continue  # solo responde a tu chat
            if time.time() - m.get("date", 0) > 600:
                continue  # mensajes de cuando el bot estaba apagado
            texto = (m.get("text") or "").strip()
            if not texto.startswith("/"):
                continue
            comando = texto[1:].split()[0].split("@")[0].lower()
            print(f"{datetime.now(ZONA):%Y-%m-%d %H:%M} /{comando}", flush=True)
            try:
                if comando in COMANDOS or comando in ALIAS:
                    api(token, "sendChatAction", {"chat_id": chat, "action": "typing"})
                for trozo in trocear(responder(comando)):
                    api(token, "sendMessage", {"chat_id": chat, "text": trozo, "parse_mode": "HTML",
                                               "disable_web_page_preview": True})
            except (RuntimeError, requests.RequestException) as e:
                print(f"No pude responder: {sin_token(e, token)}", flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Bot de Telegram con comandos de Moodle")
    ap.add_argument("--probar", metavar="COMANDO", help="muestra la respuesta de un comando sin usar Telegram")
    a = ap.parse_args(argv)
    if a.probar:
        print(responder(a.probar.lstrip("/").lower()))
        return 0
    cargar_env()
    token, chat = limpiar_token(os.environ.get("TELEGRAM_TOKEN", "")), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        print("Faltan TELEGRAM_TOKEN o TELEGRAM_CHAT_ID en .env (mira el README).")
        return 1
    try:
        escuchar(token, chat)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
