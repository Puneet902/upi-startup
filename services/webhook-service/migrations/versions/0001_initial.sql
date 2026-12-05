-- webhook_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

CREATE TABLE deliveries (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	endpoint_id TEXT NOT NULL,
	event_id TEXT NOT NULL,
	event_type TEXT NOT NULL,
	attempt INTEGER DEFAULT '0' NOT NULL,
	status TEXT NOT NULL,
	next_attempt_at TIMESTAMP WITH TIME ZONE,
	lease_until TIMESTAMP WITH TIME ZONE,
	last_status_code INTEGER,
	last_error TEXT,
	payload JSONB,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT deliveries_endpoint_event UNIQUE (endpoint_id, event_id),
	CONSTRAINT deliveries_status CHECK (status IN ('pending','delivering','succeeded','failed'))
);

CREATE INDEX deliveries_tenant ON deliveries (merchant_id, livemode, id);

CREATE TABLE delivery_queue (
	delivery_id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	endpoint_id TEXT NOT NULL,
	due_at TIMESTAMP WITH TIME ZONE NOT NULL,
	lease_until TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (delivery_id)
);

CREATE INDEX delivery_queue_due ON delivery_queue (due_at);

CREATE TABLE endpoints (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	url TEXT NOT NULL,
	description TEXT,
	enabled_events TEXT[] NOT NULL,
	status TEXT NOT NULL,
	secret_encrypted BYTEA NOT NULL,
	previous_secret_encrypted BYTEA,
	previous_secret_expires_at TIMESTAMP WITH TIME ZONE,
	failing_since TIMESTAMP WITH TIME ZONE,
	disabled_reason TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT endpoints_status CHECK (status IN ('enabled','disabled'))
);

CREATE INDEX endpoints_tenant ON endpoints (merchant_id, livemode, id);

CREATE TABLE events (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	id TEXT NOT NULL,
	type TEXT NOT NULL,
	envelope JSONB NOT NULL,
	stored_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (merchant_id, livemode, id)
);

CREATE INDEX events_stored ON events (merchant_id, livemode, stored_at);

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
