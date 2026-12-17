FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY domovoy ./domovoy
COPY apps ./apps
COPY config/config.yml ./config.yml

ENV DOMOVOY_CONFIG=/app/config.yml \
    DOMOVOY_APP_PATH=/app/apps

CMD ["python", "-m", "domovoy"]
