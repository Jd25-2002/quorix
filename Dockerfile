FROM dart:stable AS build_env
ENV FLUTTER_ROOT=/opt/flutter
ENV PATH="${FLUTTER_ROOT}/bin:${PATH}"
RUN git clone https://github.com/flutter/flutter.git --depth 1 -b stable ${FLUTTER_ROOT}
RUN flutter precache --web

WORKDIR /src/frontend
COPY frontend/pubspec.* ./
RUN flutter pub get
COPY frontend/ .
RUN flutter build web --no-wasm-dry-run

FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PORT=8000

WORKDIR /app_root

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt

COPY backend/ ./backend/
COPY portal/ ./portal/
COPY --from=build_env /src/frontend/build/web ./frontend/build/web

WORKDIR /app_root/backend
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
