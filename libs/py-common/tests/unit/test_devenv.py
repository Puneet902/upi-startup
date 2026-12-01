import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from directupi_common.auth import keys_from_jwks
from directupi_common.devenv import PASSWORDS, main
from directupi_common.settings import check_secret_strength


def _env(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (root / ".env").read_text("utf-8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            out[key] = value
    return out


def test_creates_strong_random_secrets(tmp_path: Path) -> None:
    assert main(["--root", str(tmp_path)]) == 0
    env = _env(tmp_path)
    from pydantic import SecretStr

    for name in PASSWORDS:
        check_secret_strength(SecretStr(env[name]))  # would raise if weak
    jwks = json.loads(env["DU_INTERNAL_JWKS"].strip("'"))
    kid = (tmp_path / ".dev" / "internal-jwt.kid").read_text("utf-8")
    key = serialization.load_pem_private_key(
        (tmp_path / ".dev" / "internal-jwt.pem").read_bytes(), password=None
    )
    assert isinstance(key, Ed25519PrivateKey)
    assert set(keys_from_jwks(jwks)) == {kid}
    assert "d" not in jwks["keys"][0]  # public key only in .env


def test_keeps_existing_env_unless_forced(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["--root", str(tmp_path)])
    first = (tmp_path / ".env").read_text("utf-8")
    main(["--root", str(tmp_path)])
    assert (tmp_path / ".env").read_text("utf-8") == first
    assert "keeping it" in capsys.readouterr().out
    main(["--root", str(tmp_path), "--force"])
    assert (tmp_path / ".env").read_text("utf-8") != first


def test_two_runs_differ(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    main(["--root", str(a)])
    main(["--root", str(b)])
    assert _env(a)["POSTGRES_PASSWORD"] != _env(b)["POSTGRES_PASSWORD"]


def test_ddl_rejects_unsafe_values() -> None:
    from directupi_common.testing import _ddl

    assert "du_x" in str(_ddl('DROP ROLE "{r}"', r="du_x"))
    with pytest.raises(ValueError, match="unsafe"):
        _ddl('DROP ROLE "{r}"', r='x"; DROP TABLE t; --')


def test_existing_env_gets_new_variables_appended(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("POSTGRES_PASSWORD=keep-me\n", "utf-8")
    assert main(["--root", str(tmp_path)]) == 0
    env = _env(tmp_path)
    assert env["POSTGRES_PASSWORD"] == "keep-me"
    assert set(PASSWORDS) <= set(env)
