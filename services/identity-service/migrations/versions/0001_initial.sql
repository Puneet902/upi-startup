-- identity_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

CREATE TABLE accounts (
    id TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);

CREATE TABLE idempotency_keys (
    key TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    livemode BOOLEAN NOT NULL,
    request_hash TEXT NOT NULL,
    response JSONB,
    status_code INTEGER,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (merchant_id, livemode, key)
);

CREATE INDEX idempotency_keys_created_at ON idempotency_keys (created_at);

CREATE TABLE inbox (
    event_id TEXT NOT NULL,
    received_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (event_id)
);

CREATE TABLE jwks_keys (
    kid TEXT NOT NULL,
    private_key_encrypted BYTEA NOT NULL,
    public_jwk JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    retired_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (kid)
);

CREATE TABLE login_attempts (
    id BIGSERIAL NOT NULL,
    email_hash TEXT NOT NULL,
    ip_hash TEXT NOT NULL,
    success BOOLEAN NOT NULL,
    at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX login_attempts_email ON login_attempts (email_hash, at);

CREATE INDEX login_attempts_ip ON login_attempts (ip_hash, at);

CREATE TABLE outbox (
    id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    subject TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    next_attempt_at TIMESTAMP WITH TIME ZONE NOT NULL,
    published_at TIMESTAMP WITH TIME ZONE,
    attempts INTEGER DEFAULT '0' NOT NULL,
    last_error TEXT,
    PRIMARY KEY (id)
);

CREATE INDEX outbox_pending ON outbox (next_attempt_at) WHERE published_at IS NULL;

CREATE TABLE users (
    id TEXT NOT NULL,
    email_hash TEXT NOT NULL,
    email_encrypted BYTEA NOT NULL,
    password_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    email_verified_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (email_hash)
);

CREATE TABLE api_keys (
    id TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    livemode BOOLEAN NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    secret_hmac TEXT NOT NULL,
    scopes TEXT[] NOT NULL,
    ip_allowlist TEXT[] NOT NULL,
    status TEXT NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE,
    rolled_to TEXT,
    created_by TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    last_used_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(merchant_id) REFERENCES accounts (id)
);

CREATE INDEX api_keys_merchant ON api_keys (merchant_id, livemode);

CREATE TABLE email_tokens (
    token_hash TEXT NOT NULL,
    user_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (token_hash),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE invites (
    id TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    email_hash TEXT NOT NULL,
    email_encrypted BYTEA NOT NULL,
    role TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    invited_by TEXT NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    accepted_at TIMESTAMP WITH TIME ZONE,
    revoked_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(merchant_id) REFERENCES accounts (id),
    UNIQUE (token_hash)
);

CREATE TABLE login_challenges (
    token_hash TEXT NOT NULL,
    user_id TEXT NOT NULL,
    pending_totp_encrypted BYTEA,
    webauthn_challenge BYTEA,
    attempts INTEGER NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (token_hash),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE memberships (
    merchant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (merchant_id, user_id),
    FOREIGN KEY(merchant_id) REFERENCES accounts (id),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE INDEX memberships_user ON memberships (user_id);

CREATE TABLE recovery_codes (
    user_id TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (user_id, code_hash),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE sessions (
    token_hash TEXT NOT NULL,
    user_id TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    livemode BOOLEAN NOT NULL,
    mfa_at TIMESTAMP WITH TIME ZONE,
    webauthn_challenge BYTEA,
    ua_family TEXT NOT NULL,
    ip_hash TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    last_seen_at TIMESTAMP WITH TIME ZONE NOT NULL,
    revoked_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (token_hash),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE INDEX sessions_user ON sessions (user_id);

CREATE TABLE totp_secrets (
    user_id TEXT NOT NULL,
    secret_encrypted BYTEA NOT NULL,
    last_used_step BIGINT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (user_id),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE webauthn_credentials (
    id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    public_key BYTEA NOT NULL,
    sign_count BIGINT NOT NULL,
    name TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    last_used_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE INDEX webauthn_user ON webauthn_credentials (user_id);
