"""Te manda por Telegram un resumen a partir de salida/historial.json.

Incluye: tareas sin entregar que vencen pronto, vencidas recientes sin entregar y
notas nuevas desde la última vez (la primera vez solo guarda las notas actuales, sin avisar).

Configuración en .env:
    TELEGRAM_TOKEN=...     token que te da @BotFather
    TELEGRAM_CHAT_ID=...   tu id de chat (se obtiene con: python telegram_aviso.py --obtener-chat)

Uso:
    python telegram_aviso.py --test           # manda un mensaje de prueba ("¡funciona!")
    python telegram_aviso.py --obtener-chat   # después de escribirle /start a tu bot
    python telegram_aviso.py --probar         # muestra el mensaje en pantalla sin enviarlo
    python telegram_aviso.py                  # envía
    python telegram_aviso.py --dias 7 --vencidas 10
"""
import argparse
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta

import requests

from moodle import AQUI, SALIDA
from notion_sync import ZONA, buscar_modulo, cargar_env, cargar_modulos, cmid, parsear_fecha

GUARDADO = AQUI / "sesion" / "telegram.json"
AVISO = AQUI / "sesion" / "aviso_caducidad.txt"   # marca de cuándo avisamos de la sesión caducada
ESPERA_AVISO = 12 * 3600                           # no repetir el aviso antes de 12 h
DIAS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def corto(d: datetime) -> str:
    return f"{DIAS[d.weekday()]} {d.day} {MESES[d.month - 1]} {d:%H:%M}"


def cuando(d: datetime, ahora: datetime) -> str:
    efectivo = d - timedelta(days=1) if (d.hour, d.minute) == (0, 0) else d  # cierre 00:00 = fin del día anterior
    n = (efectivo.date() - ahora.date()).days
    if n < 0:
        return f"venció hace {-n} d" if n < -1 else "venció ayer"
    return "HOY" if n == 0 else "mañana" if n == 1 else f"en {n} días"


def etiqueta(curso: str, modulos: list[dict]) -> str:
    mid = buscar_modulo(curso, modulos)
    for m in modulos:
        if m["id"] == mid and m.get("alias"):
            return m["alias"][0]
    return curso[:25]


def construir(filas, ahora, previas, dias, vencidas, modulos) -> str:
    proximas, vencidas_l, notas = [], [], []
    for f in filas:
        if f.get("tipo") not in ("assign", "quiz"):
            continue
        nota = (f.get("nota") or "").strip()
        tiene_nota = nota not in ("", "-")
        clave = cmid(f.get("url", "")) or f["nombre"]
        if tiene_nota and previas is not None and previas.get(clave) != nota:
            notas.append(f)
        d = parsear_fecha(f.get("fecha_limite", ""))
        if f["tipo"] != "assign" or f.get("entregada") or tiene_nota or not d:
            continue
        if ahora <= d <= ahora + timedelta(days=dias):
            proximas.append((d, f))
        elif ahora - timedelta(days=vencidas) <= d < ahora:
            vencidas_l.append((d, f))
    esc = html.escape
    linea = lambda d, f: f"• <b>{esc(f['nombre'])}</b> [{esc(etiqueta(f.get('curso', ''), modulos))}] — {cuando(d, ahora)} ({corto(d)})"
    partes = [f"📚 <b>Moodle · {ahora.day} {MESES[ahora.month - 1]}</b>"]
    if vencidas_l:
        partes += ["\n⚠️ <b>Vencidas sin entregar</b>"] + [linea(d, f) for d, f in sorted(vencidas_l, key=lambda x: x[0])]
    if proximas:
        partes += [f"\n⏰ <b>Próximos {dias} días</b>"] + [linea(d, f) for d, f in sorted(proximas, key=lambda x: x[0])]
    if notas:
        partes += ["\n🆕 <b>Notas nuevas</b>"] + [
            f"• {esc(f['nombre'])} [{esc(etiqueta(f.get('curso', ''), modulos))}]: <b>{esc(f['nota'])}</b>"
            + (f" (rango {esc(f['rango'])})" if f.get("rango") else "") for f in notas]
    if not (vencidas_l or proximas or notas):
        partes.append("\n✅ Nada pendiente ni nuevo.")
    return "\n".join(partes)


def trocear(texto: str, limite: int = 3900) -> list[str]:
    trozos, actual = [], ""
    for linea in texto.split("\n"):
        if len(actual) + len(linea) + 1 > limite:
            trozos.append(actual)
            actual = ""
        actual += linea + "\n"
    return trozos + [actual]


def api(token: str, metodo: str, datos: dict | None = None) -> dict:
    r = requests.post(f"https://api.telegram.org/bot{token}/{metodo}", json=datos or {}, timeout=30)
    if not r.ok:
        pista = " (Telegram no reconoce este token: copia uno nuevo de @BotFather)" if r.status_code in (401, 404) else ""
        raise RuntimeError(f"Telegram {r.status_code}: {r.text[:200]}{pista}")
    return r.json()


def limpiar_token(t: str) -> str:
    return re.sub(r"^bot", "", (t or "").strip().strip("\"'"), flags=re.I)


def enviar_texto(texto: str) -> bool:
    """Manda un texto suelto. Nunca lanza excepciones (se usa para avisos de error)."""
    cargar_env()
    token, chat = limpiar_token(os.environ.get("TELEGRAM_TOKEN", "")), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        return False
    try:
        api(token, "sendMessage", {"chat_id": chat, "text": texto})
        return True
    except (RuntimeError, requests.RequestException) as e:
        print(f"No pude avisar por Telegram: {e}")
        return False


def avisar_caducada() -> None:
    """Avisa de que el token de Moodle dejó de valer (como mucho una vez cada 12 h)."""
    if AVISO.exists() and time.time() - AVISO.stat().st_mtime < ESPERA_AVISO:
        return
    if enviar_texto("⚠️ El token de Moodle ya no vale.\nEn tu PC ejecuta  python login.py  y copia "
                    "sesion/token.json al servidor."):
        AVISO.parent.mkdir(exist_ok=True)
        AVISO.write_text(str(int(time.time())))


def sesion_ok() -> None:
    """La sesión funciona: se olvida el aviso para poder avisar la próxima vez que caduque."""
    AVISO.unlink(missing_ok=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Resumen de Moodle por Telegram")
    ap.add_argument("--obtener-chat", action="store_true", help="muestra tu chat id (antes escribe /start al bot)")
    ap.add_argument("--test", action="store_true", help="envía un mensaje de prueba para comprobar el bot")
    ap.add_argument("--probar", action="store_true", help="muestra el mensaje sin enviarlo")
    ap.add_argument("--dias", type=int, default=14, help="días hacia delante para 'próximas' (14)")
    ap.add_argument("--vencidas", type=int, default=14, help="días hacia atrás para 'vencidas sin entregar' (14)")
    a = ap.parse_args(argv)
    cargar_env()
    token, chat = limpiar_token(os.environ.get("TELEGRAM_TOKEN", "")), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token:
        print("Falta TELEGRAM_TOKEN en .env (mira el README).")
        return 1
    if not re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{30,}", token):
        print("El TELEGRAM_TOKEN de .env no tiene el formato correcto. Debe ser como "
              "123456789:AAH... (cifras, dos puntos y unas 35 letras), sin comillas ni espacios.\n"
              "Cópialo otra vez de @BotFather (/mybots > tu bot > API Token).")
        return 1
    try:
        if a.obtener_chat:
            chats = {u["message"]["chat"]["id"]: u["message"]["chat"].get("first_name", "")
                     for u in api(token, "getUpdates")["result"] if "message" in u}
            if not chats:
                print("No hay mensajes. Abre tu bot en Telegram, pulsa Iniciar o escribe /start y repite.")
                return 1
            for cid, nombre in chats.items():
                print(f"TELEGRAM_CHAT_ID={cid}   ({nombre})")
            return 0
        if a.test:
            if not chat:
                print("Falta TELEGRAM_CHAT_ID en .env. Ejecuta:  python telegram_aviso.py --obtener-chat")
                return 1
            api(token, "sendMessage", {"chat_id": chat, "text": "✅ ¡Funciona! Tu bot de Moodle ya puede avisarte."})
            print("Mensaje de prueba enviado. Mira tu Telegram.")
            return 0
        origen = SALIDA / "historial.json"
        if not origen.exists():
            print("No hay salida/historial.json. Ejecuta primero:  python historial.py")
            return 1
        filas = json.loads(origen.read_text(encoding="utf-8"))
        previas = json.loads(GUARDADO.read_text(encoding="utf-8"))["notas"] if GUARDADO.exists() else None
        texto = construir(filas, datetime.now(ZONA), previas, a.dias, a.vencidas, cargar_modulos())
        if a.probar:
            print(texto)
            return 0
        if not chat:
            print("Falta TELEGRAM_CHAT_ID en .env. Ejecuta:  python telegram_aviso.py --obtener-chat")
            return 1
        for trozo in trocear(texto):
            api(token, "sendMessage", {"chat_id": chat, "text": trozo, "parse_mode": "HTML",
                                       "disable_web_page_preview": True})
        GUARDADO.parent.mkdir(exist_ok=True)
        GUARDADO.write_text(json.dumps({"notas": {
            (cmid(f.get("url", "")) or f["nombre"]): (f.get("nota") or "").strip()
            for f in filas if f.get("tipo") in ("assign", "quiz") and (f.get("nota") or "").strip() not in ("", "-")}}), encoding="utf-8")
    except (RuntimeError, requests.RequestException) as e:
        print(f"Error con Telegram: {e}")
        return 1
    print("Resumen enviado a Telegram.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
