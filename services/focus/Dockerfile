# Build from the repo root so shared/ is inside the build context:
#   docker build -f services/focus/Dockerfile -t studyhall-focus .
FROM python:3.12-slim

# No .pyc files in the image; logs reach `docker logs` and `kubectl logs` immediately.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first: this layer is cached until a requirements file changes,
# so editing Python code doesn't trigger a full reinstall.
COPY shared/requirements.txt shared-requirements.txt
COPY services/focus/requirements.txt service-requirements.txt
RUN pip install --no-cache-dir -r shared-requirements.txt -r service-requirements.txt

COPY shared/studyhall_common ./studyhall_common
COPY services/focus/app ./app

# Run as an unprivileged user rather than root.
RUN useradd --uid 10001 --no-create-home appuser
USER appuser

EXPOSE 8000
# Exec form: uvicorn is PID 1 and receives Kubernetes' stop signal directly.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
