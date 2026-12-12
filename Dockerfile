FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    TZ=Europe/Madrid \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

COPY requirements.txt .
# libatomic1: el driver de Playwright (Node) lo necesita antes de poder instalar nada
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

# Solo el código y el ejemplo de módulos. Los secretos NO van en la imagen:
# .env, sesion/ y modulos.local.json se pasan al arrancar (ver docker-compose.yml).
COPY *.py modulos.json ./

# Una ejecución y termina; lo lanza el cron del servidor.
CMD ["python", "historial.py", "--notion", "--telegram"]
