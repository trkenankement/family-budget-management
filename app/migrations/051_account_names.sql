-- Retain the high water mark too. A deleted account ID must not be reused.
CREATE TEMP TABLE old_account_seq AS SELECT seq FROM sqlite_sequence WHERE name='accounts';
CREATE TABLE accounts_by_owner (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL COLLATE NOCASE,
    kind TEXT NOT NULL DEFAULT 'banka' CHECK (kind IN ('nakit', 'banka', 'ortak', 'kredi_karti', 'birikim', 'yatirim')),
    owner_member_id INTEGER REFERENCES members (id),
    payment_day INTEGER CHECK (payment_day IS NULL OR payment_day BETWEEN 1 AND 31),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    track_balance INTEGER NOT NULL DEFAULT 0 CHECK (track_balance IN (0, 1)),
    opening_balance_minor INTEGER NOT NULL DEFAULT 0,
    opening_date TEXT,
    statement_day INTEGER CHECK (statement_day IS NULL OR statement_day BETWEEN 1 AND 31),
    credit_limit_minor INTEGER CHECK (credit_limit_minor IS NULL OR credit_limit_minor >= 0),
    is_kasa INTEGER NOT NULL DEFAULT 0 CHECK (is_kasa IN (0, 1)),
    saving_category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    version INTEGER NOT NULL DEFAULT 1,
    interest_rule TEXT DEFAULT NULL CHECK (interest_rule IS NULL OR length(interest_rule) BETWEEN 2 AND 400),
    currency TEXT CHECK (currency IN ('TRY', 'USD', 'EUR', 'GBP')));
INSERT INTO accounts_by_owner SELECT * FROM accounts;
DROP TABLE accounts;
ALTER TABLE accounts_by_owner RENAME TO accounts;
UPDATE sqlite_sequence SET seq = max(seq, coalesce((SELECT seq FROM old_account_seq), 0)) WHERE name='accounts';
DROP TABLE old_account_seq;
CREATE UNIQUE INDEX account_member_name ON accounts(owner_member_id, name) WHERE owner_member_id IS NOT NULL;
CREATE UNIQUE INDEX account_shared_name ON accounts(name) WHERE owner_member_id IS NULL;
