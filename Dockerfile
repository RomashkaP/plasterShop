# Используем официальный Python-образ
FROM python:3.14.10-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

# Устанавливаем переменные окружения для Python
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# psycopg загружает системную libpq из зависимостей libpq-dev.
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Устанавливаем рабочую директорию
WORKDIR /app

# Копируем зависимости
COPY requirements.txt /app/
RUN python -m pip install pip==26.3 && python -m pip install -r requirements.txt

# Копируем весь проект
COPY . /app/

# Создаем непривилегированного пользователя
RUN groupadd --gid 10001 appuser && \
    useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser && \
    mkdir -p /app/staticfiles /app/media && \
    install -d -m 0700 -o appuser -g appuser /var/lib/plaster-shop/blog-private && \
    chown -R appuser:appuser /app
USER appuser

# Указываем порт (должен совпадать с портом в Container Apps)
EXPOSE 8000

# Команда запуска
CMD ["gunicorn", "plaster_shop.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "4"]
