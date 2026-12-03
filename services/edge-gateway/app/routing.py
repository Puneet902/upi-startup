"""Loads and matches the reviewed routing table (routes.yaml)."""

import re
from dataclasses import dataclass
from importlib import resources
from typing import Any, Literal

import yaml

_SEGMENT = "[A-Za-z0-9_-]{1,64}"
_PARAM = re.compile(r"\{([a-z_]+)\}")
Auth = Literal["secret", "secret_or_publishable", "public"]
PUBLIC_DEFAULT_PER_MINUTE = 30


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    upstream: str
    upstream_path: str
    auth: Auth
    scopes: tuple[str, ...]
    fields: frozenset[str] | None
    rate_limit: int | None
    timeout: float
    pattern: re.Pattern[str]

    def upstream_url_path(self, params: dict[str, str]) -> str:
        return _PARAM.sub(lambda m: params[m.group(1)], self.upstream_path)


def _compile(path: str) -> re.Pattern[str]:
    if not path.startswith("/v1/"):
        raise ValueError(f"public routes live under /v1: {path}")
    regex = _PARAM.sub(
        lambda m: f"(?P<{m.group(1)}>{_SEGMENT})",
        re.escape(path).replace(r"\{", "{").replace(r"\}", "}"),
    )
    return re.compile(f"^{regex}$")


def parse(doc: dict[str, Any], upstreams: set[str]) -> list[Route]:
    routes = []
    seen: set[tuple[str, str]] = set()
    for raw in doc.get("routes", []):
        method = str(raw["method"]).upper()
        if method not in {"GET", "POST", "PATCH", "DELETE"}:
            raise ValueError(f"unsupported method {method}")
        if raw["auth"] not in ("secret", "secret_or_publishable", "public"):
            raise ValueError("auth must be secret, secret_or_publishable or public")
        if raw["auth"] == "public":
            # Public routes exist only for token-addressed resources and carry no credentials.
            if raw.get("scopes"):
                raise ValueError(f"public route {raw['path']} must not declare scopes")
            if "{token}" not in raw["path"]:
                raise ValueError(f"public route {raw['path']} must contain a {{token}} parameter")
        if raw["upstream"] not in upstreams:
            raise ValueError(f"route {raw['path']} points at unknown upstream {raw['upstream']}")
        key = (method, raw["path"])
        if key in seen:
            raise ValueError(f"duplicate route {key}")
        seen.add(key)
        fields = raw.get("fields")
        routes.append(
            Route(
                method=method,
                path=raw["path"],
                upstream=raw["upstream"],
                upstream_path=raw["upstream_path"],
                auth=raw["auth"],
                scopes=tuple(raw.get("scopes", [])),
                fields=frozenset(fields) if fields is not None else None,
                rate_limit=raw.get("rate_limit"),
                timeout=float(raw.get("timeout", 2.0)),
                pattern=_compile(raw["path"]),
            )
        )
    return routes


def load(upstreams: set[str]) -> list[Route]:
    text = resources.files("app").joinpath("routes.yaml").read_text("utf-8")
    return parse(yaml.safe_load(text), upstreams)


def public_methods(routes: list[Route], path: str) -> list[str]:
    """Methods of the public routes whose path matches (for CORS preflight)."""
    return sorted({r.method for r in routes if r.auth == "public" and r.pattern.match(path)})


def match(routes: list[Route], method: str, path: str) -> tuple[Route, dict[str, str]] | None:
    for route in routes:
        if route.method == method:
            m = route.pattern.match(path)
            if m:
                return route, m.groupdict()
    return None
