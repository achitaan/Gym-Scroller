# The browser copy of the plate detector: 38 MB made from the published 120 MB model.
FROM python:3.13-slim AS detector
WORKDIR /app
RUN pip install --no-cache-dir numpy onnx onnxruntime
COPY scripts/fetch_models.py scripts/quantise_plate.py scripts/
# WITH_VISION=1 adds the opt-in server tracker (about 250 MB of models plus OpenCV and ONNX Runtime).
ARG WITH_VISION=0
RUN python scripts/fetch_models.py && python scripts/quantise_plate.py \
    && mkdir server && if [ "$WITH_VISION" = 1 ]; then mv models/*.onnx server/; fi

FROM node:22-slim AS web
WORKDIR /app
COPY web/package.json web/package-lock.json web/
RUN cd web && npm ci
COPY scripts scripts
COPY web web
COPY --from=detector /app/web/public/models/plate_576.int8.onnx web/public/models/
ARG VITE_CONTACT_EMAIL=""
ENV VITE_CONTACT_EMAIL=$VITE_CONTACT_EMAIL
RUN node scripts/fetch_web_models.mjs && cd web && npm run build

FROM python:3.13-slim
WORKDIR /app/api
RUN useradd --create-home app
COPY api/ ./
ARG WITH_VISION=0
RUN pip install --no-cache-dir -e "$( [ "$WITH_VISION" = 1 ] && echo '.[vision]' || echo '.' )"
COPY --from=detector /app/server /app/models
COPY --from=web /app/web/dist /app/web/dist
USER app
ENV SA_ENV=production SA_WEB_DIST=/app/web/dist SA_MODEL_DIR=/app/models PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "python -c 'from second_attempt.config import Settings; Settings().check()' && alembic upgrade head && exec uvicorn second_attempt.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'"]
