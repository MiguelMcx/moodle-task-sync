<div align="center">

# 📚 moodle-task-sync

**Tus tareas, entregas y notas de Moodle, al día en Notion y resumidas en Telegram.**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33)](https://playwright.dev/python/)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](#-servidor-con-docker)
[![Notion](https://img.shields.io/badge/Notion-sync-000000?logo=notion&logoColor=white)](#-sincronizar-con-notion)
[![Telegram](https://img.shields.io/badge/Telegram-resumen-26A5E4?logo=telegram&logoColor=white)](#-resumen-por-telegram)
[![Licencia MIT](https://img.shields.io/badge/Licencia-MIT-yellow.svg)](LICENSE)

[Inicio rápido](#-inicio-rápido) ·
[Comandos](#-comandos) ·
[Notion](#-sincronizar-con-notion) ·
[Telegram](#-resumen-por-telegram) ·
[Docker](#-servidor-con-docker) ·
[Privacidad](#-privacidad)

</div>

---

## ✨ Qué hace

- **Historial completo** de tareas, pasadas y futuras, con estado de entrega, nota y comentarios.
- **Próximas fechas** exportadas a CSV y JSON.
- **Sincronización con Notion** sin pisar tus apuntes, con modo simulación.
- **Resumen por Telegram**: vencidas sin entregar, próximas entregas y notas nuevas.
- **Ejecución diaria** en tu PC o en un servidor con Docker, con aviso si el token deja de valer.
- **Sin guardar tu contraseña**: entras tú a mano una vez y se reutiliza la sesión.

```mermaid
flowchart LR
    A["🔑 login.py<br/>entras tú a mano"] --> S[("Sesión guardada")]
    S --> T["tareas.py<br/>próximas fechas"]
    S --> H["historial.py<br/>entregas y notas"]
    T --> C1["salida/tareas.csv · .json"]
    H --> C2["salida/historial.csv · .json"]
    C2 --> N["Notion"]
    C2 --> G["Telegram"]
```

## 🚀 Inicio rápido

Necesitas **Python 3.10 o superior** y **Google Chrome o Microsoft Edge**.

### 1. Instala

```bash
git clone https://github.com/MiguelMcx/moodle-task-sync.git
cd moodle-task-sync

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

### 2. Configura

Copia `.env.example` como `.env` y pon la dirección del Moodle de tu centro:

```ini
MOODLE_URL=https://moodle.ejemplo.org
```

> [!IMPORTANT]
> `MOODLE_URL` es obligatoria: sin ella los scripts no arrancan.

### 3. Inicia sesión y saca tus tareas

```bash
python login.py       # se abre tu Chrome o Edge y entras tú a mano
python historial.py   # todas las tareas, entregas y notas
```

Se usa tu navegador real porque Google bloquea el login en navegadores automatizados. Además de las cookies, `login.py` guarda un token de la app móvil de Moodle (`sesion/token.json`): es lo que usan todos los demás scripts, sin navegador, y dura meses. Si un script dice que la sesión caducó, repite `python login.py`.

## 🧰 Comandos

| Comando | Qué hace | Genera |
|---|---|---|
| `python login.py` | Guarda tu sesión de Moodle y un token de la app móvil | `sesion/estado.json`, `sesion/token.json` |
| `python tareas.py` | Lista las fechas de los próximos 60 días | `salida/tareas.csv` y `.json` |
| `python historial.py` | Todas las tareas, si están entregadas y la nota | `salida/historial.csv` y `.json` |
| `python notion_sync.py` | Lleva el historial a tu base de Notion | — |
| `python telegram_aviso.py` | Envía el resumen a tu móvil | — |

<details>
<summary><b>Todas las opciones</b></summary>

<br/>

| Script | Opción | Efecto |
|---|---|---|
| `tareas.py` | `--dias 120` | Mira más días hacia delante |
| | `--pasadas 14` | Incluye las vencidas en los últimos 14 días |
| | `--telegram` | Avisa por Telegram si el token ha dejado de valer |
| `historial.py` | `--curso Mates` | Solo los cursos cuyo nombre contenga ese texto |
| | `--notion` | Sincroniza con Notion al terminar |
| | `--simular-notion` | Muestra los cambios sin escribir en Notion |
| | `--telegram` | Envía el resumen al terminar |
| | `--debug` | Guarda las respuestas de Moodle en `salida/debug/` |
| `notion_sync.py` | `--simular` | No escribe nada |
| | `--no-crear` | Solo actualiza filas existentes |
| `telegram_aviso.py` | `--obtener-chat` | Muestra tu chat ID |
| | `--test` | Envía un mensaje de prueba |
| | `--probar` | Muestra el resumen sin enviarlo |
| | `--dias 7` | Ventana de próximas entregas (14 por defecto) |
| | `--vencidas 10` | Ventana de vencidas (14 por defecto) |

> [!WARNING]
> Los archivos de `--debug` contienen tus datos. No los compartas sin revisarlos.

</details>

## 🗂 Sincronizar con Notion

### Tu base de datos

Necesita estas columnas, con estos nombres y tipos:

| Columna | Tipo en Notion |
|---|---|
| `Tarea` | Título |
| `Entrega` | Fecha |
| `Estado` | Estado |
| `Módulo` | Relación con tu base de Módulos |
| `Tipo` | Selección |
| `Notas` | Texto |

### Preparación (una vez)

1. En [notion.so/profile/integrations](https://www.notion.so/profile/integrations), crea una integración y copia el token.
2. En Notion, abre la página que contiene tus bases de Tareas y de Módulos → **•••** → **Conexiones** → añade la integración.
3. En `.env`, pon el token en `NOTION_TOKEN` y el enlace de tu base de tareas en `NOTION_DATABASE`.
4. Copia `modulos.json` como `modulos.local.json` y cambia los IDs de ejemplo por los de tus páginas de Módulos.

### Uso

Simula primero para ver qué cambiaría:

```bash
python historial.py --curso "Matemáticas" --simular-notion
python historial.py --curso "Matemáticas" --notion
```

### Qué toca y qué no

Cada tarea de Moodle se empareja con una fila por el enlace que haya en `Notas` o, si no, por el título. Si no hay ninguna, se crea una nueva.

| Columna | En filas que ya existen |
|---|---|
| `Entrega` | Se actualiza si cambió la fecha |
| `Estado` | Pasa a *Done* si está entregada o calificada; nunca retrocede |
| `Módulo` | Solo se rellena si estaba vacío |
| `Notas` | Se añade o renueva el bloque `— Moodle —` al final |
| `Tarea`, `Tipo` | No se tocan |

> [!IMPORTANT]
> Escribe tus apuntes **por encima** del bloque `— Moodle —`. Todo lo que quede debajo se sustituye en la siguiente sincronización.

- Si Moodle cierra a las 00:00, la entrega se apunta el día anterior.
- El módulo se deduce por `codigo`, `nombre` o `alias` de `modulos.local.json`. Si un curso no se reconoce, el script te avisa: añade una palabra de su nombre en `patrones`.

## 📲 Resumen por Telegram

Así se ve (datos de ejemplo):

> 📚 **Moodle · 12 ene**
>
> ⚠️ **Vencidas sin entregar**<br/>
> • **Ejercicios del tema 3** [MAT] — venció ayer (dom 11 ene 23:59)
>
> ⏰ **Próximos 14 días**<br/>
> • **Proyecto final** [PRO] — en 4 días (vie 16 ene 23:59)
>
> 🆕 **Notas nuevas**<br/>
> • Ejercicios del tema 2 [MAT]: **8,50** (rango 0–10)

### Preparación (una vez)

1. En Telegram, abre **@BotFather** → `/newbot` y copia el token.
2. Abre tu bot nuevo y pulsa **Iniciar** (o escribe `/start`).
3. Pon el token en `TELEGRAM_TOKEN` dentro de `.env` y ejecuta `python telegram_aviso.py --obtener-chat`.
4. Copia el número que sale en `TELEGRAM_CHAT_ID`.

### Uso

```bash
python telegram_aviso.py --probar                            # ver sin enviar
python historial.py --curso "Matemáticas" --notion --telegram   # todo seguido
```

La primera vez no avisa de notas nuevas: solo las memoriza.

### Comandos del bot

`python telegram_bot.py` deja el bot escuchando y te responde (solo a tu chat) con datos de Moodle
en directo, usando `sesion/token.json`:

| Comando | Qué responde |
|---|---|
| `/tareasfalta` | Tareas sin entregar: pendientes y vencidas |
| `/tareashechas` | Tareas entregadas, por módulo, con la nota si la hay |
| `/examenes` | Cuestionarios que aún no han cerrado y eventos con «examen», «prueba», «test»… |

Para ver una respuesta sin Telegram: `python telegram_bot.py --probar tareasfalta`.

## ⏱ Automatizar cada día

### En tu PC

**Windows** — Programador de tareas → tarea diaria:

| Campo | Valor |
|---|---|
| Programa | `C:\ruta\moodle-task-sync\.venv\Scripts\python.exe` |
| Argumentos | `historial.py --notion --telegram` |
| Iniciar en | La carpeta del proyecto |

**Mac / Linux** — `crontab -e`:

```cron
0 8 * * * cd /ruta/moodle-task-sync && .venv/bin/python historial.py --notion --telegram
```

### 🐳 Servidor con Docker

El login con Google necesita ventana, así que **se hace en tu PC** y el servidor reutiliza la sesión.

**1. En tu PC**, genera la sesión:

```bash
python login.py
```

**2. En el servidor**, clona el repositorio. Después copia desde tu PC los archivos privados:

```bash
scp .env modulos.local.json usuario@servidor:/opt/moodle-task-sync/
scp sesion/token.json usuario@servidor:/opt/moodle-task-sync/sesion/
# Si ya has usado Notion y Telegram, copia también su memoria:
scp sesion/notion.json sesion/telegram.json usuario@servidor:/opt/moodle-task-sync/sesion/
```

Solo hace falta `token.json`: ni `estado.json` ni `sesion/perfil_chrome` (tu perfil del navegador).

**3. Construye y prueba** en el servidor:

```bash
cd /opt/moodle-task-sync
docker compose build
docker compose run --rm moodle python historial.py --simular-notion
docker compose run --rm moodle
```

**4. Prográmalo** con `crontab -e`:

```cron
# Cada día a las 08:00: Moodle -> Notion -> Telegram
0 8 * * * cd /opt/moodle-task-sync && docker compose run --rm moodle >> cron.log 2>&1
# Cada 3 h: tareas nuevas y aviso si el token deja de valer
0 */3 * * * cd /opt/moodle-task-sync && docker compose run --rm moodle python tareas.py --telegram >> cron.log 2>&1
```

**5. Bot de Telegram** (opcional), siempre encendido y se reinicia solo:

```bash
docker compose up -d bot
docker compose logs -f bot
```

En el servidor todo va por los servicios web de Moodle con `sesion/token.json`, igual que la app móvil: no hay cookies que caduquen a las pocas horas ni navegador en la imagen. Si el token deja de valer (caduca a los meses, cierras sesión en todos los dispositivos o cambias la contraseña) recibes un aviso por Telegram (como mucho uno cada 12 h): repite `python login.py` en tu PC y vuelve a copiar `sesion/token.json`.

## 🔒 Privacidad

> [!CAUTION]
> `sesion/estado.json` y `sesion/token.json` equivalen a tener tu cuenta de Moodle abierta. No lo compartas ni lo subas a GitHub.

- Tu contraseña nunca se guarda.
- `.env`, `sesion/`, `salida/` y `modulos.local.json` están en `.gitignore`.
- La imagen de Docker no lleva secretos: se montan al arrancar. Protege esa carpeta en el servidor.

## 📄 Licencia

[MIT](LICENSE) © MiguelMcx
