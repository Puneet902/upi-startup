"""N-1 compatibility rules (contracts/events/README.md). Conservative on purpose: anything that
could break a consumer or client on the previous version is reported, and the fix is a new schema
version."""

from typing import Any

Schema = Any
_CONSTRAINTS = (
    "const",
    "format",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "minProperties",
    "maxProperties",
)
_COMBINATORS = ("oneOf", "anyOf", "allOf")
_HTTP_METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")


def _types(schema: dict[str, Any]) -> frozenset[str] | None:
    t = schema.get("type")
    if t is None:
        return None
    return frozenset([t] if isinstance(t, str) else t)


def breaking_changes(old: Schema, new: Schema, path: str = "$") -> list[str]:  # noqa: PLR0912
    if not isinstance(old, dict) or not isinstance(new, dict):
        return [] if old == new else [f"{path}: schema changed"]
    if "$ref" in old or "$ref" in new:
        return [] if old.get("$ref") == new.get("$ref") else [f"{path}: $ref changed"]

    out: list[str] = []
    if _types(old) != _types(new):
        out.append(f"{path}: type changed from {old.get('type')} to {new.get('type')}")
    out.extend(f"{path}: {key} changed" for key in _CONSTRAINTS if old.get(key) != new.get(key))

    if "enum" in old and "enum" not in new:
        out.append(f"{path}: enum removed")
    elif "enum" in new and "enum" not in old:
        out.append(f"{path}: enum added")
    elif "enum" in old:
        out.extend(f"{path}: enum value removed: {v}" for v in old["enum"] if v not in new["enum"])

    old_req, new_req = set(old.get("required", [])), set(new.get("required", []))
    out.extend(f"{path}: now required: {name}" for name in sorted(new_req - old_req))
    out.extend(f"{path}: no longer required: {name}" for name in sorted(old_req - new_req))

    old_ap, new_ap = old.get("additionalProperties", True), new.get("additionalProperties", True)
    if old_ap is not False and new_ap is False:
        out.append(f"{path}: additionalProperties turned off")
    elif isinstance(old_ap, dict) and isinstance(new_ap, dict):
        out.extend(breaking_changes(old_ap, new_ap, f"{path}.additionalProperties"))

    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    for name, sub in old_props.items():
        child = f"{path}.{name}"
        if name not in new_props:
            out.append(f"{child}: property removed")
        else:
            out.extend(breaking_changes(sub, new_props[name], child))

    if "items" in old or "items" in new:
        out.extend(breaking_changes(old.get("items"), new.get("items"), f"{path}[]"))

    for key in _COMBINATORS:
        old_list, new_list = old.get(key), new.get(key)
        if old_list is None and new_list is None:
            continue
        if (
            not isinstance(old_list, list)
            or not isinstance(new_list, list)
            or len(old_list) != len(new_list)
        ):
            out.append(f"{path}: {key} changed")
            continue
        for i, (a, b) in enumerate(zip(old_list, new_list, strict=True)):
            out.extend(breaking_changes(a, b, f"{path}.{key}[{i}]"))

    for defs_key in ("$defs", "definitions"):
        new_defs = new.get(defs_key, {})
        for name, sub in old.get(defs_key, {}).items():
            child = f"{path}.{defs_key}.{name}"
            if name not in new_defs:
                out.append(f"{child}: definition removed")
            else:
                out.extend(breaking_changes(sub, new_defs[name], child))
    return out


def _params(op: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        f"{p.get('in')}:{p.get('name')}": p for p in op.get("parameters", []) if isinstance(p, dict)
    }


def _operation_changes(where: str, old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    out: list[str] = []
    old_params, new_params = _params(old), _params(new)
    for key, param in old_params.items():
        if key not in new_params:
            out.append(f"{where}: parameter removed {key}")
        else:
            out.extend(
                breaking_changes(
                    param.get("schema"), new_params[key].get("schema"), f"{where} {key}"
                )
            )
    out.extend(
        f"{where}: new required parameter {key}"
        for key, param in new_params.items()
        if key not in old_params and param.get("required")
    )

    old_body, new_body = old.get("requestBody") or {}, new.get("requestBody") or {}
    if new_body.get("required") and not old_body.get("required"):
        out.append(f"{where}: request body now required")
    for media, content in (old_body.get("content") or {}).items():
        new_content = (new_body.get("content") or {}).get(media)
        if new_content is None:
            out.append(f"{where}: request content type removed: {media}")
        else:
            out.extend(
                breaking_changes(content.get("schema"), new_content.get("schema"), f"{where} body")
            )

    new_responses = new.get("responses", {})
    for status, response in (old.get("responses") or {}).items():
        if status not in new_responses:
            out.append(f"{where}: response removed: {status}")
            continue
        new_content = new_responses[status].get("content") or {}
        for media, content in (response.get("content") or {}).items():
            if media not in new_content:
                out.append(f"{where} {status}: response content type removed: {media}")
            else:
                out.extend(
                    breaking_changes(
                        content.get("schema"), new_content[media].get("schema"), f"{where} {status}"
                    )
                )
    return out


def openapi_breaking_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    out: list[str] = []
    new_paths = new.get("paths") or {}
    for path, item in (old.get("paths") or {}).items():
        if path not in new_paths:
            out.append(f"path removed: {path}")
            continue
        for method in _HTTP_METHODS:
            if method not in item:
                continue
            where = f"{method.upper()} {path}"
            if method not in new_paths[path]:
                out.append(f"operation removed: {where}")
            else:
                out.extend(_operation_changes(where, item[method], new_paths[path][method]))

    new_schemas = (new.get("components") or {}).get("schemas") or {}
    for name, schema in ((old.get("components") or {}).get("schemas") or {}).items():
        where = f"components.schemas.{name}"
        if name not in new_schemas:
            out.append(f"{where}: schema removed")
        else:
            out.extend(breaking_changes(schema, new_schemas[name], where))
    return out
