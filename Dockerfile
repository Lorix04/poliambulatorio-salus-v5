FROM python:3.12.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/salus/.venv/bin:$PATH

RUN groupadd --gid 10001 salus \
    && useradd --uid 10001 --gid salus --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin salus \
    && python -m venv /opt/salus/.venv \
    && mkdir -p /var/lib/salus/documents /var/lib/salus/identity-delivery \
    && chown -R 10001:10001 /var/lib/salus \
    && chmod 0700 /var/lib/salus /var/lib/salus/documents /var/lib/salus/identity-delivery

WORKDIR /opt/salus/app
COPY requirements.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY scripts ./scripts
COPY scripts/docker-entrypoint.sh /usr/local/bin/salus-entrypoint
RUN chmod 0555 /usr/local/bin/salus-entrypoint \
    && chown -R root:root /opt/salus \
    && chmod -R a-w /opt/salus

USER 10001:10001
ENTRYPOINT ["salus-entrypoint"]
CMD ["uvicorn", "app.v2.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log"]
