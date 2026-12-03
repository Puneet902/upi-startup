-- order_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

CREATE TABLE active_payees (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	payee_id TEXT NOT NULL,
	vpa_encrypted BYTEA NOT NULL,
	vpa_hash TEXT NOT NULL,
	vpa_masked TEXT NOT NULL,
	name TEXT NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode)
);

CREATE TABLE amount_slots (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	base_amount_paise BIGINT NOT NULL,
	offset_paise SMALLINT NOT NULL,
	payable_amount_paise BIGINT NOT NULL,
	order_id TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode, base_amount_paise, offset_paise),
	CONSTRAINT amount_slots_payable UNIQUE (merchant_id, livemode, payable_amount_paise),
	CONSTRAINT amount_slots_offset CHECK (offset_paise BETWEEN 1 AND 99),
	CONSTRAINT amount_slots_sum CHECK (payable_amount_paise = base_amount_paise + offset_paise)
);

CREATE INDEX amount_slots_order ON amount_slots (order_id);

CREATE TABLE checkout_routes (
	token_hash BYTEA NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	order_id TEXT NOT NULL,
	PRIMARY KEY (token_hash)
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

CREATE TABLE merchant_profiles (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	display_name TEXT NOT NULL,
	mcc TEXT,
	status TEXT NOT NULL,
	version INTEGER NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode)
);

CREATE TABLE merchant_settings (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	order_expiry_seconds INTEGER NOT NULL,
	max_order_paise BIGINT NOT NULL,
	matching_mode TEXT NOT NULL,
	allowed_domains TEXT[] NOT NULL,
	version INTEGER NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode),
	CONSTRAINT settings_mode CHECK (matching_mode IN ('reference','unique_amount'))
);

CREATE TABLE orders (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	tr TEXT NOT NULL,
	reference TEXT NOT NULL,
	amount_paise BIGINT NOT NULL,
	payable_amount_paise BIGINT NOT NULL,
	currency TEXT DEFAULT 'INR' NOT NULL,
	payee_id TEXT NOT NULL,
	payee_vpa_encrypted BYTEA NOT NULL,
	payee_vpa_hash TEXT NOT NULL,
	payee_vpa_masked TEXT NOT NULL,
	payee_name TEXT NOT NULL,
	merchant_display_name TEXT NOT NULL,
	mcc TEXT,
	status TEXT DEFAULT 'created' NOT NULL,
	description TEXT,
	metadata JSONB DEFAULT '{}'::jsonb NOT NULL,
	customer JSONB,
	return_url TEXT,
	checkout_token_hash BYTEA NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	paid_at TIMESTAMP WITH TIME ZONE,
	match_id TEXT,
	utr TEXT,
	trust_tier TEXT,
	match_method TEXT,
	payer_vpa_masked TEXT,
	attention_reason TEXT,
	version INTEGER DEFAULT '1' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT orders_amount CHECK (amount_paise BETWEEN 100 AND 50000000),
	CONSTRAINT orders_payable CHECK (payable_amount_paise >= amount_paise AND payable_amount_paise <= amount_paise + 99),
	CONSTRAINT orders_currency CHECK (currency = 'INR'),
	CONSTRAINT orders_status CHECK (status IN ('created','awaiting_payment','confirming','paid','expired','cancelled','needs_attention')),
	CONSTRAINT orders_paid_has_match CHECK (status <> 'paid' OR (match_id IS NOT NULL AND utr IS NOT NULL AND paid_at IS NOT NULL)),
	CONSTRAINT orders_attention CHECK (status <> 'needs_attention' OR attention_reason IS NOT NULL),
	UNIQUE (tr),
	UNIQUE (checkout_token_hash),
	UNIQUE (match_id)
);

CREATE INDEX orders_listing ON orders (merchant_id, livemode, id);

CREATE UNIQUE INDEX orders_ref_active ON orders (merchant_id, livemode, reference) WHERE status <> 'cancelled';

CREATE UNIQUE INDEX orders_utr ON orders (merchant_id, livemode, utr);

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

CREATE TABLE removed_payees (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	payee_id TEXT NOT NULL,
	removed_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode, payee_id)
);

CREATE TABLE scheduled_jobs (
	id BIGSERIAL NOT NULL,
	kind TEXT NOT NULL,
	ref TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	due_at TIMESTAMP WITH TIME ZONE NOT NULL,
	attempts INTEGER DEFAULT '0' NOT NULL,
	last_error TEXT,
	PRIMARY KEY (id),
	CONSTRAINT scheduled_jobs_kind_ref UNIQUE (kind, ref)
);

CREATE INDEX scheduled_jobs_due ON scheduled_jobs (kind, due_at);

CREATE TABLE order_transitions (
	id BIGSERIAL NOT NULL,
	order_id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	from_status TEXT,
	to_status TEXT NOT NULL,
	cause_event_id TEXT,
	actor TEXT,
	at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT transitions_to CHECK (to_status IN ('created','awaiting_payment','confirming','paid','expired','cancelled','needs_attention')),
	FOREIGN KEY(order_id) REFERENCES orders (id)
);

CREATE INDEX order_transitions_order ON order_transitions (order_id, id);

CREATE TABLE utr_claims (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	order_id TEXT NOT NULL,
	utr TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(order_id) REFERENCES orders (id)
);

CREATE INDEX utr_claims_order ON utr_claims (order_id);
