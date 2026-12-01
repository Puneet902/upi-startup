import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.domain import apikeys, totp
from app.domain.passwords import (
    PROD_MEMORY_KIB,
    PROD_PARALLELISM,
    PROD_TIME_COST,
    BundledBreachList,
    HibpRangeDirectory,
    PasswordHasher,
    PasswordRejected,
    check_policy,
)
from app.domain.roles import PERMISSIONS, ROLES, STEP_UP_ACTIONS, Action, can, can_assign
from app.domain.security import (
    LOCK_AFTER_FAILURES,
    check_login_allowed,
    csrf_token,
    has_recent_2fa,
    session_valid,
    should_lock,
    token_hash,
    ua_family,
)
from directupi_common.ids import RandomIdGenerator

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
FAST = PasswordHasher(memory_kib=1024, time_cost=1)


class TestRoles:
    @pytest.mark.parametrize(
        ("action", "allowed"),
        [
            (Action.MANAGE_TEAM, {"owner", "admin"}),
            (Action.TRANSFER_OWNERSHIP, {"owner"}),
            (Action.MANAGE_API_KEYS, {"owner", "admin", "developer"}),
            (Action.MANAGE_WEBHOOKS, {"owner", "admin", "developer"}),
            (Action.MANAGE_PAYEES_ADAPTERS, {"owner", "admin"}),
            (Action.RESOLVE_ATTENTION, {"owner", "admin", "finance"}),
            (Action.READ_PAYMENTS, set(ROLES)),
            (Action.EXPORTS_INVOICES, {"owner", "admin", "finance"}),
            (Action.MANAGE_SETTINGS, {"owner", "admin"}),
        ],
    )
    def test_approved_matrix(self, action: Action, allowed: set[str]) -> None:
        for role in ROLES:
            assert can(role, action) is (role in allowed), (role, action)

    def test_every_action_has_a_rule(self) -> None:
        assert set(PERMISSIONS) == set(Action)

    def test_step_up_actions_follow_spec(self) -> None:
        assert Action.MANAGE_API_KEYS in STEP_UP_ACTIONS
        assert Action.MANAGE_TEAM in STEP_UP_ACTIONS
        assert Action.READ_PAYMENTS not in STEP_UP_ACTIONS

    @pytest.mark.parametrize(
        ("actor", "target", "current", "ok"),
        [
            ("owner", "owner", None, True),
            ("owner", "admin", "owner", True),
            ("admin", "owner", None, False),
            ("admin", "developer", "owner", False),
            ("admin", "developer", "viewer", True),
            ("admin", "admin", None, True),
            ("developer", "viewer", None, False),
            ("owner", "superuser", None, False),
        ],
    )
    def test_can_assign(self, actor: str, target: str, current: str | None, ok: bool) -> None:
        assert can_assign(actor, target, current) is ok


class TestPasswords:
    def test_production_parameters(self) -> None:
        assert (PROD_MEMORY_KIB, PROD_TIME_COST, PROD_PARALLELISM) == (65536, 3, 1)
        encoded = PasswordHasher().hash("a perfectly fine passphrase")
        assert encoded.startswith("$argon2id$v=19$m=65536,t=3,p=1$")

    def test_hash_and_verify(self) -> None:
        h = FAST.hash("correct horse battery staple")
        assert FAST.verify(h, "correct horse battery staple")
        assert not FAST.verify(h, "correct horse battery stapl")
        assert not FAST.verify(None, "anything at all here")
        assert not FAST.verify("not-a-hash", "anything at all here")

    def test_unicode_normalised(self) -> None:
        h = FAST.hash("ｆｕｌｌｗｉｄｔｈ ｐａｓｓ")  # noqa: RUF001
        assert FAST.verify(h, "fullwidth pass")

    def test_rehash_when_parameters_change(self) -> None:
        assert PasswordHasher().needs_rehash(FAST.hash("long enough password"))

    @pytest.mark.parametrize(
        ("pw", "fragment"),
        [
            ("short", "at least 12"),
            ("x" * 129, "at most 128"),
            ("password1234", "breaches"),
            ("Welcome@1234", "breaches"),
            ("ravi@example.com", "email"),
        ],
    )
    def test_policy_rejects(self, pw: str, fragment: str) -> None:
        with pytest.raises(PasswordRejected, match=fragment):
            check_policy(pw, BundledBreachList(), email="Ravi@Example.com")

    def test_policy_accepts_passphrase_without_composition_rules(self) -> None:
        check_policy("all lowercase words are fine here", BundledBreachList())

    def test_hibp_directory(self, tmp_path: Path) -> None:
        import hashlib

        digest = hashlib.sha1(b"hunter2hunter2", usedforsecurity=False).hexdigest().upper()
        (tmp_path / f"{digest[:5]}.txt").write_text(f"{digest[5:]}:42\r\nAAAA:1\r\n", "ascii")
        checker = HibpRangeDirectory(tmp_path)
        assert checker.is_breached("hunter2hunter2")
        other = hashlib.sha1(b"x", usedforsecurity=False).hexdigest().upper()
        (tmp_path / f"{other[:5]}.txt").write_text("BBBB:3\n", "ascii")
        assert not checker.is_breached("x")

    def test_hibp_fails_closed(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError, match="missing"):
            HibpRangeDirectory(tmp_path / "nope")
        (tmp_path / "00000.txt").write_text("", "ascii")
        with pytest.raises(RuntimeError, match="incomplete"):
            HibpRangeDirectory(tmp_path).is_breached("anything at all")


class TestTotp:
    # RFC 6238 Appendix B (SHA-1, 6 digits). The RFC's seed is ASCII "1234567890" twice.
    RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()

    @pytest.mark.parametrize(
        ("ts", "code"),
        [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")],
    )
    def test_rfc_vectors(self, ts: int, code: str) -> None:
        assert totp.code_at(self.RFC_SECRET, ts // 30) == code

    def test_window_and_replay(self) -> None:
        secret = totp.new_secret()
        step = totp.step_of(NOW)
        assert totp.verify(secret, totp.code_at(secret, step), NOW, last_used_step=None) == step
        assert (
            totp.verify(secret, totp.code_at(secret, step - 1), NOW, last_used_step=None)
            == step - 1
        )
        assert totp.verify(secret, totp.code_at(secret, step - 2), NOW, last_used_step=None) is None
        assert totp.verify(secret, totp.code_at(secret, step), NOW, last_used_step=step) is None
        assert totp.verify(secret, totp.code_at(secret, step - 1), NOW, last_used_step=step) is None

    @pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 456"])
    def test_malformed(self, code: str) -> None:
        assert totp.verify(totp.new_secret(), code, NOW, last_used_step=None) is None

    def test_uri(self) -> None:
        uri = totp.provisioning_uri("JBSWY3DPEHPK3PXP", "ravi@example.com")
        assert uri.startswith("otpauth://totp/DirectUPI:ravi%40example.com?")
        assert "issuer=DirectUPI" in uri


class TestApiKeys:
    def test_round_trip(self) -> None:
        key_id = RandomIdGenerator().new("key")
        secret = apikeys.new_secret()
        assert len(secret) == apikeys.SECRET_LEN
        raw = apikeys.format_key(False, "sk", key_id, secret)
        assert raw.startswith(f"du_test_sk_{key_id}_")
        parsed = apikeys.parse_key(raw)
        assert parsed == apikeys.ParsedKey(False, "sk", key_id, secret)
        assert apikeys.parse_key(
            apikeys.format_key(True, "pk", key_id, secret)
        ) == apikeys.ParsedKey(True, "pk", key_id, secret)

    def test_secrets_are_random(self) -> None:
        assert len({apikeys.new_secret() for _ in range(200)}) == 200

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "du_test_sk_",
            "du_prod_sk_key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 43,
            "du_test_xx_key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 43,
            "du_test_sk_ord_01JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 43,
            "du_test_sk_key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 42,
            "du_test_sk_key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 42 + "!",
            "du_test_sk_key_81JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 43,
            " du_test_sk_key_01JDQ8Z3V2X4M5N6P7Q8R9S0T1_" + "a" * 43,
            "x" * 500,
        ],
    )
    def test_parse_rejects(self, raw: str) -> None:
        assert apikeys.parse_key(raw) is None

    @given(st.text(max_size=200))
    def test_parse_never_raises(self, raw: str) -> None:
        apikeys.parse_key(raw)

    def test_hmac(self) -> None:
        pepper = b"p" * 32
        stored = apikeys.secret_hmac(pepper, "abc")
        assert apikeys.secret_matches(pepper, "abc", stored)
        assert not apikeys.secret_matches(pepper, "abd", stored)
        assert not apikeys.secret_matches(b"q" * 32, "abc", stored)

    def test_scopes(self) -> None:
        assert "orders:write" in apikeys.default_scopes("sk")
        assert apikeys.default_scopes("pk") == ["orders:status", "checkout:read"]
        assert apikeys.validate_scopes("sk", ["orders:read"]) == ["orders:read"]
        for bad in (["orders:write"], []):
            with pytest.raises(ValueError, match="scopes"):
                apikeys.validate_scopes("pk", bad)


class TestThrottleAndSessions:
    def test_free_attempts_then_backoff(self) -> None:
        kw = {"locked_until": None, "ip_recent_failures": 0}
        assert check_login_allowed(NOW, recent_failures=2, last_failure_at=NOW, **kw).allowed  # type: ignore[arg-type]
        t = check_login_allowed(NOW, recent_failures=5, last_failure_at=NOW, **kw)  # type: ignore[arg-type]
        assert not t.allowed and t.retry_after == 5
        later = NOW + timedelta(seconds=4)
        assert check_login_allowed(later, recent_failures=5, last_failure_at=NOW, **kw).allowed  # type: ignore[arg-type]
        capped = check_login_allowed(NOW, recent_failures=40, last_failure_at=NOW, **kw)  # type: ignore[arg-type]
        assert capped.retry_after == 31

    def test_lock_and_ip_limit(self) -> None:
        locked = check_login_allowed(
            NOW,
            locked_until=NOW + timedelta(minutes=15),
            recent_failures=0,
            last_failure_at=None,
            ip_recent_failures=0,
        )
        assert locked.locked and not locked.allowed
        ip = check_login_allowed(
            NOW, locked_until=None, recent_failures=0, last_failure_at=None, ip_recent_failures=50
        )
        assert not ip.allowed and not ip.locked
        assert should_lock(LOCK_AFTER_FAILURES) and not should_lock(LOCK_AFTER_FAILURES - 1)

    @pytest.mark.parametrize(
        ("ua", "family"),
        [
            (
                "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
                "chrome",
            ),
            ("Mozilla/5.0 (Windows NT 10.0) Chrome/131.0 Safari/537.36 Edg/131.0", "edge"),
            ("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", "firefox"),
            ("Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Version/18.1 Safari/605.1.15", "safari"),
            ("curl/8.5.0", "other"),
            (None, "other"),
        ],
    )
    def test_ua_family(self, ua: str | None, family: str) -> None:
        assert ua_family(ua) == family

    def test_session_lifetime(self) -> None:
        exp = NOW + timedelta(hours=12)
        assert session_valid(NOW, expires_at=exp, last_seen_at=NOW, revoked=False)
        idle = NOW + timedelta(minutes=31)
        assert not session_valid(idle, expires_at=exp, last_seen_at=NOW, revoked=False)
        assert not session_valid(exp, expires_at=exp, last_seen_at=exp, revoked=False)
        assert not session_valid(NOW, expires_at=exp, last_seen_at=NOW, revoked=True)

    def test_recent_2fa(self) -> None:
        assert has_recent_2fa(NOW, NOW - timedelta(minutes=10))
        assert not has_recent_2fa(NOW, NOW - timedelta(minutes=10, seconds=1))
        assert not has_recent_2fa(NOW, None)

    def test_token_helpers(self) -> None:
        assert len(token_hash("x")) == 64
        assert csrf_token(b"k" * 32, "a") != csrf_token(b"k" * 32, "b")
