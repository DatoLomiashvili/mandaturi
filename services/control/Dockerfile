FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv
COPY pyproject.toml ./
COPY app ./app
# dev extras are included so `docker compose run --rm control pytest` works
RUN pip install ".[dev]"
COPY tests ./tests
# Make the code readable by the unprivileged user whatever the file modes are on the host
# (e.g. files saved as owner-only on macOS).
RUN chmod -R a+rX /srv

RUN useradd --create-home control && mkdir /data && chown control /data
USER control

EXPOSE 8000 8100
CMD ["python", "-m", "app.main"]
