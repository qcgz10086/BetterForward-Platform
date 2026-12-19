# Build the responsive Web and Telegram Mini App console first.
FROM --platform=$BUILDPLATFORM node:22-alpine AS web-build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

# Run the API, hosted Telegram engines, and built SPA in one container.
FROM python:3.13-alpine
WORKDIR /app
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt
COPY main.py /app/main.py
COPY src /app/src
COPY db_migrate /app/db_migrate
COPY locale /app/locale
COPY platform_app /app/platform_app
COPY --from=web-build /web/dist /app/web/dist
ARG VERSION=dev
ENV PYTHONUNBUFFERED=1 \
    BETTERFORWARD_VERSION=${VERSION} \
    HOST=0.0.0.0 \
    PORT=8080 \
    DATA_DIR=/app/data
VOLUME ["/app/data"]
EXPOSE 8080
CMD ["uvicorn", "platform_app.main:app", "--host", "0.0.0.0", "--port", "8080"]
