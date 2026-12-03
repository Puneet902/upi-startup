-- verification_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

CREATE TABLE adapter_health (
	connection_id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	down_until TIMESTAMP WITH TIME ZONE NOT NULL,
	degraded BOOLEAN NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (connection_id)
);

CREATE TABLE credits (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	connection_id TEXT NOT NULL,
	adapter TEXT NOT NULL,
	trust_tier TEXT NOT NULL,
	utr TEXT NOT NULL,
	amount_paise BIGINT NOT NULL,
	payee_vpa_hash TEXT NOT NULL,
	payee_vpa_masked TEXT NOT NULL,
	payer_vpa_masked TEXT,
	reference_tr TEXT,
	credited_at TIMESTAMP WITH TIME ZONE NOT NULL,
	observed_at TIMESTAMP WITH TIME ZONE NOT NULL,
	source_event_id TEXT NOT NULL,
	lookup_confirmed BOOLEAN DEFAULT 'false' NOT NULL,
	payee_mismatch BOOLEAN DEFAULT 'false' NOT NULL,
	conflict BOOLEAN DEFAULT 'false' NOT NULL,
	evidence_ids TEXT[] NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT credits_utr UNIQUE (merchant_id, livemode, utr),
	CONSTRAINT credits_amount_positive CHECK (amount_paise > 0),
	CONSTRAINT credits_trust_tier CHECK (trust_tier IN ('bank_verified','provider_verified','device_observed','simulated'))
);

CREATE INDEX credits_reference_tr ON credits (merchant_id, livemode, reference_tr);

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

CREATE TABLE lookups_done (
	order_id TEXT NOT NULL,
	attempt SMALLINT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	done_at TIMESTAMP WITH TIME ZONE NOT NULL,
	result TEXT NOT NULL,
	PRIMARY KEY (order_id, attempt),
	CONSTRAINT lookups_done_attempt CHECK (attempt BETWEEN 1 AND 4)
);

CREATE TABLE orders_view (
	order_id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	tr TEXT NOT NULL,
	status TEXT NOT NULL,
	payable_amount_paise BIGINT NOT NULL,
	payee_vpa_hash TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	as_of TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (order_id),
	CONSTRAINT orders_view_tr UNIQUE (merchant_id, livemode, tr)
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

CREATE TABLE raw_evidence (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	connection_id TEXT NOT NULL,
	adapter TEXT NOT NULL,
	source_event_id TEXT NOT NULL,
	body_encrypted BYTEA NOT NULL,
	body_sha256 BYTEA NOT NULL,
	signature_valid BOOLEAN NOT NULL,
	received_at TIMESTAMP WITH TIME ZONE NOT NULL,
	delete_after TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT raw_evidence_source UNIQUE (adapter, connection_id, source_event_id),
	CONSTRAINT raw_evidence_signed CHECK (signature_valid)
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

CREATE TABLE sim_payments (
	id TEXT NOT NULL,
	simulation_id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	order_id TEXT NOT NULL,
	tr TEXT,
	utr TEXT NOT NULL,
	amount_paise BIGINT NOT NULL,
	payee_vpa_hash TEXT NOT NULL,
	payee_vpa_masked TEXT NOT NULL,
	payer_vpa_masked TEXT,
	credited_at TIMESTAMP WITH TIME ZONE NOT NULL,
	status TEXT NOT NULL,
	callback TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT sim_payments_utr UNIQUE (merchant_id, livemode, utr),
	CONSTRAINT sim_payments_test_only CHECK (NOT livemode),
	CONSTRAINT sim_payments_amount_positive CHECK (amount_paise > 0),
	CONSTRAINT sim_payments_status CHECK (status IN ('success','failed')),
	CONSTRAINT sim_payments_callback CHECK (callback IN ('pending','sent','lost','forged'))
);

CREATE INDEX sim_payments_tr ON sim_payments (merchant_id, livemode, tr);
