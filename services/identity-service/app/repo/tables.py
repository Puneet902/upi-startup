"""identity_db (docs/03 §5). Merchant-scoped tables have RLS (see migration 0001); user-scoped
tables do not, because identity must find a user by email before anyone is authenticated."""

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB

from directupi_common.db import add_standard_tables

metadata = MetaData()
add_standard_tables(metadata)
TS = DateTime(timezone=True)

accounts = Table(  # one per merchant; id is the mer_ id every other service uses
    "accounts",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("status", Text, nullable=False),  # active | suspended | closed
    Column("created_at", TS, nullable=False),
)
users = Table(
    "users",
    metadata,
    Column("id", Text, primary_key=True),
    Column("email_hash", Text, nullable=False, unique=True),
    Column("email_encrypted", LargeBinary, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("status", Text, nullable=False),  # pending (email unverified) | active | disabled
    Column("email_verified_at", TS),
    Column("created_at", TS, nullable=False),
    Column("updated_at", TS, nullable=False),
)
memberships = Table(
    "memberships",
    metadata,
    Column("merchant_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("user_id", Text, ForeignKey("users.id"), nullable=False),
    Column("role", Text, nullable=False),
    Column("created_at", TS, nullable=False),
    PrimaryKeyConstraint("merchant_id", "user_id"),
    Index("memberships_user", "user_id"),
)
invites = Table(
    "invites",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("email_hash", Text, nullable=False),
    Column("email_encrypted", LargeBinary, nullable=False),
    Column("role", Text, nullable=False),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("invited_by", Text, nullable=False),
    Column("expires_at", TS, nullable=False),
    Column("accepted_at", TS),
    Column("revoked_at", TS),
    Column("created_at", TS, nullable=False),
)
email_tokens = Table(
    "email_tokens",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("users.id"), nullable=False),
    Column("purpose", Text, nullable=False),  # verify_email | reset_password
    Column("expires_at", TS, nullable=False),
    Column("used_at", TS),
    Column("created_at", TS, nullable=False),
)
totp_secrets = Table(
    "totp_secrets",
    metadata,
    Column("user_id", Text, ForeignKey("users.id"), primary_key=True),
    Column("secret_encrypted", LargeBinary, nullable=False),
    Column("last_used_step", BigInteger),
    Column("created_at", TS, nullable=False),
)
webauthn_credentials = Table(
    "webauthn_credentials",
    metadata,
    Column("id", Text, primary_key=True),  # base64url credential id
    Column("user_id", Text, ForeignKey("users.id"), nullable=False),
    Column("public_key", LargeBinary, nullable=False),
    Column("sign_count", BigInteger, nullable=False),
    Column("name", Text, nullable=False),
    Column("created_at", TS, nullable=False),
    Column("last_used_at", TS),
    Index("webauthn_user", "user_id"),
)
recovery_codes = Table(
    "recovery_codes",
    metadata,
    Column("user_id", Text, ForeignKey("users.id"), nullable=False),
    Column("code_hash", Text, nullable=False),
    Column("used_at", TS),
    PrimaryKeyConstraint("user_id", "code_hash"),
)
login_challenges = Table(  # state between password and second factor (and during 2FA enrolment)
    "login_challenges",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("users.id"), nullable=False),
    Column("pending_totp_encrypted", LargeBinary),
    Column("webauthn_challenge", LargeBinary),
    Column("attempts", Integer, nullable=False),
    Column("expires_at", TS, nullable=False),
    Column("used_at", TS),
    Column("created_at", TS, nullable=False),
)
sessions = Table(
    "sessions",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("users.id"), nullable=False),
    Column("merchant_id", Text, nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("mfa_at", TS),
    Column("webauthn_challenge", LargeBinary),
    Column("ua_family", Text, nullable=False),
    Column("ip_hash", Text, nullable=False),
    Column("created_at", TS, nullable=False),
    Column("expires_at", TS, nullable=False),
    Column("last_seen_at", TS, nullable=False),
    Column("revoked_at", TS),
    Index("sessions_user", "user_id"),
)
login_attempts = Table(
    "login_attempts",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("email_hash", Text, nullable=False),
    Column("ip_hash", Text, nullable=False),
    Column("success", Boolean, nullable=False),
    Column("at", TS, nullable=False),
    Index("login_attempts_email", "email_hash", "at"),
    Index("login_attempts_ip", "ip_hash", "at"),
)
api_keys = Table(
    "api_keys",
    metadata,
    Column("id", Text, primary_key=True),
    Column("merchant_id", Text, ForeignKey("accounts.id"), nullable=False),
    Column("livemode", Boolean, nullable=False),
    Column("kind", Text, nullable=False),  # sk | pk
    Column("name", Text, nullable=False),
    Column("secret_hmac", Text, nullable=False),
    Column("scopes", ARRAY(Text), nullable=False),
    Column("ip_allowlist", ARRAY(Text), nullable=False),
    Column("status", Text, nullable=False),  # active | revoked
    Column("expires_at", TS),  # set when rolled with a grace period
    Column("rolled_to", Text),
    Column("created_by", Text, nullable=False),
    Column("created_at", TS, nullable=False),
    Column("last_used_at", TS),
    Index("api_keys_merchant", "merchant_id", "livemode"),
)
jwks_keys = Table(
    "jwks_keys",
    metadata,
    Column("kid", Text, primary_key=True),
    Column("private_key_encrypted", LargeBinary, nullable=False),
    Column("public_jwk", JSONB, nullable=False),
    Column("created_at", TS, nullable=False),
    Column("retired_at", TS),
)
