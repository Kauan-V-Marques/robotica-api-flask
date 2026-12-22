FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY robotica ./robotica
RUN pip install --no-cache-dir ".[server,export]" \
    && useradd --create-home app

USER app
EXPOSE 8000

# Uses only the standard library: the slim image has no curl. The shell expands ${PORT}.
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT}/health', timeout=4)"

# PORT is 8000 unless the host sets its own (Render does). sh expands it; exec keeps gunicorn
# as PID 1 so it receives the stop signal.
CMD ["sh", "-c", "exec gunicorn --bind \"0.0.0.0:${PORT}\" --workers 2 --access-logfile - \"robotica:create_app()\""]
