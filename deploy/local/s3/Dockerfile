# Local-only S3 stand-in for the ledger's anchor store (docs/02-services/ledger-service.md §4).
# MinIO stopped publishing community images in Oct 2025, so local/e2e runs use moto's S3 server,
# which implements Object Lock (COMPLIANCE retention refuses deletes). State is in memory: anchors
# vanish when this container restarts, which is fine for a dev stack. Never used in staging/prod.
FROM python:3.12.16-slim-bookworm
RUN pip install --no-cache-dir "moto[server]==5.2.6"
USER 10001:10001
EXPOSE 9000
ENTRYPOINT ["moto_server", "-H", "0.0.0.0", "-p", "9000"]
