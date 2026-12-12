"""Sincroniza salida/historial.json con TU base de datos de Notion "Tareas y entregas".

Respeta tu base tal como está:
  - Empareja cada tarea de Moodle con una fila existente (por el enlace de Moodle que
    haya en Notas, o por el título). Si no existe, la crea.
  - En filas existentes SOLO toca: Entrega (si la fecha cambió), Estado (lo sube a Done
    si ya está entregada o calificada; nunca lo baja), Módulo (si estaba vacío) y un
    bloque "— Moodle —" al final de Notas. No cambia Tipo ni el resto de tus notas.
  - Filas nuevas: Tarea, Entrega, Estado, Módulo, Tipo (deducido) y Notas.

Uso:
    python notion_sync.py --simular     # muestra lo que haría, sin escribir nada
    python notion_sync.py               # aplica los cambios
    python notion_sync.py --no-crear    # solo actualiza filas existentes
"""
import argparse
import difflib
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

from moodle import AQUI, SALIDA, cargar_env

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
GUARDADO = AQUI / "sesion" / "notion.json"   # emparejamientos tarea de Moodle -> fila de Notion
MODULOS = AQUI / "modulos.json"
MODULOS_LOCAL = AQUI / "modulos.local.json"
ZONA = ZoneInfo("Europe/Madrid")
MARCA = "— Moodle —"
MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
         "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
         "september": 9, "october": 10, "november": 11, "december": 12}
ESPERADO = {"Tarea": "title", "Entrega": "date", "Estado": "status", "Módulo": "relation",
            "Notas": "rich_text", "Tipo": "select"}


class NotionError(Exception):
    pass


# ---------- utilidades ----------
def id_notion(valor: str) -> str:
    ruta = urlsplit(valor.strip()).path or valor
    hexes = re.findall(r"[0-9a-fA-F]{32}", ruta.replace("-", ""))
    if not hexes:
        raise NotionError("NOTION_DATABASE no parece un enlace o ID de Notion.")
    return hexes[-1].lower()


def sin_guiones(i: str) -> str:
    return i.replace("-", "").lower()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())


def cmid(url: str) -> str:
    m = re.search(r"/mod/\w+/view\.php\?id=(\d+)", url or "")
    return m.group(1) if m else ""


def parsear_fecha(texto: str) -> datetime | None:
    t = (texto or "").lower()
    m = re.search(r"(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)\s+(?:de\s+)?(\d{4}),?\s+(\d{1,2}):(\d{2})\s*(am|pm)?", t)
    if not m or m.group(2) not in MESES:
        return None
    dia, mes, anio, h, mi, ampm = int(m.group(1)), MESES[m.group(2)], int(m.group(3)), int(m.group(4)), int(m.group(5)), m.group(6)
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    try:
        return datetime(anio, mes, dia, h, mi, tzinfo=ZONA)
    except ValueError:
        return None


def dia_entrega(texto: str) -> str | None:
    """Día de entrega 'YYYY-MM-DD'. Si Moodle cierra a las 00:00, cuenta el día anterior
    (así lo tienes tú apuntado: cierre 00:00 del 24/11 -> entrega el 23/11)."""
    d = parsear_fecha(texto)
    if not d:
        return None
    if d.hour == 0 and d.minute == 0:
        d -= timedelta(days=1)
    return d.date().isoformat()


# ---------- API ----------
class Notion:
    def __init__(self, token: str):
        self.cabeceras = {"Authorization": f"Bearer {token}", "Notion-Version": VERSION,
                          "Content-Type": "application/json"}

    def llamar(self, metodo: str, ruta: str, cuerpo: dict | None = None) -> dict:
        for _ in range(6):
            r = requests.request(metodo, f"{API}{ruta}", headers=self.cabeceras,
                                 data=json.dumps(cuerpo) if cuerpo is not None else None, timeout=30)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After", 2)))
                continue
            if r.status_code >= 400:
                try:
                    msg = r.json().get("message", r.text)
                except ValueError:
                    msg = r.text
                pistas = {401: "El token no es válido: revisa NOTION_TOKEN en .env.",
                          404: "Notion no encuentra la base de datos. Conecta tu integración a la página "
                               "'IA y Big Data · Apuntes' (••• > Conexiones): así ve esta base y la de Módulos."}
                raise NotionError(f"Notion {r.status_code}: {msg}. {pistas.get(r.status_code, '')}".strip())
            return r.json()
        raise NotionError("Notion está limitando las peticiones; inténtalo más tarde.")


def comprobar_esquema(api: Notion, base: str) -> tuple[str, str]:
    """Verifica columnas y devuelve (estado_hecho, estado_pendiente)."""
    props = api.llamar("GET", f"/databases/{base}")["properties"]
    faltan = [f"{n} ({t})" for n, t in ESPERADO.items() if props.get(n, {}).get("type") != t]
    if faltan:
        raise NotionError("A tu base le faltan o han cambiado estas columnas: " + ", ".join(faltan))
    est = props["Estado"]["status"]
    nombres = [o["name"] for o in est["options"]]
    hecho = "Done" if "Done" in nombres else None
    pendiente = "Not started" if "Not started" in nombres else None
    if not hecho or not pendiente:
        grupos = est.get("groups", [])
        por_id = {o["id"]: o["name"] for o in est["options"]}
        hecho = hecho or por_id.get((grupos[-1]["option_ids"] or [None])[0], nombres[-1])
        pendiente = pendiente or por_id.get((grupos[0]["option_ids"] or [None])[0], nombres[0])
    return hecho, pendiente


def leer_filas(api: Notion, base: str) -> list[dict]:
    paginas, cursor = [], None
    while True:
        r = api.llamar("POST", f"/databases/{base}/query", {"page_size": 100, **({"start_cursor": cursor} if cursor else {})})
        for p in r["results"]:
            pr = p["properties"]
            items = pr["Notas"]["rich_text"]
            paginas.append({
                "id": sin_guiones(p["id"]),
                "titulo": "".join(t.get("plain_text", "") for t in pr["Tarea"]["title"]),
                "notas_items": items,
                "notas": "".join(t.get("plain_text", "") for t in items),
                "entrega": ((pr["Entrega"].get("date") or {}).get("start") or "")[:10],
                "estado": (pr["Estado"].get("status") or {}).get("name", ""),
                "modulos": [sin_guiones(x["id"]) for x in pr["Módulo"]["relation"]],
            })
        if not r.get("has_more"):
            return paginas
        cursor = r["next_cursor"]


# ---------- reglas de negocio ----------
def cargar_modulos() -> list[dict]:
    # modulos.local.json (no se sube a git) tiene prioridad sobre el de ejemplo
    ruta = MODULOS_LOCAL if MODULOS_LOCAL.exists() else MODULOS
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else []


def buscar_modulo(curso: str, modulos: list[dict]) -> str | None:
    n = norm(curso)
    for m in modulos:
        if m.get("codigo") and m["codigo"] in curso:
            return m["id"]
        if norm(m["nombre"]) and (norm(m["nombre"]) in n or n in norm(m["nombre"]) and len(n) > 8):
            return m["id"]
        for a in m.get("alias", []):
            if re.search(rf"(?<![A-Za-z]){re.escape(a)}(?![A-Za-z])", curso, re.I):
                return m["id"]
        if any(norm(p) and norm(p) in n for p in m.get("patrones", [])):
            return m["id"]
    return None


def hecha(f: dict) -> bool:
    nota = (f.get("nota") or "").strip()
    return bool(f.get("entregada")) or (nota not in ("", "-"))


def deducir_tipo(f: dict) -> str:
    n = norm(f.get("nombre", ""))
    if re.search(r"\b(examen|prueba|test|cuestionario|control)\b", n):
        return "Examen"
    if re.search(r"\b(proyecto|trabajo|presentacion|pia)\b", n):
        return "Proyecto"
    if re.search(r"\b(lectura|leer|lee)\b", n):
        return "Lectura"
    return "Práctica"


def bloque_moodle(f: dict) -> str:
    l = [MARCA]
    if f.get("fecha_limite"):
        l.append(f"Cierre: {f['fecha_limite']}")
    if f.get("estado_entrega"):
        l.append(f"Entrega: {f['estado_entrega']}")
    nota = (f.get("nota") or "").strip()
    if nota and nota != "-":
        l.append(f"Nota: {nota}" + (f" (rango {f['rango']})" if f.get("rango") else ""))
    if f.get("comentario"):
        l.append(f"Comentario: {f['comentario']}")
    if f.get("url"):
        l.append(f"Enlace: {f['url']}")
    return "\n".join(l)[:1900]


def limpiar_item(it: dict) -> dict:
    """Devuelve un trozo de rich_text listo para reenviar a Notion (conserva enlaces y formato)."""
    out = {"type": it["type"], it["type"]: it[it["type"]], "annotations": it.get("annotations", {})}
    if it["type"] == "text" and it["text"].get("link") is None:
        out["text"] = {"content": it["text"]["content"]}
    return out


def notas_con_bloque(items: list[dict], bloque: str) -> list[dict]:
    """Quita el bloque Moodle anterior (si lo hay) y añade el nuevo al final."""
    conservados = []
    for it in items:
        if it["type"] == "text" and it["text"]["content"].lstrip().startswith(MARCA):
            break
        conservados.append(limpiar_item(it))
    hay_texto = any(c["type"] != "text" or c["text"]["content"].strip() for c in conservados)
    sep = "\n\n" if hay_texto else ""
    conservados.append({"type": "text", "text": {"content": sep + bloque}})
    return conservados


def bloque_actual(items: list[dict]) -> str | None:
    for it in items:
        if it["type"] == "text" and it["text"]["content"].lstrip().startswith(MARCA):
            return it["text"]["content"].strip()
    return None


def emparejar(filas: list[dict], paginas: list[dict], memoria: dict, modulos: list[dict]) -> dict:
    """Devuelve {indice_de_fila_moodle: pagina_notion}."""
    por_id = {p["id"]: p for p in paginas}
    por_cmid = {}
    for p in paginas:
        for c in re.findall(r"/mod/\w+/view\.php\?id=(\d+)", p["notas"]):
            por_cmid.setdefault(c, p)
    usadas, res = set(), {}
    # 1) por enlace de Moodle (o memoria de ejecuciones anteriores)
    for i, f in enumerate(filas):
        c = cmid(f.get("url", ""))
        p = por_id.get(memoria.get(c, "")) or por_cmid.get(c)
        if c and p and p["id"] not in usadas:
            res[i] = p
            usadas.add(p["id"])
    # 2) por título parecido
    for i, f in enumerate(filas):
        if i in res:
            continue
        a, mod = norm(f["nombre"]), buscar_modulo(f.get("curso", ""), modulos)
        mejor, puntos = None, 0.0
        for p in paginas:
            if p["id"] in usadas:
                continue
            b = norm(p["titulo"])
            if mod and p["modulos"] and mod not in p["modulos"]:
                continue
            r = 1.0 if a == b else (0.95 if min(len(a), len(b)) >= 10 and (a in b or b in a) else difflib.SequenceMatcher(None, a, b).ratio())
            if r > puntos:
                mejor, puntos = p, r
        if mejor and puntos >= 0.86:
            res[i] = mejor
            usadas.add(mejor["id"])
    return res


def titulo(valor: str) -> dict:
    return {"title": [{"text": {"content": valor[:2000]}}]}


def sincronizar(filas, api, base, simular=False, crear=True):
    hecho_n, pend_n = comprobar_esquema(api, base)
    modulos = cargar_modulos()
    paginas = leer_filas(api, base)
    memoria = json.loads(GUARDADO.read_text(encoding="utf-8")) if GUARDADO.exists() else {}
    filas = [f for f in filas if f.get("tipo") != "total"]
    pares = emparejar(filas, paginas, memoria, modulos)
    sin_modulo = set()
    n_nuevas = n_act = n_igual = 0
    for i, f in enumerate(filas):
        mod = buscar_modulo(f.get("curso", ""), modulos)
        if not mod:
            sin_modulo.add(f.get("curso", ""))
        dia = dia_entrega(f.get("fecha_limite", ""))
        bloque = bloque_moodle(f)
        p = pares.get(i)
        if p is None:
            if not crear:
                continue
            props = {"Tarea": titulo(f["nombre"]),
                     "Entrega": {"date": {"start": dia} if dia else None},
                     "Estado": {"status": {"name": hecho_n if hecha(f) else pend_n}},
                     "Tipo": {"select": {"name": deducir_tipo(f)}},
                     "Notas": {"rich_text": [{"type": "text", "text": {"content": bloque}}]}}
            if mod:
                props["Módulo"] = {"relation": [{"id": mod}]}
            print(f"  CREAR      {f['nombre']}  [{f.get('curso', '')}]  entrega={dia or '-'}")
            n_nuevas += 1
            if not simular:
                r = api.llamar("POST", "/pages", {"parent": {"database_id": base}, "properties": props})
                if cmid(f.get("url", "")):
                    memoria[cmid(f["url"])] = sin_guiones(r["id"])
                time.sleep(0.35)
            continue
        cambios, props = [], {}
        if dia and p["entrega"] != dia:
            props["Entrega"] = {"date": {"start": dia}}
            cambios.append(f"entrega {p['entrega'] or '-'} -> {dia}")
        if hecha(f) and p["estado"] != hecho_n:
            props["Estado"] = {"status": {"name": hecho_n}}
            cambios.append(f"estado {p['estado']} -> {hecho_n}")
        if mod and not p["modulos"]:
            props["Módulo"] = {"relation": [{"id": mod}]}
            cambios.append("módulo")
        if bloque_actual(p["notas_items"]) != bloque:
            props["Notas"] = {"rich_text": notas_con_bloque(p["notas_items"], bloque)}
            cambios.append("bloque Moodle en Notas")
        if cmid(f.get("url", "")):
            memoria[cmid(f["url"])] = p["id"]
        if not props:
            n_igual += 1
            continue
        print(f"  ACTUALIZAR {p['titulo']}: " + ", ".join(cambios))
        n_act += 1
        if not simular:
            api.llamar("PATCH", f"/pages/{p['id']}", {"properties": props})
            time.sleep(0.35)
    if not simular:
        GUARDADO.parent.mkdir(exist_ok=True)
        GUARDADO.write_text(json.dumps(memoria), encoding="utf-8")
    if sin_modulo:
        print("\n(aviso) No supe a qué Módulo de Notion corresponden estos cursos de Moodle:")
        for c in sorted(sin_modulo):
            print(f"   - {c}")
        print("   Añade una palabra de su nombre en 'patrones' de modulos.json.")
    return n_nuevas, n_act, n_igual


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sincroniza historial.json con tu base de Notion")
    ap.add_argument("--simular", action="store_true", help="no escribe nada, solo muestra los cambios")
    ap.add_argument("--no-crear", action="store_true", help="no crear filas nuevas, solo actualizar")
    a = ap.parse_args(argv)
    cargar_env()
    token, base = os.environ.get("NOTION_TOKEN", ""), os.environ.get("NOTION_DATABASE", "")
    if not token or not base:
        print("Falta NOTION_TOKEN o NOTION_DATABASE. Copia .env.example como .env y rellénalo (mira el README).")
        return 1
    origen = SALIDA / "historial.json"
    if not origen.exists():
        print("No hay salida/historial.json. Ejecuta primero:  python historial.py")
        return 1
    filas = json.loads(origen.read_text(encoding="utf-8"))
    try:
        n, u, i = sincronizar(filas, Notion(token), id_notion(base), simular=a.simular, crear=not a.no_crear)
    except NotionError as e:
        print(e)
        return 1
    print(f"\n{'SIMULACIÓN (no se escribió nada): ' if a.simular else 'Notion al día: '}"
          f"{n} nuevas, {u} actualizadas, {i} sin cambios.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
