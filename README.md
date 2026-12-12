# moodle-task-sync

Saca tareas y fechas de entrega de tu Moodle con Playwright.

## Instalación (una vez)

    python -m venv .venv
    # Windows: .venv\Scripts\activate     Mac/Linux: source .venv/bin/activate
    pip install -r requirements.txt
    playwright install chromium

## Configuración

Copia `.env.example` como `.env` y pon en `MOODLE_URL` la dirección del Moodle de tu centro
(por ejemplo `https://moodle.ejemplo.org`). Es **obligatoria**: sin ella los scripts no arrancan.

## Uso

1. `python login.py`  → se abre tu Chrome (o Edge) normal, entras tú a mano con Google. Guarda la sesión.
   (Se usa Chrome real porque Google bloquea el login en navegadores automatizados.)
2. `python tareas.py` → lista tareas y crea `salida/tareas.json` y `salida/tareas.csv`.

3. `python historial.py` → TODAS las tareas (pasadas incluidas), si están entregadas y la nota.
   Crea `salida/historial.csv` y `.json`. Opciones: `--curso DAW`, `--sin-detalle` (más rápido),
   `--debug` (guarda el HTML en `salida/debug/`; contiene tus datos, no lo compartas sin mirarlo).

Opciones de tareas.py: `--dias 120` (más futuro), `--pasadas 14` (incluye vencidas recientes).

Si dice que la sesión caducó, repite el paso 1.

## Privacidad

`sesion/estado.json` equivale a tu sesión iniciada: no lo compartas ni lo subas a GitHub
(ya está en `.gitignore`). Tu contraseña nunca se guarda.

## Notion (tu base "Tareas y entregas")

Preparación, una vez:

1. https://www.notion.so/profile/integrations → "Nueva integración" → copia el token.
2. En Notion abre la página **IA y Big Data · Apuntes** → "•••" → "Conexiones" → añade tu
   integración. (Así ve la base de Tareas y también la de Módulos.)
3. En tu `.env`, pega el token en `NOTION_TOKEN` y el enlace de tu base en `NOTION_DATABASE`.
4. Copia `modulos.json` como `modulos.local.json` y cambia los IDs de ejemplo por los de tus
   páginas de Módulos (este archivo no se sube a git).

Uso (primero siempre en simulación, para ver qué haría sin escribir nada):

    python historial.py --curso "Big Data" --simular-notion
    python historial.py --curso "Big Data" --notion

Qué hace con tu base:

- Empareja cada tarea de Moodle con una fila tuya por el enlace de Moodle que haya en
  *Notas* o, si no, por el título. Si no encuentra ninguna, crea una fila nueva.
- En filas existentes solo toca: **Entrega** (si cambió la fecha), **Estado** (lo sube a
  Done si está entregada o calificada; nunca lo baja), **Módulo** (si estaba vacío) y un
  bloque "— Moodle —" al final de **Notas** con cierre, estado de entrega, nota y enlace.
  Tus textos y enlaces en Notas no se tocan. No cambia **Tipo**.
- Si Moodle cierra a las 00:00, pone el día anterior (como ya lo tenías apuntado).
- El **Módulo** se deduce por código (5071-5075), nombre o siglas (MIA, SAA, PIA, SBD, BDA).
  Si un curso de Moodle no se reconoce, el script lo avisa; añade una palabra de su nombre
  en `patrones` dentro de `modulos.local.json`.

Opciones de `notion_sync.py`: `--simular`, `--no-crear` (solo actualiza filas existentes).

## Telegram (resumen en tu móvil)

Preparación, una vez:

1. En Telegram abre **@BotFather** → `/newbot` → pon nombre y usuario → copia el token.
2. Abre tu bot nuevo y pulsa **Iniciar** (o escribe `/start`).
3. Pega el token en `.env` (`TELEGRAM_TOKEN=`) y ejecuta `python telegram_aviso.py --obtener-chat`.
   Copia el número que sale en `.env` como `TELEGRAM_CHAT_ID=`.

Uso:

    python telegram_aviso.py --probar        # ver el mensaje sin enviarlo
    python historial.py --curso "Big Data" --notion --telegram   # todo seguido

El mensaje incluye: vencidas sin entregar (últimos 14 días), próximas (14 días) y notas
nuevas desde la última vez (la primera vez no avisa de notas, solo las memoriza).
Opciones: `--dias 7`, `--vencidas 10`.

### Automático cada día

- Windows: "Programador de tareas" → tarea diaria → programa
  `C:\ruta\moodle-tareas\.venv\Scripts\python.exe`, argumentos
  `historial.py --curso "Big Data" --notion --telegram`, "Iniciar en" la carpeta del proyecto.
- Mac/Linux: `crontab -e` y añade
  `0 8 * * * cd /ruta/moodle-tareas && .venv/bin/python historial.py --curso "Big Data" --notion --telegram`

Cuando la sesión de Moodle caduque, el script avisará y habrá que repetir `python login.py`.

## Licencia

[MIT](LICENSE)
