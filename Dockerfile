FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    TZ=Europe/Madrid

WORKDIR /app

# En el servidor todo va por los servicios web de Moodle con el token: no hace falta navegador.
# (Playwright solo lo usa login.py, que se ejecuta en tu PC.)
COPY requirements.txt .
RUN grep -vi '^playwright' requirements.txt > /tmp/req.txt \
 && pip install --no-cache-dir -r /tmp/req.txt

# Solo el código y el ejemplo de módulos. Los secretos NO van en la imagen:
# .env, sesion/ y modulos.local.json se pasan al arrancar (ver docker-compose.yml).
COPY *.py modulos.json ./

# Una ejecución y termina; lo lanza el cron del servidor.
CMD ["python", "historial.py", "--notion", "--telegram"]
