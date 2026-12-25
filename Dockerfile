FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY assets/ ./assets/
COPY main.py maishift_check.py maishift_cache.py maishift_image.py guild_settings.py ./

CMD ["python", "main.py"]
