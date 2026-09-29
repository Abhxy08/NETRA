# NETRA — one container serving both the API and the UI.
# Built for Hugging Face Spaces (Docker SDK), but it is a plain container and
# runs anywhere: `docker build -t netra . && docker run -p 7860:7860 netra`.

FROM python:3.12-slim

# Spaces runs the container as uid 1000 and the app writes to data/cases/,
# so the whole app directory has to belong to that user.
RUN useradd -m -u 1000 netra
WORKDIR /app

# Dependencies first, so editing the app does not reinstall them on every build.
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
 && python -m spacy download en_core_web_sm \
 && rm -rf /root/.cache/pip

COPY backend/ ./backend/
COPY frontend/ ./frontend/
COPY data/ ./data/
COPY scripts/ ./scripts/

# Uploads and new investigations are written here at runtime.
RUN mkdir -p data/cases data/processed && chown -R netra:netra /app
USER netra

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    GRAPH_BACKEND=networkx \
    PORT=7860
EXPOSE 7860

# One worker on purpose: the graph and the per-case pipelines are held in
# memory, so a second worker would serve a different copy of the state.
CMD ["sh", "-c", "python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]
