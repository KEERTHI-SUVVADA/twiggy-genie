FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m twiggy
COPY backend backend
COPY scripts scripts
COPY tests tests
COPY alembic.ini .
USER twiggy
CMD ["python","-m","backend.serve"]
