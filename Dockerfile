FROM python:3.12-slim

WORKDIR /app

COPY . .
RUN pip install --no-cache-dir .

RUN useradd --create-home --uid 1000 appuser && chown -R appuser:appuser /app
USER appuser
