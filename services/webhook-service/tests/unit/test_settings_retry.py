import json
import random
from datetime import timedelta

import pytest
from pydantic import SecretStr, ValidationError

from app.domain import retry
from app.domain.rules import valid_event_types
from tests.helpers import JWKS, make_settings


def test_retry_schedule_is_the_spec_schedule() -> None:
    assert (
        timedelta(minutes=1),
        timedelta(minutes=5),
        timedelta(minutes=30),
        timedelta(hours=2),
        timedelta(hours=6),
        timedelta(hours=12),
        timedelta(hours=24),
    ) == retry.RETRY_DELAYS
    assert retry.MAX_ATTEMPTS == 8


@pytest.mark.parametrize("r", [0.0, 0.25, 0.5, 0.999])
def test_jitter_stays_within_ten_percent(r: float) -> None:
    def rng() -> float:
        return r

    for n, base in enumerate(retry.RETRY_DELAYS, start=1):
        d = retry.delay_after(n, rng)
        assert d is not None
        assert base * 0.9 <= d <= base * 1.1


def test_jitter_extremes_and_exhaustion() -> None:
    assert retry.delay_after(1, lambda: 0.0) == timedelta(seconds=54)
    assert retry.delay_after(1, lambda: 0.5) == timedelta(minutes=1)
    assert retry.delay_after(8, random.random) is None
    assert retry.delay_after(0, random.random) is None


def test_private_hosts_only_in_local_and_test() -> None:
    url = "postgresql+asyncpg://x@127.0.0.1/db"
    ok = make_settings(url, environment="local", webhook_allow_private_hosts=["merchant-app"])
    assert ok.webhook_allow_private_hosts == ["merchant-app"]
    for env in ("dev", "staging", "prod"):
        with pytest.raises(ValidationError, match="only allowed in local/test"):
            make_settings(url, environment=env, webhook_allow_private_hosts=["merchant-app"])
    assert make_settings(url, environment="prod").webhook_allow_private_hosts == []


@pytest.mark.parametrize("host", ["Merchant-App", "http://merchant-app", "a b", "x/y", ""])
def test_private_hosts_must_be_plain_hostnames(host: str) -> None:
    with pytest.raises(ValidationError):
        make_settings("postgresql+asyncpg://x@127.0.0.1/db", webhook_allow_private_hosts=[host])


def test_exactly_one_jwks_source() -> None:
    url = "postgresql+asyncpg://x@127.0.0.1/db"
    with pytest.raises(ValidationError, match="exactly one"):
        make_settings(url, internal_jwks=None)
    with pytest.raises(ValidationError, match="exactly one"):
        make_settings(url, internal_jwks_url="http://identity/.well-known/jwks.json")
    s = make_settings(
        url, internal_jwks=None, internal_jwks_url="http://identity/.well-known/jwks.json"
    )
    assert s.internal_jwks is None
    assert json.loads(JWKS)["keys"]
    assert SecretStr("x")


def test_database_url_must_be_asyncpg() -> None:
    with pytest.raises(ValidationError):
        make_settings("postgresql://x@127.0.0.1/db")


@pytest.mark.parametrize(
    ("types", "ok"),
    [
        (["*"], True),
        (["order.paid"], True),
        (["order.paid", "adapter.degraded"], True),
        ([], False),
        (["*", "order.paid"], False),
        (["order.paid", "order.paid"], False),
        (["order.created"], False),
        (["webhook_endpoint.test"], False),
    ],
)
def test_event_type_subscription_rules(types: list[str], ok: bool) -> None:
    assert valid_event_types(types) is ok
