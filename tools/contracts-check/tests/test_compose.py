"""Static checks on docker-compose.yml, so a broken local stack is caught without Docker."""

import re
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[3]
COMPOSE: dict[str, Any] = yaml.safe_load((REPO / "docker-compose.yml").read_text("utf-8"))
SERVICES: dict[str, Any] = COMPOSE["services"]


def test_every_published_port_is_localhost_only() -> None:
    for name, svc in SERVICES.items():
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} publishes {port} beyond localhost"


def test_required_variables_are_documented() -> None:
    text = (REPO / "docker-compose.yml").read_text("utf-8")
    required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", text))
    documented = {
        line.split("=", 1)[0]
        for line in (REPO / ".env.example").read_text("utf-8").splitlines()
        if line and not line.startswith("#")
    }
    assert required, "compose should require its secrets explicitly"
    assert required <= documented, f"missing from .env.example: {sorted(required - documented)}"


def test_no_literal_secrets() -> None:
    for name, svc in SERVICES.items():
        env = svc.get("environment") or {}
        for key, value in env.items():
            if re.search(r"(PASSWORD|SECRET|JWKS|_AUTH)$", key):
                assert "${" in str(value), f"{name}.{key} must come from .env"


def test_app_containers_are_hardened() -> None:
    for name, svc in SERVICES.items():
        if name.startswith("hello-"):
            assert svc.get("read_only") is True, name
            assert svc.get("cap_drop") == ["ALL"], name
            assert "no-new-privileges:true" in svc.get("security_opt", []), name
            assert svc.get("profiles") == ["m0"], name


def test_images_are_pinned() -> None:
    for name, svc in SERVICES.items():
        image = svc.get("image", "")
        if image and not image.endswith(":local"):
            tag = image.rsplit(":", 1)[-1] if ":" in image else ""
            assert tag and tag != "latest", f"{name} image {image!r} must pin a version"
