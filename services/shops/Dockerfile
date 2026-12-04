FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
COPY pyproject.toml ./
COPY app ./app
RUN pip install ".[dev]"
COPY tests ./tests
RUN useradd --create-home shops
USER shops
EXPOSE 8001
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8001"]
