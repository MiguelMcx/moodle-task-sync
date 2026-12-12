"""Historial completo: todas las tareas (pasadas y futuras), si están entregadas y la nota.

Uso:
    python historial.py                 # todos los cursos
    python historial.py --curso Mates   # solo cursos cuyo nombre contenga "Mates"
    python historial.py --sin-detalle   # más rápido: no abre cada tarea una por una
    python historial.py --notion        # además, sube/actualiza todo en Notion (ver notion_sync.py)
    python historial.py --telegram      # además, te manda un resumen por Telegram
    python historial.py --debug         # guarda el HTML de las páginas en salida/debug/

Lee el listado de Tareas de cada curso (todas, con o sin nota), el "Informe del
calificador" (notas y comentarios) y la página de cada tarea (detalle de la entrega). Se basa en el HTML estándar de Moodle 4.x.
"""
import argparse
import csv
import json
import re
import sys
import time

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from moodle import BASE_URL, ESTADO, SALIDA
from tareas import SesionCaducada, llamar_servicio

PAUSA = 0.2  # segundos entre peticiones, por cortesía con el servidor
NO_ENTREGADO = ("no enviado", "no entregado", "not submitted", "no submission", "borrador", "draft", "sin entrega")


def txt(el) -> str:
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


class Cliente:
    def __init__(self, contexto, depurar: bool):
        self.ctx = contexto
        self.depurar = depurar
        self.n = 0

    def html(self, url: str, etiqueta: str) -> str:
        time.sleep(PAUSA)
        r = self.ctx.request.get(url)
        if "/login/" in r.url:
            raise SesionCaducada()
        if not r.ok:
            raise RuntimeError(f"HTTP {r.status} en {url}")
        cuerpo = r.text()
        if self.depurar:
            carpeta = SALIDA / "debug"
            carpeta.mkdir(parents=True, exist_ok=True)
            self.n += 1
            (carpeta / f"{self.n:03d}_{etiqueta}.html").write_text(cuerpo, encoding="utf-8")
        return cuerpo


def listar_cursos(cli: Cliente, sesskey: str) -> list[dict]:
    try:
        data = llamar_servicio(
            cli.ctx, sesskey, "core_course_get_enrolled_courses_by_timeline_classification",
            {"classification": "all", "limit": 0, "offset": 0, "sort": "fullname"},
        )
        cursos = [{"id": int(c["id"]), "nombre": c["fullname"]} for c in data.get("courses", [])]
        if cursos:
            return cursos
    except SesionCaducada:
        raise
    except Exception as e:  # pasamos al plan B
        print(f"(aviso) lista de cursos por el servicio falló: {e}")
    # Plan B: enlaces de la página de calificaciones
    soup = BeautifulSoup(cli.html(f"{BASE_URL}/grade/report/overview/index.php", "overview"), "html.parser")
    vistos, cursos = set(), []
    for a in soup.select('a[href*="/grade/report/user/index.php?id="]'):
        m = re.search(r"[?&]id=(\d+)", a["href"])
        if m and int(m.group(1)) not in vistos:
            vistos.add(int(m.group(1)))
            cursos.append({"id": int(m.group(1)), "nombre": txt(a)})
    return cursos


def parsear_notas(html: str) -> list[dict]:
    """Filas del informe del calificador de un curso."""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for tr in soup.select("table.user-grade tr"):
        th = tr.select_one("th.column-itemname")
        if not th:
            continue
        a = th.find("a", href=True)
        nombre = txt(a) if a else txt(th)
        href = a["href"] if a else ""
        m = re.search(r"/mod/(\w+)/view\.php\?id=(\d+)", href)
        if not m and "total" not in nombre.lower():
            continue  # categorías y filas sin actividad
        celda = lambda c: re.split(r"\s*Acciones\b", txt(tr.select_one(f"td.column-{c}")))[0].strip()
        items.append({
            "nombre": nombre,
            "tipo": m.group(1) if m else "total",
            "url": href if m else "",
            "nota": celda("grade"),
            "rango": celda("range"),
            "porcentaje": celda("percentage"),
            "comentario": celda("feedback"),
        })
    return items


def buscar(filas: dict, *claves: str) -> str:
    for k, v in filas.items():
        if any(c in k.lower() for c in claves):
            return v
    return ""


def es_entregada(estado: str) -> bool:
    bajo = estado.lower()
    return bool(estado) and ("enviado" in bajo or "submitted" in bajo) and not any(x in bajo for x in NO_ENTREGADO)


def cmid(url: str) -> str:
    m = re.search(r"[?&]id=(\d+)", url)
    return m.group(1) if m else ""


def parsear_indice_tareas(html: str) -> list[dict]:
    """Listado de TODAS las tareas del curso (/mod/assign/index.php), con o sin nota."""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for tabla in soup.select("table.generaltable"):
        cab = []
        for tr in tabla.find_all("tr"):
            celdas = tr.find_all(["th", "td"])
            if tr.find("th") and not tr.find("a", href=re.compile(r"/mod/assign/view\.php")):
                cab = [txt(c).lower() for c in celdas]
                continue
            a = tr.find("a", href=re.compile(r"/mod/assign/view\.php"))
            if not a:
                continue
            valores = [txt(c) for c in celdas]
            def col(*claves, excluir=()):
                for i, h in enumerate(cab):
                    if i < len(valores) and any(c in h for c in claves) and not any(x in h for x in excluir):
                        return valores[i]
                return ""
            items.append({
                "nombre": txt(a),
                "tipo": "assign",
                "url": a["href"],
                "fecha_limite": col("fecha", "due"),
                "estado_entrega": col("entrega", "submission", excluir=("fecha", "due")),
                "nota": col("calificación", "grade"),
            })
    return items


def parsear_entrega(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    filas = {}
    for tr in soup.select("table.generaltable tr"):
        th, td = tr.find("th"), tr.find("td")
        if th and td:
            filas[txt(th)] = txt(td)
    estado = buscar(filas, "estado de la entrega", "submission status")
    fecha = buscar(filas, "fecha de entrega", "due date")
    if not fecha:
        m = re.search(r"(?:Entrega|Due):\s*(.+?)(?:\s+Apertura|\s+Opened|$)", txt(soup.select_one('[data-region="activity-dates"]')))
        fecha = m.group(1) if m else ""
    entregada = es_entregada(estado)
    return {
        "fecha_limite": fecha,
        "estado_entrega": estado,
        "entregada": entregada,
        "estado_calificacion": buscar(filas, "estado de la calificación", "grading status"),
        "ultima_modificacion": buscar(filas, "última modificación", "last modified"),
        "nota_en_tarea": next((v for k, v in filas.items() if k.strip().lower() in ("calificación", "grade")), ""),
    }


def recoger(cli: Cliente, cursos: list[dict], detalle: bool) -> list[dict]:
    filas = []
    for c in cursos:
        print(f"> {c['nombre']}")
        # 1) Todas las tareas del curso (con o sin nota)
        try:
            indice = parsear_indice_tareas(cli.html(f"{BASE_URL}/mod/assign/index.php?id={c['id']}", f"tareas{c['id']}"))
        except SesionCaducada:
            raise
        except Exception as e:
            print(f"  (aviso) no pude leer el listado de tareas: {e}")
            indice = []
        por_id = {}
        for it in indice:
            it["entregada"] = es_entregada(it["estado_entrega"])
            por_id[cmid(it["url"])] = it
        # 2) Notas, rango y comentarios del informe del calificador
        totales = []
        for g in parsear_notas(cli.html(f"{BASE_URL}/grade/report/user/index.php?id={c['id']}", f"notas{c['id']}")):
            if g["tipo"] == "total":
                totales.append(g)
            elif cmid(g["url"]) in por_id:
                destino = por_id[cmid(g["url"])]
                destino.update({k: g[k] for k in ("rango", "porcentaje", "comentario")})
                if g["nota"] and g["nota"] != "-":
                    destino["nota"] = g["nota"]
            else:  # cuestionarios y otras actividades que no son tareas
                por_id[cmid(g["url"]) or g["nombre"]] = g
        # 3) Detalle de cada tarea (estado de calificación, última modificación...)
        if detalle:
            for it in por_id.values():
                if it["tipo"] != "assign":
                    continue
                try:
                    extra = parsear_entrega(cli.html(it["url"], f"tarea_{cmid(it['url'])}"))
                    for k, v in extra.items():
                        if v or k not in it:
                            it[k] = v
                    if (not it.get("nota") or it["nota"] == "-") and extra["nota_en_tarea"]:
                        it["nota"] = extra["nota_en_tarea"]
                except SesionCaducada:
                    raise
                except Exception as e:
                    print(f"  (aviso) no pude leer '{it['nombre']}': {e}")
        for it in list(por_id.values()) + totales:
            filas.append({"curso": c["nombre"], **it})
    return filas


def guardar(filas: list[dict]) -> None:
    SALIDA.mkdir(exist_ok=True)
    (SALIDA / "historial.json").write_text(json.dumps(filas, ensure_ascii=False, indent=2), encoding="utf-8")
    campos = ["curso", "nombre", "tipo", "fecha_limite", "estado_entrega", "entregada", "nota", "rango",
              "estado_calificacion", "comentario", "url"]
    with open(SALIDA / "historial.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore", delimiter=";")
        w.writeheader()
        w.writerows(filas)


def imprimir(filas: list[dict]) -> None:
    actual = None
    for f in filas:
        if f["curso"] != actual:
            actual = f["curso"]
            print(f"\n=== {actual} ===")
        if f["tipo"] == "total":
            print(f"   {f['nombre']}: {f.get('nota') or '-'}")
            continue
        entrega = "ENTREGADA   " if f.get("entregada") else ("sin entregar " if f["tipo"] == "assign" else "             ")
        print(f" - {f['nombre']} | {f.get('fecha_limite') or '-'} | {entrega} | nota: {f.get('nota') or '-'} {('/ ' + f['rango']) if f.get('rango') else ''}")
    print(f"\n{len(filas)} filas. Guardado en {SALIDA}/historial.json y historial.csv")


def main() -> int:
    ap = argparse.ArgumentParser(description="Historial de tareas, entregas y notas de Moodle")
    ap.add_argument("--curso", help="filtrar cursos por texto en el nombre")
    ap.add_argument("--sin-detalle", action="store_true", help="no abrir cada tarea (más rápido; sigue mostrando entrega y nota)")
    ap.add_argument("--notion", action="store_true", help="al terminar, sincronizar con tu base de Notion")
    ap.add_argument("--simular-notion", action="store_true", help="como --notion pero sin escribir (solo muestra los cambios)")
    ap.add_argument("--telegram", action="store_true", help="al terminar, enviar un resumen por Telegram")
    ap.add_argument("--debug", action="store_true", help="guardar el HTML de cada página en salida/debug")
    a = ap.parse_args()

    if not ESTADO.exists():
        print("No hay sesión guardada. Ejecuta primero:  python login.py")
        return 1

    with sync_playwright() as p:
        navegador = p.chromium.launch(headless=True)
        contexto = navegador.new_context(storage_state=str(ESTADO))
        pagina = contexto.new_page()
        try:
            pagina.goto(f"{BASE_URL}/my/", wait_until="domcontentloaded")
            sesskey = pagina.evaluate("() => (window.M && M.cfg && M.cfg.sesskey) || null")
            if "/login/" in pagina.url or not sesskey:
                raise SesionCaducada()
            cli = Cliente(contexto, a.debug)
            cursos = listar_cursos(cli, sesskey)
            if a.curso:
                cursos = [c for c in cursos if a.curso.lower() in c["nombre"].lower()]
            if not cursos:
                print("No encontré cursos.")
                return 1
            filas = recoger(cli, cursos, detalle=not a.sin_detalle)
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
    codigo = 0
    if a.notion or a.simular_notion:
        import notion_sync
        codigo = notion_sync.main(["--simular"] if a.simular_notion else [])
    if a.telegram:
        import telegram_aviso
        codigo = telegram_aviso.main([]) or codigo
    return codigo


if __name__ == "__main__":
    sys.exit(main())
