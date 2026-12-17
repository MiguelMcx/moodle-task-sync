"""Historial completo: todas las tareas (pasadas y futuras), si están entregadas y la nota.

Uso:
    python historial.py                 # todos los cursos
    python historial.py --curso Mates   # solo cursos cuyo nombre contenga "Mates"
    python historial.py --notion        # además, sube/actualiza todo en Notion (ver notion_sync.py)
    python historial.py --telegram      # además, te manda un resumen por Telegram
    python historial.py --debug         # guarda las respuestas de Moodle en salida/debug/

Usa los servicios web de Moodle con el token de la app móvil (sesion/token.json, lo crea
login.py): no necesita navegador ni cookies, así que no caduca a las pocas horas.
"""
import argparse
import csv
import html
import json
import re
import sys
from datetime import datetime

from moodle import SALIDA, TOKEN, SesionCaducada, credenciales, url_actividad, ws
from tareas import ZONA

DIAS_LARGOS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES_LARGOS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
                "octubre", "noviembre", "diciembre"]
ESTADO_ENTREGA = {
    "submitted": "Enviado para calificar",
    "draft": "Borrador (no enviado)",
    "reopened": "Reabierto",
    "new": "Todavía no se han realizado envíos",
}
ESTADO_CALIFICACION = {"graded": "Calificado", "notgraded": "Sin calificar"}


def fecha_larga(ts: int | None) -> str:
    """Mismo formato que la web de Moodle en español: 'martes, 20 de octubre de 2026, 23:59'."""
    if not ts:
        return ""
    d = datetime.fromtimestamp(ts, ZONA)
    return f"{DIAS_LARGOS[d.weekday()]}, {d.day} de {MESES_LARGOS[d.month - 1]} de {d.year}, {d:%H:%M}"


def limpio(texto) -> str:
    """Quita etiquetas HTML y entidades (&ndash;, &nbsp;...) de lo que devuelve Moodle."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(texto or ""))).split())


class Depurador:
    def __init__(self, activo: bool):
        self.activo, self.n = activo, 0

    def __call__(self, etiqueta: str, datos) -> None:
        if not self.activo:
            return
        carpeta = SALIDA / "debug"
        carpeta.mkdir(parents=True, exist_ok=True)
        self.n += 1
        (carpeta / f"{self.n:03d}_{etiqueta}.json").write_text(json.dumps(datos, ensure_ascii=False, indent=2),
                                                               encoding="utf-8")


def listar_cursos(userid: int) -> list[dict]:
    cursos = [{"id": int(c["id"]), "nombre": c["fullname"]}
              for c in ws("core_enrol_get_users_courses", userid=userid)]
    return sorted(cursos, key=lambda c: c["nombre"].lower())


def notas_del_curso(curso_id: int, userid: int, depurar: Depurador) -> list[dict]:
    """Filas del informe del calificador (notas, rango, porcentaje y comentario)."""
    datos = ws("gradereport_user_get_grade_items", courseid=curso_id, userid=userid)
    depurar(f"notas{curso_id}", datos)
    items = []
    for g in (datos.get("usergrades") or [{}])[0].get("gradeitems", []):
        tipo = g.get("itemtype")
        if tipo not in ("mod", "course"):
            continue  # categorías y elementos manuales
        items.append({
            "nombre": "Cálculo total Total del curso" if tipo == "course" else limpio(g.get("itemname")),
            "tipo": g.get("itemmodule") if tipo == "mod" else "total",
            "cmid": g.get("cmid"),
            "url": url_actividad(g.get("itemmodule"), g.get("cmid")) if tipo == "mod" else "",
            "nota": limpio(g.get("gradeformatted")) or "-",
            "rango": limpio(g.get("rangeformatted")),
            "porcentaje": limpio(g.get("percentageformatted")) or "-",
            "comentario": limpio(g.get("feedback")),
        })
    return items


def tarea(a: dict, depurar: Depurador) -> dict:
    """Una tarea con el estado de tu entrega."""
    s = ws("mod_assign_get_submission_status", assignid=a["id"])
    depurar(f"tarea_{a['cmid']}", s)
    intento = s.get("lastattempt") or {}
    sub = intento.get("submission") or {}
    estado = sub.get("status") or "new"
    return {
        "nombre": a["name"],
        "tipo": "assign",
        "url": url_actividad("assign", a["cmid"]),
        "fecha_limite": fecha_larga(a.get("duedate")),
        "estado_entrega": ESTADO_ENTREGA.get(estado, estado),
        "entregada": estado == "submitted",
        "estado_calificacion": ESTADO_CALIFICACION.get(intento.get("gradingstatus"), intento.get("gradingstatus") or ""),
        "ultima_modificacion": fecha_larga(sub.get("timemodified")) if estado != "new" else "",
        "nota": limpio((s.get("feedback") or {}).get("gradefordisplay")) or "-",
    }


def recoger(cursos: list[dict], userid: int, depurar: Depurador) -> list[dict]:
    datos = ws("mod_assign_get_assignments", courseids=[c["id"] for c in cursos])
    depurar("tareas", datos)
    tareas_por_curso = {c["id"]: c.get("assignments", []) for c in datos.get("courses", [])}
    filas = []
    for c in cursos:
        print(f"> {c['nombre']}")
        por_cmid = {}
        for a in tareas_por_curso.get(c["id"], []):
            try:
                por_cmid[a["cmid"]] = tarea(a, depurar)
            except SesionCaducada:
                raise
            except Exception as e:
                print(f"  (aviso) no pude leer '{a['name']}': {e}")
        totales = []
        try:
            notas = notas_del_curso(c["id"], userid, depurar)
        except SesionCaducada:
            raise
        except Exception as e:
            print(f"  (aviso) no pude leer las notas: {e}")
            notas = []
        for g in notas:
            fila = {k: v for k, v in g.items() if k != "cmid"}
            if g["tipo"] == "total":
                totales.append(fila)
            elif g["cmid"] in por_cmid:
                destino = por_cmid[g["cmid"]]
                destino.update({k: g[k] for k in ("rango", "porcentaje", "comentario")})
                if g["nota"] != "-":
                    destino["nota"] = g["nota"]
            else:  # cuestionarios y otras actividades que no son tareas
                por_cmid[g["cmid"] or g["nombre"]] = fila
        for it in list(por_cmid.values()) + totales:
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
    ap.add_argument("--sin-detalle", action="store_true", help=argparse.SUPPRESS)  # ya no hace falta; se acepta por compatibilidad
    ap.add_argument("--notion", action="store_true", help="al terminar, sincronizar con tu base de Notion")
    ap.add_argument("--simular-notion", action="store_true", help="como --notion pero sin escribir (solo muestra los cambios)")
    ap.add_argument("--telegram", action="store_true", help="al terminar, enviar un resumen por Telegram")
    ap.add_argument("--debug", action="store_true", help="guardar las respuestas de Moodle en salida/debug")
    a = ap.parse_args()

    if not TOKEN.exists():
        print("No hay token guardado. Ejecuta primero:  python login.py")
        return 1

    try:
        userid = credenciales()["userid"]
        cursos = listar_cursos(userid)
        if a.curso:
            cursos = [c for c in cursos if a.curso.lower() in c["nombre"].lower()]
        if not cursos:
            print("No encontré cursos.")
            return 1
        filas = recoger(cursos, userid, Depurador(a.debug))
    except SesionCaducada as e:
        print(f"La sesión ha caducado ({e}). Vuelve a ejecutar:  python login.py")
        if a.telegram:
            import telegram_aviso
            telegram_aviso.avisar_caducada()
        return 1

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
