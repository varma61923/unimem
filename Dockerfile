FROM cgr.dev/chainguard/python:latest-dev@sha256:d810424026be55b9c07a3fa366a0910c3c2d27a90e8c81b4cd1f64c80b8d037d AS builder

USER root

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=30 \
    PIP_RETRIES=3

RUN apk add --no-cache build-base binutils \
    && python -m venv --without-pip /venv

WORKDIR /build
ARG UNIMEM_VENDOR_LICENSE_PUBLIC_KEY=""
ARG UNIMEM_REQUIRE_LICENSE_AUTHORITY=0
ARG UNIMEM_CYTHON_OPT=1
ENV UNIMEM_CYTHON_OPT="${UNIMEM_CYTHON_OPT}"
COPY hub/requirements.txt hub/requirements-lock.txt ./hub/
RUN --mount=type=cache,target=/root/.cache/pip \
    pip --python /venv/bin/python install -r hub/requirements.txt -c hub/requirements-lock.txt \
    && pip --python /venv/bin/python install --target=/compiler-tools "Cython>=3.1,<4.0" "setuptools>=84.2.1" "wheel>=0.46,<1.0"

COPY hub/ /build/app/hub/
COPY protocol/ /build/app/protocol/
COPY unimem/ /build/app/unimem/
COPY scripts/compile_extensions.py /build/compile_extensions.py
COPY scripts/license_admin.py /build/license_admin.py

RUN if [ -n "$UNIMEM_VENDOR_LICENSE_PUBLIC_KEY" ]; then \
        python /build/license_admin.py embed-key --public-key "$UNIMEM_VENDOR_LICENSE_PUBLIC_KEY" --file /build/app/unimem/_vendor_key.py; \
    fi \
    && if [ "$UNIMEM_REQUIRE_LICENSE_AUTHORITY" = "1" ]; then \
        python -c "import re, sys; src=open('/build/app/unimem/_vendor_key.py', encoding='utf-8').read(); sys.exit(0 if re.search(r'^VENDOR_LICENSE_PUBLIC_KEY\s*=\s*\"[0-9a-f]{64}\"$', src, re.M) else 'missing pinned VENDOR_LICENSE_PUBLIC_KEY in release build')"; \
    fi \
    && rm -rf /build/app/hub/tests \
    && PYTHONPATH=/compiler-tools /venv/bin/python /build/compile_extensions.py compile \
        --root /build/app/hub \
        --root /build/app/unimem \
        --package-prefix hub \
        --package-prefix unimem \
        --strip-sources \
        --exclude-dir alembic \
        --keep-shim __init__.py \
        --keep-shim __main__.py \
        --keep-trampoline main.py \
        --keep-trampoline bench_concurrency.py \
        --keep-trampoline bench_retrieval.py \
        --keep-trampoline bench_scaling.py \
        --keep-trampoline manage.py \
        --keep-trampoline migrate.py \
        --keep-trampoline smoke.py \
    && /venv/bin/python /build/compile_extensions.py check-no-source \
        /build/app/hub /build/app/unimem \
        --exclude-dir alembic \
        --allow-shim __init__.py \
        --allow-shim __main__.py \
    && chmod -R u=rwX,go=rX /build/app /venv

FROM cgr.dev/chainguard/python:latest@sha256:e4f5806c31dcca9ad007ed4a938c2631db164e0e8947a20e086607ca772c668f AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PATH="/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/bin:/usr/sbin:/sbin:/bin" \
    HUB_HOST=0.0.0.0 \
    HUB_PORT=8420

COPY --from=builder /venv /venv
WORKDIR /app

COPY --from=builder /build/app/hub/ /app/hub/
COPY --from=builder /build/app/protocol/ /app/protocol/
COPY --from=builder /build/app/unimem/ /app/unimem/

USER nonroot
EXPOSE 8420

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,os,sys; port=os.environ.get('HUB_PORT','8420'); sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+port+'/healthz', timeout=2).status == 200 else 1)"]

ENTRYPOINT []
CMD ["python", "-m", "hub.main"]
