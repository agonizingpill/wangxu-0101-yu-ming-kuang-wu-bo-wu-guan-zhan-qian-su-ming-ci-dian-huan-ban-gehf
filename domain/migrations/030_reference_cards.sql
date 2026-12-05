CREATE TABLE reference_cards (
    id TEXT PRIMARY KEY,
    edition TEXT NOT NULL REFERENCES glossary_editions(id),
    answer TEXT NOT NULL,
    answer_digest TEXT NOT NULL CHECK (length(answer_digest)=64),
    status TEXT NOT NULL CHECK (status IN ('active','withdrawn')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    withdrawn_at TEXT,
    withdrawn_reason TEXT,
    withdrawn_detail TEXT,
    CHECK (
        (status='active' AND withdrawn_at IS NULL AND withdrawn_reason IS NULL AND withdrawn_detail IS NULL)
        OR (status='withdrawn' AND withdrawn_at IS NOT NULL AND withdrawn_reason IS NOT NULL)
    )
);

-- A question answer may be reissued after a handoff, but only one printed
-- version of that same answer may be in circulation at a time.
CREATE UNIQUE INDEX one_active_card_per_answer ON reference_cards(answer_digest) WHERE status='active';

CREATE TABLE card_phrasings (
    card TEXT NOT NULL REFERENCES reference_cards(id),
    query_text TEXT NOT NULL,
    region TEXT NOT NULL,
    hall TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0 CHECK (requests>=0),
    PRIMARY KEY (card, query_text, region, hall)
);

CREATE INDEX card_phrasings_by_question ON card_phrasings(query_text, region, hall);

CREATE TABLE reference_card_plans (
    plan INTEGER PRIMARY KEY AUTOINCREMENT,
    edition TEXT NOT NULL REFERENCES glossary_editions(id),
    requested_limit INTEGER NOT NULL CHECK (requested_limit BETWEEN 1 AND 200),
    card_ids TEXT NOT NULL,
    discards TEXT NOT NULL,
    total_requests INTEGER NOT NULL CHECK (total_requests>=0),
    covered_requests INTEGER NOT NULL CHECK (covered_requests>=0),
    mineral_count INTEGER NOT NULL CHECK (mineral_count>=0),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (covered_requests<=total_requests)
);

-- Slips that arrive after a printed card pack are backfilled against the
-- card that was actually used; the request number makes a retry a no-op.
CREATE TABLE card_uses (
    request_id TEXT PRIMARY KEY,
    card TEXT NOT NULL REFERENCES reference_cards(id),
    query_text TEXT NOT NULL,
    region TEXT NOT NULL,
    hall TEXT NOT NULL,
    card_edition TEXT NOT NULL REFERENCES glossary_editions(id),
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
