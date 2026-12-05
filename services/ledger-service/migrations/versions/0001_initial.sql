-- ledger_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

CREATE TABLE anchors (
	id BIGSERIAL NOT NULL,
	chain_key TEXT NOT NULL,
	seq BIGINT NOT NULL,
	entry_hash BYTEA NOT NULL,
	s3_key TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT anchors_entry_hash_len CHECK (length(entry_hash) = 32)
);

CREATE INDEX anchors_chain_seq ON anchors (chain_key, seq);

CREATE TABLE audit_log (
	seq BIGSERIAL NOT NULL,
	merchant_id TEXT,
	livemode BOOLEAN NOT NULL,
	entry_type TEXT NOT NULL,
	ref_id TEXT NOT NULL,
	source_event_id TEXT NOT NULL,
	payload_hash BYTEA NOT NULL,
	payload JSONB NOT NULL,
	occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,
	recorded_at TIMESTAMP WITH TIME ZONE NOT NULL,
	prev_hash BYTEA NOT NULL,
	entry_hash BYTEA NOT NULL,
	PRIMARY KEY (seq),
	CONSTRAINT audit_log_source_event UNIQUE (source_event_id),
	CONSTRAINT audit_log_no_fork UNIQUE (prev_hash),
	CONSTRAINT audit_log_payload_hash_len CHECK (length(payload_hash) = 32),
	CONSTRAINT audit_log_prev_hash_len CHECK (length(prev_hash) = 32),
	CONSTRAINT audit_log_entry_hash_len CHECK (length(entry_hash) = 32)
);

CREATE INDEX audit_log_merchant ON audit_log (merchant_id, livemode, seq);

CREATE INDEX audit_log_type ON audit_log (entry_type, seq);

CREATE TABLE chain_heads (
	chain_key TEXT NOT NULL,
	merchant_id TEXT,
	livemode BOOLEAN,
	last_seq BIGINT NOT NULL,
	last_hash BYTEA NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (chain_key),
	CONSTRAINT chain_heads_last_hash_len CHECK (length(last_hash) = 32)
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

CREATE TABLE ledger_entries (
	seq BIGSERIAL NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	entry_type TEXT NOT NULL,
	ref_id TEXT NOT NULL,
	source_event_id TEXT NOT NULL,
	payload_hash BYTEA NOT NULL,
	payload JSONB NOT NULL,
	occurred_at TIMESTAMP WITH TIME ZONE NOT NULL,
	recorded_at TIMESTAMP WITH TIME ZONE NOT NULL,
	prev_hash BYTEA NOT NULL,
	entry_hash BYTEA NOT NULL,
	PRIMARY KEY (seq),
	CONSTRAINT ledger_entries_source_event UNIQUE (source_event_id),
	CONSTRAINT ledger_entries_no_fork UNIQUE (merchant_id, livemode, prev_hash),
	CONSTRAINT ledger_entries_payload_hash_len CHECK (length(payload_hash) = 32),
	CONSTRAINT ledger_entries_prev_hash_len CHECK (length(prev_hash) = 32),
	CONSTRAINT ledger_entries_entry_hash_len CHECK (length(entry_hash) = 32)
);

CREATE INDEX ledger_entries_chain ON ledger_entries (merchant_id, livemode, seq);

CREATE INDEX ledger_entries_ref ON ledger_entries (merchant_id, livemode, ref_id, seq);

CREATE INDEX ledger_entries_type ON ledger_entries (merchant_id, livemode, entry_type, seq);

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
