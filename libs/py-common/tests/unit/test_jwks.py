import asyncio
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import Depends

from directupi_common.auth import InternalJwtSigner
from directupi_common.jwks import attach_jwks_refresh, http_fetch, load_keys
from directupi_common.web import create_app, require_scopes

SIGNER = InternalJwtSigner(Ed25519PrivateKey.generate(), kid="k1")
DOC = {"keys": [SIGNER.public_jwk()]}


def _app(fetch: Any) -> Any:
    app = create_app(service_name="svc", verifier=None)

    @app.get("/p", dependencies=[Depends(require_scopes())])
    async def protected() -> dict[str, str]:
        return {"ok": "yes"}

    attach_jwks_refresh(
        app, "http://identity/.well-known/jwks.json", audience="svc", fetch=fetch, retry=0.01
    )
    return app


def _token() -> str:
    return SIGNER.mint(
        sub="key_x",
        merchant_id=None,
        livemode=False,
        actor_type="service",
        scopes=[],
        audience="svc",
    )


async def _call(app: Any, path: str, **kw: Any) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        return await c.get(path, **kw)


async def test_fails_closed_until_keys_load_then_verifies() -> None:
    calls = 0

    def flaky(url: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise OSError("identity not up yet")
        return DOC

    app = _app(flaky)
    assert getattr(app.state, "internal_jwt_verifier", None) is None
    async with app.router.lifespan_context(app):
        for _ in range(200):
            if app.state.internal_jwt_verifier is not None:
                break
            await asyncio.sleep(0.01)
        r = await _call(app, "/p", headers={"authorization": f"Bearer {_token()}"})
        assert r.status_code == 200
        assert (await _call(app, "/readyz")).status_code == 200
    assert calls >= 3


async def test_not_ready_without_keys() -> None:
    def down(url: str) -> dict[str, Any]:
        raise OSError("down")

    app = _app(down)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.05)
        assert (await _call(app, "/readyz")).status_code == 503
        r = await _call(app, "/p", headers={"authorization": f"Bearer {_token()}"})
        assert r.status_code == 500


async def test_empty_jwks_rejected() -> None:
    with pytest.raises(ValueError, match="no usable keys"):
        await load_keys("http://x/j", lambda url: {"keys": []})


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x/j", "http:///nohost"])
def test_only_http_urls(url: str) -> None:
    with pytest.raises(ValueError):
        http_fetch(url)
