-- merchant_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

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

CREATE TABLE merchants (
	id TEXT NOT NULL,
	display_name TEXT NOT NULL,
	legal_name TEXT,
	mcc TEXT,
	gstin TEXT,
	support_email TEXT,
	support_phone TEXT,
	status TEXT NOT NULL,
	version INTEGER DEFAULT '1' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT merchants_status CHECK (status IN ('pending_kyc','active','restricted','suspended','closed'))
);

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

CREATE TABLE payees (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	vpa_encrypted BYTEA NOT NULL,
	vpa_hash TEXT NOT NULL,
	vpa_masked TEXT NOT NULL,
	name TEXT NOT NULL,
	status TEXT NOT NULL,
	created_by TEXT NOT NULL,
	verified_at TIMESTAMP WITH TIME ZONE,
	active_from TIMESTAMP WITH TIME ZONE NOT NULL,
	activated_at TIMESTAMP WITH TIME ZONE,
	removed_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT payees_status CHECK (status IN ('pending_verification','verified','active','retired','removed'))
);

CREATE UNIQUE INDEX payees_one_active ON payees (merchant_id, livemode) WHERE status = 'active';

CREATE UNIQUE INDEX payees_unique_vpa ON payees (merchant_id, livemode, vpa_hash) WHERE status <> 'removed';

CREATE TABLE settings (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	auto_confirm_cap_paise BIGINT NOT NULL,
	device_cap_paise BIGINT NOT NULL,
	order_expiry_seconds INTEGER NOT NULL,
	max_order_paise BIGINT NOT NULL,
	matching_mode TEXT DEFAULT 'reference' NOT NULL,
	allowed_domains TEXT[] DEFAULT '{}' NOT NULL,
	version INTEGER DEFAULT '1' NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode),
	CONSTRAINT settings_auto_cap CHECK (auto_confirm_cap_paise BETWEEN 100 AND 10000000),
	CONSTRAINT settings_device_cap CHECK (device_cap_paise BETWEEN 0 AND 200000),
	CONSTRAINT settings_expiry CHECK (order_expiry_seconds BETWEEN 120 AND 86400),
	CONSTRAINT settings_max_order CHECK (max_order_paise BETWEEN 100 AND 50000000),
	CONSTRAINT settings_mode CHECK (matching_mode IN ('reference','unique_amount'))
);
