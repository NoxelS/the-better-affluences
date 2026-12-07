# Headless Affluences desk-booking tool service.
# The runtime stage has no package manager: dependencies are installed in the
# builder and copied in as a prefix.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY service-requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r service-requirements.txt

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS runtime
LABEL org.opencontainers.image.source="https://github.com/NoxelS/the-better-affluences" \
    org.opencontainers.image.description="Headless Affluences desk-booking tool service"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    HOST=0.0.0.0 \
    PORT=8080 \
    AFFLUENCES_DATA_DIR=/data
WORKDIR /app
COPY --from=builder /install /usr/local
# The runtime stage runs no package manager, so drop the one the base image
# ships with rather than leaving a way to install more software.
RUN rm -rf /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13 \
    /usr/local/lib/python3.13/ensurepip \
    /usr/local/lib/python3.13/site-packages/pip \
    /usr/local/lib/python3.13/site-packages/pip-*.dist-info \
    /usr/local/lib/python3.13/site-packages/setuptools \
    /usr/local/lib/python3.13/site-packages/setuptools-*.dist-info
COPY the_better_affluences/service ./the_better_affluences/service
COPY the_better_affluences/core ./the_better_affluences/core
COPY the_better_affluences/__init__.py ./the_better_affluences/__init__.py
# The confirmed-plan journal must outlive the process, so /data is a volume.
RUN mkdir -p /data && chown -R 1000:1000 /data /app
USER 1000:1000
EXPOSE 8080
CMD ["python", "-m", "the_better_affluences.service"]