FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN SECRET_KEY=solo-para-compilar python manage.py collectstatic --noinput \
 && useradd -m sitio && mkdir -p /datos/media && chown -R sitio /datos
USER sitio
ENV MEDIA_ROOT=/datos/media
EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py createcachetable && exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8000} --workers ${WORKERS:-3}"]
