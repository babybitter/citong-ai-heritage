CREATE TABLE account_credentials (
    account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE RESTRICT,
    password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
    password_changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    credential_version bigint NOT NULL DEFAULT 1 CHECK (credential_version > 0)
);

CREATE TABLE auth_sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
    token_digest text NOT NULL UNIQUE CHECK (token_digest ~ '^[a-f0-9]{64}$'),
    security_version bigint NOT NULL CHECK (security_version > 0),
    created_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    idle_expires_at timestamptz NOT NULL,
    absolute_expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoke_reason text CHECK (revoke_reason IN ('logout','relogin','password_change','account_status','admin_revoke','credential_reset')),
    CHECK (created_at <= last_seen_at AND last_seen_at <= idle_expires_at
           AND idle_expires_at <= absolute_expires_at),
    CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL)),
    CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);
CREATE INDEX ix_auth_sessions_account ON auth_sessions(account_id);
CREATE INDEX ix_auth_sessions_expiry ON auth_sessions(absolute_expires_at);

CREATE TABLE auth_rate_buckets (
    scope text NOT NULL CHECK (scope IN ('login_handle','peer')),
    key_digest text NOT NULL CHECK (key_digest ~ '^[a-f0-9]{64}$'),
    window_started_at timestamptz NOT NULL,
    attempts bigint NOT NULL CHECK (attempts >= 0),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (scope,key_digest),
    CHECK (expires_at > window_started_at)
);
CREATE INDEX ix_auth_rate_buckets_expiry ON auth_rate_buckets(expires_at);

CREATE TABLE auth_security_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_code text NOT NULL CHECK (event_code IN
      ('login_success','login_rejected','logout','password_change','account_status','admin_revoke','credential_reset')),
    actor_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
    target_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    request_id uuid NOT NULL,
    details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object')
);
