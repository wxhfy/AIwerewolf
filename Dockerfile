FROM python:3.12-slim AS build
WORKDIR /build
COPY requirements-runtime.txt .
ARG PIP_INDEX_URL
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements-runtime.txt

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
RUN useradd --create-home --uid 10001 werewolf && mkdir -p /app/data /app/outputs /events && chown werewolf:werewolf /app/data /app/outputs /events
COPY --from=build /wheels /wheels
COPY requirements-runtime.txt .
RUN pip install --no-index --find-links=/wheels --no-cache-dir -r requirements-runtime.txt && rm -rf /wheels
COPY backend/ ./backend/
COPY configs/ ./configs/
COPY scripts/docker-entrypoint.sh /usr/local/bin/entrypoint
RUN chmod +x /usr/local/bin/entrypoint
USER werewolf
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=5 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready', timeout=4)"
ENTRYPOINT ["entrypoint"]
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
