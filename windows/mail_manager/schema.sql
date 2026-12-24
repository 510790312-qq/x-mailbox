CREATE TABLE IF NOT EXISTS accounts (
    id BIGSERIAL PRIMARY KEY,
    email TEXT NOT NULL,
    email_normalized TEXT NOT NULL UNIQUE,
    password_ciphertext TEXT NOT NULL,
    client_id TEXT NOT NULL,
    refresh_token_ciphertext TEXT NOT NULL,
    refresh_lease_token TEXT,
    refresh_lease_expires_at TIMESTAMP WITH TIME ZONE,
    last_refresh_time TIMESTAMP WITH TIME ZONE,
    bound BOOLEAN NOT NULL DEFAULT FALSE,
    bound_at TIMESTAMP WITH TIME ZONE,
    bound_flag TEXT NOT NULL DEFAULT '',
    pinned_at TIMESTAMP WITH TIME ZONE,
    token_valid BOOLEAN NOT NULL DEFAULT TRUE,
    verification_code_ciphertext TEXT,
    verification_code_received_at TIMESTAMP WITH TIME ZONE,
    verification_code_sender TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (length(trim(email)) > 0),
    CHECK (length(trim(email_normalized)) > 0),
    CHECK (length(trim(client_id)) > 0)
);

CREATE INDEX IF NOT EXISTS accounts_status_idx
    ON accounts (bound, token_valid);

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS refresh_lease_token TEXT;

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS refresh_lease_expires_at TIMESTAMP WITH TIME ZONE;

CREATE INDEX IF NOT EXISTS accounts_refresh_lease_expires_at_idx
    ON accounts (refresh_lease_expires_at)
    WHERE refresh_lease_token IS NOT NULL;

CREATE TABLE IF NOT EXISTS auth_sessions (
    session_hash TEXT PRIMARY KEY,
    csrf_hash CHAR(64) NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (length(trim(session_hash)) > 0),
    CHECK (expires_at > created_at)
);

CREATE INDEX IF NOT EXISTS auth_sessions_expires_at_idx
    ON auth_sessions (expires_at);

CREATE TABLE IF NOT EXISTS login_failures (
    client_key TEXT PRIMARY KEY,
    failure_count INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMP WITH TIME ZONE,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (length(trim(client_key)) > 0),
    CHECK (failure_count >= 0)
);

CREATE INDEX IF NOT EXISTS login_failures_locked_until_idx
    ON login_failures (locked_until)
    WHERE locked_until IS NOT NULL;

CREATE INDEX IF NOT EXISTS login_failures_updated_at_idx
    ON login_failures (updated_at);

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS client_secret_ciphertext TEXT;

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS recovery_email TEXT;

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS verification_code_ciphertext TEXT;

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS verification_code_received_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS verification_code_sender TEXT;

-- Red/green flag marks (freddy, 2026-12-23): '' = unmarked,
-- 'red' / 'green' = marked. Existing bound accounts become red.
ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS bound_flag TEXT NOT NULL DEFAULT '';

UPDATE accounts SET bound_flag = 'red'
    WHERE bound = TRUE AND (bound_flag IS NULL OR bound_flag = '');

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_ciphertext TEXT NOT NULL
);

-- 2FA (TOTP) entries: independent module, separate from mailbox accounts.
CREATE TABLE IF NOT EXISTS twofa_entries (
    id BIGSERIAL PRIMARY KEY,
    account TEXT NOT NULL,
    account_normalized TEXT NOT NULL UNIQUE,
    issuer TEXT NOT NULL DEFAULT '',
    secret_ciphertext TEXT NOT NULL,
    digits INTEGER NOT NULL DEFAULT 6,
    period INTEGER NOT NULL DEFAULT 30,
    algorithm TEXT NOT NULL DEFAULT 'SHA1',
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (length(trim(account)) > 0)
);

-- API短信接码 entries: independent module, separate from accounts/2FA.
-- api_url_ciphertext holds the token-bearing link, Fernet-encrypted.
CREATE TABLE IF NOT EXISTS sms_entries (
    id BIGSERIAL PRIMARY KEY,
    phone TEXT NOT NULL,
    phone_normalized TEXT NOT NULL UNIQUE,
    api_url_ciphertext TEXT NOT NULL,
    last_code TEXT NOT NULL DEFAULT '',
    last_content TEXT NOT NULL DEFAULT '',
    last_received_at TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    last_checked_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (length(trim(phone)) > 0)
);

-- Pinned mailboxes (freddy, 2026-12-25): pinned_at NULL = not pinned;
-- pinned rows sort first, most recently pinned on top.
ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS pinned_at TIMESTAMP WITH TIME ZONE;
