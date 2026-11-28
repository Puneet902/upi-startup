"""Structural validation of contracts/: layout, JSON Schema meta-schema, `$id`s, version gaps,
OpenAPI 3.1."""

import json
import re
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from openapi_spec_validator import validate as validate_openapi

EVENTS_DIR = Path("contracts/events")
OPENAPI_FILES = (Path("contracts/openapi/public-v1.yaml"),)
ID_BASE = "https://contracts.directupi.in/events/"
_EVENT_TYPE = re.compile(r"^[a-z][a-z_]*(\.[a-z][a-z_]*)+$")
_VERSION_FILE = re.compile(r"^v([1-9][0-9]*)\.json$")


def load_json(path: Path) -> Any:  # noqa: ANN401 - JSON
    return json.loads(path.read_text(encoding="utf-8"))


def load_yaml(text: str) -> Any:  # noqa: ANN401 - YAML
    return yaml.safe_load(text)


def _check_schema(rel: str, schema: Any) -> list[str]:  # noqa: ANN401
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        return [f"{rel}: not a valid JSON Schema ({exc.message})"]
    return []


def event_schema_files(root: Path) -> list[Path]:
    """Payload schema files, relative to `root`."""
    base = root / EVENTS_DIR
    if not base.is_dir():
        return []
    return sorted(p.relative_to(root) for p in base.glob("*/*") if p.is_file())


def validate_contracts(root: Path) -> list[str]:
    problems: list[str] = []
    envelope = root / EVENTS_DIR / "envelope.json"
    if not envelope.is_file():
        problems.append(f"{EVENTS_DIR / 'envelope.json'}: missing")
    else:
        try:
            problems += _check_schema(str(EVENTS_DIR / "envelope.json"), load_json(envelope))
        except json.JSONDecodeError:
            problems.append(f"{EVENTS_DIR / 'envelope.json'}: not valid JSON")

    versions: dict[str, set[int]] = {}
    for rel in event_schema_files(root):
        event_type, filename = rel.parent.name, rel.name
        if not _EVENT_TYPE.match(event_type):
            problems.append(f"{rel}: directory is not a valid event type (domain.verb_past)")
            continue
        match = _VERSION_FILE.match(filename)
        if match is None:
            problems.append(f"{rel}: file must be named v<N>.json")
            continue
        version = int(match.group(1))
        versions.setdefault(event_type, set()).add(version)
        try:
            schema = load_json(root / rel)
        except json.JSONDecodeError:
            problems.append(f"{rel}: not valid JSON")
            continue
        problems += _check_schema(str(rel), schema)
        expected_id = f"{ID_BASE}{event_type}/v{version}.json"
        if not isinstance(schema, dict) or schema.get("$id") != expected_id:
            problems.append(f"{rel}: $id must be {expected_id}")

    for event_type, present in sorted(versions.items()):
        problems.extend(
            f"{EVENTS_DIR / event_type}: missing v{n}.json (versions must be contiguous)"
            for n in range(1, max(present) + 1)
            if n not in present
        )

    for rel in OPENAPI_FILES:
        path = root / rel
        if not path.is_file():
            problems.append(f"{rel}: missing")
            continue
        try:
            validate_openapi(load_yaml(path.read_text(encoding="utf-8")))
        except Exception as exc:  # the validator raises several unrelated exception types
            problems.append(f"{rel}: invalid OpenAPI ({type(exc).__name__}: {str(exc)[:200]})")
    return problems
