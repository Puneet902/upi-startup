"""Email rendering. Templates live in `app/templates/<name>.txt` and `.html` (versioned with the
code). Jinja2 with `StrictUndefined` (a missing variable is an error, never a blank), HTML is
autoescaped, and every variable is cleaned first: control characters stripped and length capped, so
a hostile payee name can neither break a header nor smuggle markup. Values are inserted, never
re-evaluated as templates."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"
IST = timezone(timedelta(hours=5, minutes=30))
MAX_VALUE_LEN = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+|[" + chr(0x2028) + chr(0x2029) + "]+")
_SUBJECT_PREFIX = "Subject:"
SECURITY = "security"
SWITCHABLE = ("attention", "adapter", "webhooks")  # security cannot be switched off
CATEGORIES = (SECURITY, *SWITCHABLE)
ROLES_ALL = ("owner", "admin", "developer", "finance", "viewer")

# template name -> category. A template of another category is a programming error.
TEMPLATE_CATEGORIES: dict[str, str] = {
    "security_payee_added": SECURITY,
    "security_payee_activated": SECURITY,
    "security_payee_removed": SECURITY,
    "security_apikey_created": SECURITY,
    "security_apikey_rolled": SECURITY,
    "security_apikey_revoked": SECURITY,
    "security_two_factor_changed": SECURITY,
    "attention_digest": "attention",
    "adapter_degraded": "adapter",
    "webhook_endpoint_disabled": "webhooks",
    "webhook_delivery_failed": "webhooks",
}


class RenderError(ValueError):
    """The template is unknown or a variable is missing."""


@dataclass(frozen=True)
class Rendered:
    subject: str
    text: str
    html: str


def _env(autoescape: bool) -> Environment:
    # The HTML environment below autoescapes; the text one renders plain-text mail.
    return Environment(  # nosec B701
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=autoescape,  # noqa: S701
        undefined=StrictUndefined,
        keep_trailing_newline=False,
    )


_TEXT_ENV = _env(False)
_HTML_ENV = _env(True)


def clean(value: Any) -> Any:  # noqa: ANN401 - arbitrary JSON-like values
    """Make a variable safe to show: strings lose control characters and are capped; containers are
    cleaned recursively; numbers and bools pass through."""
    if isinstance(value, str):
        return _CONTROL.sub(" ", value).strip()[:MAX_VALUE_LEN]
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [clean(v) for v in value]
    return value


def ist_display(when: datetime) -> str:
    return when.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def render(name: str, variables: dict[str, Any]) -> Rendered:
    if name not in TEMPLATE_CATEGORIES:
        raise RenderError("unknown template")
    safe = clean(variables)
    try:
        text = _TEXT_ENV.get_template(f"{name}.txt").render(**safe)
        html = _HTML_ENV.get_template(f"{name}.html").render(**safe)
    except Exception as exc:  # undefined variable, bad template: never send a half-filled email
        raise RenderError(f"cannot render {name}: {type(exc).__name__}") from None
    head, _, body = text.partition("\n")
    if not head.startswith(_SUBJECT_PREFIX):
        raise RenderError("template has no subject line")
    subject = _CONTROL.sub(" ", head[len(_SUBJECT_PREFIX) :]).strip()
    return Rendered(subject=subject, text=body.lstrip("\n"), html=html)
