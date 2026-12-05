"""S3 Object Lock anchor store against botocore's Stubber: no network."""

from datetime import UTC, datetime

import boto3
import pytest
from botocore.client import Config
from botocore.stub import Stubber
from pydantic import SecretStr

from app.adapters.anchors import AnchorStoreError, InMemoryAnchorStore, S3AnchorStore
from tests.helpers import make_settings

RETAIN = datetime(2033, 12, 3, 10, 0, tzinfo=UTC)
BODY = b'[{"chain":"audit"}]'
KEY = "anchors/test/2026/12/03/10-anr_x.json"


def _client() -> object:
    return boto3.client(
        "s3",
        region_name="ap-south-1",
        aws_access_key_id="AKIDEXAMPLE",
        aws_secret_access_key="notasecret",
        config=Config(retries={"max_attempts": 1}),
    )


async def test_put_uses_compliance_object_lock_and_sha256_checksum() -> None:
    client = _client()
    store = S3AnchorStore(client, "anchors-bucket")
    with Stubber(client) as stub:
        stub.add_response(
            "put_object",
            {},
            expected_params={
                "Bucket": "anchors-bucket",
                "Key": KEY,
                "Body": BODY,
                "ContentType": "application/json",
                "ChecksumAlgorithm": "SHA256",
                "ObjectLockMode": "COMPLIANCE",
                "ObjectLockRetainUntilDate": RETAIN,
            },
        )
        await store.put(KEY, BODY, RETAIN)
        stub.assert_no_pending_responses()


async def test_s3_errors_become_anchor_store_error_without_details() -> None:
    client = _client()
    store = S3AnchorStore(client, "anchors-bucket")
    with Stubber(client) as stub:
        stub.add_client_error("put_object", service_error_code="AccessDenied", http_status_code=403)
        with pytest.raises(AnchorStoreError) as err:
            await store.put(KEY, BODY, RETAIN)
    assert str(err.value) == "AccessDenied"


def test_store_is_built_from_settings_with_and_without_keys() -> None:
    dsn = "postgresql+asyncpg://u@h/d"
    assert isinstance(S3AnchorStore.from_settings(make_settings(dsn)), S3AnchorStore)
    minio = make_settings(
        dsn,
        s3_endpoint_url="http://127.0.0.1:9000",
        s3_access_key_id=SecretStr("q7Vn3xT9pLz2mR8wKd5YbH1cF6sJ0aGe"),
        s3_secret_access_key=SecretStr("Zt4Ug8Nw2Xe7Ba1Pk9Mv3Lc5Rh6Dy0Qs"),
    )
    assert isinstance(S3AnchorStore.from_settings(minio), S3AnchorStore)


async def test_in_memory_store_is_write_once_and_can_fail() -> None:
    store = InMemoryAnchorStore()
    await store.put(KEY, BODY, RETAIN)
    assert store.objects[KEY] == (BODY, RETAIN)
    with pytest.raises(AnchorStoreError, match="locked"):
        await store.put(KEY, b"other", RETAIN)
    store.fail = True
    with pytest.raises(AnchorStoreError, match="unavailable"):
        await store.put("k2", BODY, RETAIN)
