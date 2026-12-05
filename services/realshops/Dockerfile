FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
COPY pyproject.toml ./
COPY app ./app
RUN pip install ".[dev]"
COPY tests ./tests
RUN chmod -R a+rX /srv
RUN useradd --create-home realshops && mkdir /data && chown realshops /data
USER realshops
EXPOSE 8005
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8005"]
