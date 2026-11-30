"""Renders the template into .build/ (same depth as services/, so the py-common path works) and runs
the generated service's own checks: lint, format, types, tests with coverage, bandit, pip-audit.

Integration tests in the generated service use DU_TEST_PG_DSN or Docker, as everywhere else.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from cookiecutter.exceptions import FailedHookException
from cookiecutter.main import cookiecutter

TEMPLATE = Path(__file__).resolve().parents[1]
REPO = TEMPLATE.parents[1]
BUILD = REPO / ".build"
UV = shutil.which("uv")


def _render(name: str, domain: str) -> Path:
    out = cookiecutter(
        str(TEMPLATE),
        no_input=True,
        output_dir=str(BUILD),
        overwrite_if_exists=True,
        extra_context={"service_name": name, "domain": domain},
    )
    return Path(out)


def _run(cwd: Path, *args: str) -> None:
    assert UV is not None, "uv must be on PATH"
    result = subprocess.run(  # noqa: S603  # nosec - fixed argv, no shell
        [UV, *args], cwd=cwd, capture_output=True, text=True, check=False, env=os.environ.copy()
    )
    assert result.returncode == 0, f"uv {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"


def test_renders_without_leftover_placeholders() -> None:
    service = _render("tmpl-check-service", "tmpl_check")
    for path in service.rglob("*"):
        if path.is_file() and path.suffix in {".py", ".toml", ".ini", ".md", ""}:
            text = path.read_text(encoding="utf-8")
            assert "cookiecutter" not in text, path
            assert "{{" not in text, path
    settings = (service / "app" / "settings.py").read_text(encoding="utf-8")
    assert 'SERVICE_NAME = "tmpl-check-service"' in settings
    assert 'DOMAIN = "tmpl_check"' in settings
    for required in (
        "Dockerfile",
        "alembic.ini",
        "migrations/versions/0001_initial.py",
        "README.md",
    ):
        assert (service / required).is_file()
    for layer in ("api", "domain", "repo", "adapters", "events", "workers"):
        assert (service / "app" / layer / "__init__.py").is_file()
    shutil.rmtree(service)


@pytest.mark.parametrize(
    ("name", "domain"),
    [("Bad Name", "ok"), ("ok-service", "Bad-Domain"), ("x", "ok"), ("ok-service", "drop;table")],
)
def test_rejects_unsafe_names(name: str, domain: str) -> None:
    with pytest.raises(FailedHookException):
        _render(name, domain)


@pytest.mark.skipif(UV is None, reason="uv not on PATH")
def test_generated_service_passes_its_checks() -> None:
    service = _render("hello-service", "hello")
    _run(service, "lock")
    _run(service, "sync", "--frozen")
    _run(service, "run", "ruff", "format", "--check", ".")
    _run(service, "run", "ruff", "check", ".")
    _run(service, "run", "mypy")
    _run(service, "run", "pytest", "--cov=app", "--cov-fail-under=80")
    _run(service, "run", "bandit", "-q", "-r", "app")
    _run(service, "run", "pip-audit", "--skip-editable")
