FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /code

# Dependencies first: this layer is cached until requirements.txt changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Application code (app/ includes the email templates).
COPY app ./app
COPY main.py .

# Run as an unprivileged user; output/ is where previews are written.
RUN useradd --create-home appuser && mkdir -p /code/output && chown appuser /code/output
USER appuser

ENTRYPOINT ["python", "main.py"]
CMD ["check-db"]
