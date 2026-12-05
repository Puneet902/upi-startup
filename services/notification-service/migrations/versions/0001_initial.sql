-- notification_db revision 0001. Frozen: generated once from app/repo/tables.py; never edit, add a revision.

CREATE TABLE adapter_incidents (
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	connection_id TEXT NOT NULL,
	adapter TEXT NOT NULL,
	reason TEXT NOT NULL,
	degraded_event_id TEXT NOT NULL,
	degraded_at TIMESTAMP WITH TIME ZONE NOT NULL,
	recovered_at TIMESTAMP WITH TIME ZONE,
	notified_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (merchant_id, livemode, connection_id)
);

CREATE TABLE batch_items (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	batch_key TEXT NOT NULL,
	event_id TEXT NOT NULL,
	item JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	flushed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	UNIQUE (event_id)
);

CREATE INDEX batch_items_open ON batch_items (merchant_id, livemode, batch_key, created_at);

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

CREATE TABLE notification_intents (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	category TEXT NOT NULL,
	template TEXT NOT NULL,
	dedupe_key TEXT NOT NULL,
	roles TEXT[] NOT NULL,
	variables JSONB NOT NULL,
	status TEXT NOT NULL,
	attempts INTEGER DEFAULT '0' NOT NULL,
	last_error TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT intents_status CHECK (status IN ('queued','expanded','failed')),
	CONSTRAINT intents_category CHECK (category IN ('security','attention','adapter','webhooks')),
	UNIQUE (dedupe_key)
);

CREATE TABLE notification_preferences (
	user_id TEXT NOT NULL,
	attention BOOLEAN DEFAULT 'true' NOT NULL,
	adapter BOOLEAN DEFAULT 'true' NOT NULL,
	webhooks BOOLEAN DEFAULT 'true' NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (user_id)
);

CREATE TABLE notifications (
	id TEXT NOT NULL,
	merchant_id TEXT NOT NULL,
	livemode BOOLEAN NOT NULL,
	category TEXT NOT NULL,
	template TEXT NOT NULL,
	dedupe_key TEXT NOT NULL,
	user_id TEXT NOT NULL,
	variables JSONB NOT NULL,
	status TEXT NOT NULL,
	attempts INTEGER DEFAULT '0' NOT NULL,
	next_attempt_at TIMESTAMP WITH TIME ZONE NOT NULL,
	sent_at TIMESTAMP WITH TIME ZONE,
	last_error TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT notifications_status CHECK (status IN ('queued','sent','failed','suppressed')),
	CONSTRAINT notifications_category CHECK (category IN ('security','attention','adapter','webhooks')),
	UNIQUE (dedupe_key)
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

CREATE TABLE send_log (
	id BIGSERIAL NOT NULL,
	user_id TEXT NOT NULL,
	at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE INDEX send_log_user_at ON send_log (user_id, at);
