-- matching_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

CREATE TABLE attention_cases (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	reason TEXT NOT NULL,
	order_id TEXT,
	credit_id TEXT,
	amount_paise BIGINT,
	status TEXT DEFAULT 'open' NOT NULL,
	maker_user_id TEXT,
	maker_decision JSONB,
	checker_user_id TEXT,
	resolution JSONB,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	resolved_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT cases_reason CHECK (reason IN ('unmatched_credit','ambiguous','amount_mismatch','late_payment','duplicate_credit','needs_approval','security_review','cancelled_but_paid','conflict')),
	CONSTRAINT cases_status CHECK (status IN ('open','pending_checker','resolved')),
	CONSTRAINT cases_maker_checker CHECK (checker_user_id IS NULL OR checker_user_id <> maker_user_id)
);

CREATE INDEX cases_credit ON attention_cases (credit_id);

CREATE UNIQUE INDEX cases_one_open_per_reason ON attention_cases (credit_id, reason) WHERE status IN ('open','pending_checker');

CREATE INDEX cases_order ON attention_cases (order_id);

CREATE INDEX cases_queue ON attention_cases (merchant_id, livemode, status, id);

CREATE TABLE credits_view (
	credit_id TEXT NOT NULL,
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
	lookup_confirmed BOOLEAN NOT NULL,
	payee_mismatch BOOLEAN NOT NULL,
	conflict BOOLEAN NOT NULL,
	first_seen_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (credit_id),
	CONSTRAINT credits_amount CHECK (amount_paise > 0),
	CONSTRAINT credits_tier CHECK (trust_tier IN ('bank_verified','provider_verified','device_observed','simulated'))
);

CREATE INDEX credits_tr ON credits_view (merchant_id, livemode, reference_tr);

CREATE INDEX credits_utr ON credits_view (merchant_id, livemode, utr);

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

CREATE TABLE matches (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	order_id TEXT NOT NULL,
	credit_id TEXT NOT NULL,
	utr TEXT NOT NULL,
	method TEXT NOT NULL,
	trust_tier TEXT NOT NULL,
	decided_by TEXT NOT NULL,
	decided_at TIMESTAMP WITH TIME ZONE NOT NULL,
	reversed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT matches_utr_once UNIQUE (merchant_id, livemode, utr),
	CONSTRAINT matches_method CHECK (method IN ('reference','unique_amount','manual')),
	CONSTRAINT matches_tier CHECK (trust_tier IN ('bank_verified','provider_verified','device_observed','simulated')),
	UNIQUE (order_id),
	UNIQUE (credit_id)
);

CREATE TABLE merchant_caps (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	auto_confirm_cap_paise BIGINT NOT NULL,
	device_cap_paise BIGINT NOT NULL,
	version INTEGER NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode)
);

CREATE TABLE orders_view (
	order_id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	tr TEXT NOT NULL,
	status TEXT NOT NULL,
	amount_paise BIGINT NOT NULL,
	payable_amount_paise BIGINT NOT NULL,
	payee_vpa_hash TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	as_of TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (order_id)
);

CREATE INDEX orders_payable ON orders_view (merchant_id, livemode, payable_amount_paise);

CREATE INDEX orders_tr ON orders_view (merchant_id, livemode, tr);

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

CREATE TABLE utr_claims (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	order_id TEXT NOT NULL,
	utr TEXT NOT NULL,
	ip_hash BYTEA,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	outcome TEXT,
	PRIMARY KEY (id),
	CONSTRAINT claims_outcome CHECK (outcome IN ('found_credit','no_credit_yet'))
);

CREATE INDEX claims_utr ON utr_claims (merchant_id, livemode, utr);
