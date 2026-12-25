FROM python:3.14.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
# The service never installs anything, so pip and the packages bundled inside it do not ship.
RUN pip install --no-cache-dir -r requirements.txt && pip uninstall -y pip
COPY runtimelens runtimelens
COPY control_plane control_plane
COPY demo demo
USER 10001:10001
CMD ["uvicorn", "control_plane.app:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
