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
COPY THIRD_PARTY.md ./
COPY docs/licences docs/licences
COPY web web
COPY --from=detector /app/web/public/models/plate_576.int8.onnx web/public/models/
ARG VITE_CONTACT_EMAIL=""
ENV VITE_CONTACT_EMAIL=$VITE_CONTACT_EMAIL
RUN node scripts/fetch_web_models.mjs && cd web && npm run build

FROM python:3.13-slim
WORKDIR /app/api
RUN useradd --create-home app
# The libraries are installed from the manifest alone, so a code change neither rebuilds nor redownloads them.
COPY api/pyproject.toml ./
ARG WITH_VISION=0
RUN mkdir second_attempt && touch second_attempt/__init__.py \
    && pip install --no-cache-dir -e "$( [ "$WITH_VISION" = 1 ] && echo '.[vision]' || echo '.' )" \
    && find /usr/local/lib/python3.13/site-packages/numpy /usr/local/lib/python3.13/site-packages/scipy -type d -name tests -prune -exec rm -rf {} +
COPY api/ ./
# The app user cannot write here, so without this every start compiles the source again.
RUN python -m compileall -q second_attempt alembic
COPY --from=detector /app/server /app/models
COPY --from=web /app/web/dist /app/web/dist
USER app
ENV SA_ENV=production SA_WEB_DIST=/app/web/dist SA_MODEL_DIR=/app/models PORT=8000
EXPOSE 8000
# Connections are kept longer than any usual proxy keeps them, or the proxy now and then reuses one that has just been closed.
# Without a proxy in front, X-Forwarded-For is whatever the client wrote, so uvicorn must not take the address from it.
CMD ["sh", "-c", "python -c 'from second_attempt.config import Settings; Settings().check()' && alembic upgrade head && if [ \"${SA_TRUSTED_PROXIES:-1}\" -gt 0 ]; then proxy='--proxy-headers --forwarded-allow-ips=*'; else proxy=--no-proxy-headers; fi && exec uvicorn second_attempt.main:app --host 0.0.0.0 --port $PORT --timeout-keep-alive 75 $proxy"]
