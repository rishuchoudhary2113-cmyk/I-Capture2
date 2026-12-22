FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV PORT=8000 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD gunicorn "app.main:create_app()" --bind 0.0.0.0:${PORT} --workers 2 --threads 4 --timeout 150
