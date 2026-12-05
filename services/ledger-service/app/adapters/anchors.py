"""Where chain heads are anchored (ledger spec §2): an S3 bucket with Object Lock in COMPLIANCE
mode. Nobody, including us, can shorten the retention or delete an anchor before it expires."""

import asyncio
import logging
from datetime import datetime
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.settings import Settings

log = logging.getLogger(__name__)


class AnchorStoreError(Exception):
    """The anchor was not stored. Carries no response bodies or credentials."""


class AnchorStore(Protocol):
    async def put(self, key: str, body: bytes, retain_until: datetime) -> None:
        """Store `body` immutably until `retain_until`; raise AnchorStoreError on any failure."""
        ...


class S3AnchorStore:
    def __init__(self, client: Any, bucket: str) -> None:  # noqa: ANN401 - boto3 client is untyped
        self._client = client
        self._bucket = bucket

    @classmethod
    def from_settings(cls, cfg: Settings) -> "S3AnchorStore":
        client = boto3.client(
            "s3",
            region_name=cfg.s3_region,
            endpoint_url=cfg.s3_endpoint_url,
            aws_access_key_id=(
                cfg.s3_access_key_id.get_secret_value() if cfg.s3_access_key_id else None
            ),
            aws_secret_access_key=(
                cfg.s3_secret_access_key.get_secret_value() if cfg.s3_secret_access_key else None
            ),
            config=Config(
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=20,
                s3={"addressing_style": "path" if cfg.s3_endpoint_url else "auto"},
            ),
        )
        return cls(client, cfg.s3_bucket)

    def _put(self, key: str, body: bytes, retain_until: datetime) -> None:
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=body,
                ContentType="application/json",
                ChecksumAlgorithm="SHA256",
                ObjectLockMode="COMPLIANCE",
                ObjectLockRetainUntilDate=retain_until,
            )
        except (BotoCoreError, ClientError) as exc:
            raise AnchorStoreError(type(exc).__name__) from None

    async def put(self, key: str, body: bytes, retain_until: datetime) -> None:
        await asyncio.to_thread(self._put, key, body, retain_until)


class InMemoryAnchorStore:
    """Test double. `fail` makes every put raise, like an unreachable bucket."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, datetime]] = {}
        self.fail = False

    async def put(self, key: str, body: bytes, retain_until: datetime) -> None:
        if self.fail:
            raise AnchorStoreError("unavailable")
        if key in self.objects:
            raise AnchorStoreError("object is locked")
        self.objects[key] = (body, retain_until)
