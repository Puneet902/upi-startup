import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from contracts_check.cli import main
from contracts_check.validate import validate_contracts

REPO = Path(__file__).resolve().parents[3]
ENVELOPE = REPO / "contracts" / "events" / "envelope.json"
OPENAPI = REPO / "contracts" / "openapi" / "public-v1.yaml"

MINIMAL_API = """openapi: 3.1.0
info: {title: t, version: "1"}
paths:
  /orders:
    get:
      responses:
        "200":
          description: ok
          content:
            application/json:
              schema: {$ref: "#/components/schemas/Order"}
components:
  schemas:
    Order:
      type: object
      required: [id]
      properties:
        id: {type: string}
"""


def _payload(event_type: str, version: int, **extra: Any) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"https://contracts.directupi.in/events/{event_type}/v{version}.json",
        "type": "object",
        "required": ["order_id"],
        "properties": {"order_id": {"type": "string"}},
        **extra,
    }


def _contracts(root: Path) -> Path:
    events = root / "contracts" / "events"
    (events / "order.paid").mkdir(parents=True)
    shutil.copy(ENVELOPE, events / "envelope.json")
    (events / "order.paid" / "v1.json").write_text(json.dumps(_payload("order.paid", 1)))
    (root / "contracts" / "openapi").mkdir(parents=True)
    (root / "contracts" / "openapi" / "public-v1.yaml").write_text(MINIMAL_API)
    return root


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)  # noqa: S603, S607


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _contracts(tmp_path)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")
    return tmp_path


class TestValidate:
    def test_real_repo_contracts_are_valid(self) -> None:
        assert validate_contracts(REPO) == []

    def test_minimal_valid(self, tmp_path: Path) -> None:
        assert validate_contracts(_contracts(tmp_path)) == []

    def test_missing_envelope(self, tmp_path: Path) -> None:
        root = _contracts(tmp_path)
        (root / "contracts" / "events" / "envelope.json").unlink()
        assert any("envelope.json" in p for p in validate_contracts(root))

    @pytest.mark.parametrize(
        ("relpath", "content", "fragment"),
        [
            ("OrderPaid/v1.json", _payload("OrderPaid", 1), "event type"),
            ("order.expired/version1.json", _payload("order.expired", 1), "v<N>.json"),
            ("order.expired/v1.json", _payload("order.other", 1), "$id"),
            (
                "order.expired/v1.json",
                {**_payload("order.expired", 1), "type": 5},
                "not a valid JSON Schema",
            ),
            ("order.paid/v3.json", _payload("order.paid", 3), "missing v2"),
            ("order.expired/v1.json", "{not json", "not valid JSON"),
        ],
    )
    def test_bad_event_schemas(
        self, tmp_path: Path, relpath: str, content: Any, fragment: str
    ) -> None:
        root = _contracts(tmp_path)
        path = root / "contracts" / "events" / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        problems = validate_contracts(root)
        assert any(fragment in p for p in problems), problems

    def test_invalid_openapi(self, tmp_path: Path) -> None:
        root = _contracts(tmp_path)
        (root / "contracts" / "openapi" / "public-v1.yaml").write_text("openapi: 3.1.0\npaths: 7\n")
        assert any("public-v1.yaml" in p for p in validate_contracts(root))


class TestCompatAgainstGit:
    def test_unchanged_passes(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["--root", str(repo), "--base", "main"]) == 0
        assert "OK" in capsys.readouterr().out

    def test_additive_change_passes(self, repo: Path) -> None:
        v1 = repo / "contracts" / "events" / "order.paid" / "v1.json"
        data = json.loads(v1.read_text())
        data["properties"]["note"] = {"type": "string"}
        v1.write_text(json.dumps(data))
        assert main(["--root", str(repo), "--base", "main"]) == 0

    def test_breaking_event_change_fails(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        v1 = repo / "contracts" / "events" / "order.paid" / "v1.json"
        data = json.loads(v1.read_text())
        del data["properties"]["order_id"]
        v1.write_text(json.dumps(data))
        assert main(["--root", str(repo), "--base", "main"]) == 1
        out = capsys.readouterr().out
        assert "order.paid/v1.json" in out and "property removed" in out

    def test_new_version_instead_passes(self, repo: Path) -> None:
        v2 = repo / "contracts" / "events" / "order.paid" / "v2.json"
        v2.write_text(json.dumps({**_payload("order.paid", 2), "required": [], "properties": {}}))
        assert main(["--root", str(repo), "--base", "main"]) == 0

    def test_deleted_version_fails(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        (repo / "contracts" / "events" / "order.paid" / "v1.json").unlink()
        (repo / "contracts" / "events" / "order.paid").rmdir()
        assert main(["--root", str(repo), "--base", "main"]) == 1
        assert "deleted" in capsys.readouterr().out

    def test_breaking_openapi_change_fails(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        api = repo / "contracts" / "openapi" / "public-v1.yaml"
        api.write_text(MINIMAL_API.replace("required: [id]", "required: [id, name]"))
        assert main(["--root", str(repo), "--base", "main"]) == 1
        assert "public-v1.yaml" in capsys.readouterr().out

    def test_unknown_base_skips_compat(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["--root", str(repo), "--base", "no-such-ref"]) == 0
        assert "skipped" in capsys.readouterr().out

    def test_validation_problems_fail(self, repo: Path) -> None:
        (repo / "contracts" / "events" / "envelope.json").unlink()
        assert main(["--root", str(repo), "--base", "main"]) == 1
