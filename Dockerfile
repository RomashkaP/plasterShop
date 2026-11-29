# Используем официальный Python-образ
FROM python:3.14-slim

# Устанавливаем переменные окружения для Python
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Устанавливаем зависимости для PostgreSQL
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Устанавливаем рабочую директорию
WORKDIR /app

# Копируем зависимости
COPY requirements.txt /app/
RUN pip install --upgrade pip && pip install -r requirements.txt

# Копируем весь проект
COPY . /app/

# Собираем статику (для WhiteNoise)
# RUN python manage.py collectstatic --no-input

# Создаем непривилегированного пользователя
RUN adduser --disabled-password --gecos '' appuser && \
    chown -R appuser:appuser /app
USER appuser

# Указываем порт (должен совпадать с портом в Container Apps)
EXPOSE 8000

# Команда запуска
CMD ["gunicorn", "plaster_shop.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "4"]