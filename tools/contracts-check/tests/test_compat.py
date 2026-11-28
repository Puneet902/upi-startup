from typing import Any

import pytest

from contracts_check.compat import breaking_changes, openapi_breaking_changes

BASE: dict[str, Any] = {
    "type": "object",
    "required": ["order_id", "amount_paise"],
    "properties": {
        "order_id": {"type": "string", "pattern": "^ord_"},
        "amount_paise": {"type": "integer", "minimum": 1},
        "status": {"type": "string", "enum": ["paid", "expired"]},
        "items": {
            "type": "array",
            "items": {"type": "object", "properties": {"sku": {"type": "string"}}},
        },
    },
}


def _with(**changes: Any) -> dict[str, Any]:
    import copy

    out = copy.deepcopy(BASE)
    for dotted, value in changes.items():
        node = out
        *parents, last = dotted.split("__")
        for p in parents:
            node = node[p]
        if value is ...:
            del node[last]
        else:
            node[last] = value
    return out


def test_identical_is_fine() -> None:
    assert breaking_changes(BASE, _with()) == []


@pytest.mark.parametrize(
    "new",
    [
        _with(properties__note={"type": "string"}),  # new optional property
        _with(properties__status__enum=["paid", "expired", "cancelled"]),  # new enum value
        _with(properties__order_id__description="docs only"),
        _with(title="Order paid"),
    ],
)
def test_allowed_changes(new: dict[str, Any]) -> None:
    assert breaking_changes(BASE, new) == []


@pytest.mark.parametrize(
    ("new", "fragment"),
    [
        (_with(properties__order_id=...), "$.order_id: property removed"),
        (_with(properties__amount_paise__type="number"), "$.amount_paise: type changed"),
        (_with(properties__amount_paise__minimum=100), "$.amount_paise: minimum changed"),
        (_with(properties__order_id__pattern="^ord_[0-9]"), "$.order_id: pattern changed"),
        (_with(required=["order_id", "amount_paise", "status"]), "now required: status"),
        (_with(required=["order_id"]), "no longer required: amount_paise"),
        (_with(properties__status__enum=["paid"]), "enum value removed: expired"),
        (_with(properties__status__enum=...), "enum removed"),
        (_with(additionalProperties=False), "additionalProperties turned off"),
        (
            _with(properties__items__items__properties__sku__type="integer"),
            "$.items[].sku: type changed",
        ),
        (_with(properties__order_id__const="x"), "$.order_id: const changed"),
    ],
)
def test_breaking_changes(new: dict[str, Any], fragment: str) -> None:
    problems = breaking_changes(BASE, new)
    assert any(fragment in p for p in problems), problems


def test_ref_and_combinators() -> None:
    old = {"oneOf": [{"$ref": "#/a"}, {"type": "null"}]}
    assert breaking_changes(old, {"oneOf": [{"$ref": "#/b"}, {"type": "null"}]})
    assert breaking_changes(old, {"oneOf": [{"$ref": "#/a"}]})
    assert breaking_changes(old, old) == []


def test_defs_compared() -> None:
    old = {"$defs": {"Money": {"type": "integer"}}}
    assert breaking_changes(old, {"$defs": {}}) == ["$.$defs.Money: definition removed"]
    assert breaking_changes(old, {"$defs": {"Money": {"type": "string"}}})


def test_additional_properties_schema_recursed() -> None:
    old = {"type": "object", "additionalProperties": {"type": "string", "maxLength": 500}}
    assert breaking_changes(
        old, {"type": "object", "additionalProperties": {"type": "string", "maxLength": 100}}
    )


def _api(paths: dict[str, Any], schemas: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"openapi": "3.1.0", "paths": paths, "components": {"schemas": schemas or {}}}


GET_ORDER: dict[str, Any] = {
    "get": {
        "parameters": [
            {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}
        ],
        "responses": {
            "200": {
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Order"}}}
            }
        },
    }
}
ORDER = {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}}


class TestOpenApi:
    def test_same_is_fine(self) -> None:
        doc = _api({"/orders/{id}": GET_ORDER}, {"Order": ORDER})
        assert openapi_breaking_changes(doc, doc) == []

    def test_additions_are_fine(self) -> None:
        old = _api({"/orders/{id}": GET_ORDER}, {"Order": ORDER})
        new = _api(
            {"/orders/{id}": GET_ORDER, "/events": {"get": {"responses": {"200": {}}}}},
            {
                "Order": {
                    **ORDER,
                    "properties": {"id": {"type": "string"}, "note": {"type": "string"}},
                },
                "X": {},
            },
        )
        assert openapi_breaking_changes(old, new) == []

    def test_removed_path_and_operation(self) -> None:
        old = _api(
            {"/orders/{id}": {**GET_ORDER, "delete": {"responses": {"200": {}}}}, "/x": GET_ORDER}
        )
        new = _api({"/orders/{id}": GET_ORDER})
        problems = openapi_breaking_changes(old, new)
        assert "path removed: /x" in problems
        assert "operation removed: DELETE /orders/{id}" in problems

    def test_new_required_parameter(self) -> None:
        op = {
            "get": {
                **GET_ORDER["get"],
                "parameters": [
                    *GET_ORDER["get"]["parameters"],
                    {
                        "name": "expand",
                        "in": "query",
                        "required": True,
                        "schema": {"type": "string"},
                    },
                ],
            }
        }
        problems = openapi_breaking_changes(_api({"/o/{id}": GET_ORDER}), _api({"/o/{id}": op}))
        assert any("new required parameter query:expand" in p for p in problems)

    def test_removed_response_and_component_field(self) -> None:
        old = _api({"/o/{id}": GET_ORDER}, {"Order": ORDER})
        no_200 = {"get": {**GET_ORDER["get"], "responses": {"404": {}}}}
        new = _api({"/o/{id}": no_200}, {"Order": {"type": "object", "properties": {}}})
        problems = openapi_breaking_changes(old, new)
        assert any("response removed: 200" in p for p in problems)
        assert any("components.schemas.Order" in p and "property removed" in p for p in problems)

    def test_removed_component(self) -> None:
        assert openapi_breaking_changes(_api({}, {"Order": ORDER}), _api({})) == [
            "components.schemas.Order: schema removed"
        ]

    def test_request_body_becomes_required(self) -> None:
        old = _api({"/o": {"post": {"responses": {"200": {}}}}})
        new = _api({"/o": {"post": {"requestBody": {"required": True}, "responses": {"200": {}}}}})
        assert any("request body now required" in p for p in openapi_breaking_changes(old, new))
