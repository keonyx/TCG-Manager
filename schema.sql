PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS schema_version (
  version INTEGER PRIMARY KEY CHECK(version >= 1)
);
INSERT OR IGNORE INTO schema_version VALUES (1);
INSERT OR IGNORE INTO schema_version VALUES (2);
INSERT OR IGNORE INTO schema_version VALUES (3);

CREATE TABLE IF NOT EXISTS games (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL
);
INSERT OR IGNORE INTO games VALUES
  ('mtg', 'Magic: The Gathering'),
  ('gun', 'Gundam Card Game');

CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY,
  game TEXT NOT NULL REFERENCES games(code),
  name_key TEXT NOT NULL,
  name TEXT NOT NULL,
  UNIQUE(game, name_key)
);

CREATE TABLE IF NOT EXISTS printings (
  id INTEGER PRIMARY KEY,
  card_id INTEGER NOT NULL REFERENCES cards(id),
  game TEXT NOT NULL REFERENCES games(code),
  set_code TEXT NOT NULL,
  set_name TEXT NOT NULL,
  collector_number TEXT NOT NULL,
  finish TEXT NOT NULL,
  finish_key TEXT NOT NULL,
  language TEXT NOT NULL,
  rarity TEXT NOT NULL,
  UNIQUE(game, set_code, collector_number, finish_key, language)
);

CREATE TABLE IF NOT EXISTS external_ids (
  printing_id INTEGER NOT NULL REFERENCES printings(id),
  provider TEXT NOT NULL,
  external_id TEXT NOT NULL,
  PRIMARY KEY(printing_id, provider)
);

CREATE TABLE IF NOT EXISTS catalog_metadata (
  printing_id INTEGER NOT NULL REFERENCES printings(id),
  provider TEXT NOT NULL,
  external_id TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  canonical_url TEXT,
  image_url TEXT,
  card_type TEXT,
  color_identity TEXT,
  rules_text TEXT,
  attributes_json TEXT NOT NULL,
  PRIMARY KEY(printing_id, provider)
);

CREATE TABLE IF NOT EXISTS catalog_sync_issues (
  printing_id INTEGER NOT NULL REFERENCES printings(id),
  provider TEXT NOT NULL,
  reason TEXT NOT NULL,
  observed_at TEXT NOT NULL,
  PRIMARY KEY(printing_id, provider)
);

CREATE TABLE IF NOT EXISTS catalog_sync_runs (
  id INTEGER PRIMARY KEY,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  requested_game TEXT,
  matched INTEGER NOT NULL DEFAULT 0,
  unmatched INTEGER NOT NULL DEFAULT 0,
  errors INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS locations (
  id INTEGER PRIMARY KEY,
  game TEXT NOT NULL REFERENCES games(code),
  list_type TEXT NOT NULL CHECK(list_type IN ('Folder', 'Deck')),
  name TEXT NOT NULL,
  parent_type TEXT NOT NULL DEFAULT '',
  parent_name TEXT NOT NULL DEFAULT '',
  format TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK(status IN ('deck', 'available', 'collection')),
  UNIQUE(game, list_type, name, parent_type, parent_name, format)
);

CREATE TABLE IF NOT EXISTS imports (
  id INTEGER PRIMARY KEY,
  imported_at TEXT NOT NULL,
  filename TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  currency TEXT,
  source_rows INTEGER NOT NULL,
  total_quantity INTEGER NOT NULL,
  consolidated_rows INTEGER NOT NULL,
  warning_count INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS imports_hash ON imports(sha256);

CREATE TABLE IF NOT EXISTS source_rows (
  import_id INTEGER NOT NULL REFERENCES imports(id),
  row_number INTEGER NOT NULL,
  raw_json TEXT NOT NULL,
  PRIMARY KEY(import_id, row_number)
);

CREATE TABLE IF NOT EXISTS holdings (
  import_id INTEGER NOT NULL REFERENCES imports(id),
  location_id INTEGER NOT NULL REFERENCES locations(id),
  printing_id INTEGER NOT NULL REFERENCES printings(id),
  board TEXT NOT NULL DEFAULT '',
  condition TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  market_price_minor INTEGER CHECK(market_price_minor > 0),
  market_status TEXT NOT NULL CHECK(market_status IN ('known', 'unpriced', 'conflict')),
  PRIMARY KEY(import_id, location_id, printing_id, board, condition)
);
CREATE INDEX IF NOT EXISTS holdings_printing ON holdings(printing_id, import_id);

CREATE TABLE IF NOT EXISTS import_warnings (
  import_id INTEGER NOT NULL REFERENCES imports(id),
  code TEXT NOT NULL,
  detail TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_notes (
  id INTEGER PRIMARY KEY,
  game TEXT NOT NULL REFERENCES games(code),
  card_name TEXT NOT NULL,
  note TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'resolved'))
);

-- Organización local sobre el inventario físico de la última instantánea.
CREATE TABLE IF NOT EXISTS local_lists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game TEXT NOT NULL REFERENCES games(code),
  kind TEXT NOT NULL CHECK(kind IN ('Folder', 'Deck')),
  name TEXT NOT NULL,
  name_key TEXT NOT NULL,
  format TEXT NOT NULL DEFAULT '',
  UNIQUE(game, kind, name_key)
);

CREATE TABLE IF NOT EXISTS local_moves (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_location_id INTEGER NOT NULL REFERENCES locations(id),
  printing_id INTEGER NOT NULL REFERENCES printings(id),
  source_board TEXT NOT NULL,
  condition TEXT NOT NULL,
  target_list_id INTEGER REFERENCES local_lists(id),
  target_location_id INTEGER REFERENCES locations(id),
  target_board TEXT NOT NULL DEFAULT '',
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  CHECK((target_list_id IS NULL) <> (target_location_id IS NULL))
);
CREATE INDEX IF NOT EXISTS local_moves_source
  ON local_moves(source_location_id, printing_id, source_board, condition);

CREATE VIEW IF NOT EXISTS latest_import AS
  SELECT * FROM imports WHERE id = (SELECT MAX(id) FROM imports);

CREATE VIEW IF NOT EXISTS inventory AS
  SELECT h.import_id, l.game, l.list_type, l.name AS location,
         l.parent_type, l.parent_name, l.format, l.status,
         c.name AS card_name, p.set_code, p.set_name,
         p.collector_number, p.rarity, p.finish, p.language,
         h.condition, h.board, h.quantity, p.id AS printing_id,
         h.market_price_minor, h.market_status, i.currency,
         EXISTS(
           SELECT 1 FROM review_notes n
           WHERE n.game = l.game AND n.card_name = c.name AND n.status = 'open'
         ) AS review_required,
         CASE
           WHEN h.market_price_minor IS NOT NULL AND NOT EXISTS(
             SELECT 1 FROM review_notes n
             WHERE n.game = l.game AND n.card_name = c.name AND n.status = 'open'
           ) THEN h.market_price_minor * h.quantity
         END AS market_total_minor
  FROM holdings h
  JOIN latest_import i ON i.id = h.import_id
  JOIN locations l ON l.id = h.location_id
  JOIN printings p ON p.id = h.printing_id
  JOIN cards c ON c.id = p.card_id;

CREATE VIEW IF NOT EXISTS decks AS
  SELECT DISTINCT game, location AS deck_name, parent_type, parent_name, format
  FROM inventory WHERE list_type = 'Deck';

CREATE VIEW IF NOT EXISTS deck_cards AS
  SELECT * FROM inventory WHERE list_type = 'Deck';

CREATE VIEW IF NOT EXISTS available_cards AS
  SELECT * FROM inventory WHERE status = 'available';

CREATE VIEW IF NOT EXISTS price_history AS
  SELECT h.import_id, i.imported_at, p.id AS printing_id, c.name AS card_name,
         p.game, p.set_code, p.collector_number, p.finish, p.language,
         h.condition, h.quantity, h.market_price_minor, h.market_status,
         i.currency, l.name AS location
  FROM holdings h
  JOIN imports i ON i.id = h.import_id
  JOIN printings p ON p.id = h.printing_id
  JOIN cards c ON c.id = p.card_id
  JOIN locations l ON l.id = h.location_id;

DROP VIEW IF EXISTS enriched_inventory;
CREATE VIEW enriched_inventory AS
  SELECT i.*,
         m.provider AS catalog_provider,
         m.external_id AS catalog_external_id,
         m.canonical_url, m.image_url, m.card_type,
         m.color_identity, m.rules_text, m.fetched_at AS catalog_fetched_at,
         CASE WHEN s.printing_id IS NOT NULL THEN 'pending'
              WHEN m.printing_id IS NOT NULL THEN 'matched'
              ELSE 'unsynced' END AS catalog_status,
         s.reason AS catalog_issue
  FROM inventory i
  LEFT JOIN catalog_metadata m ON m.printing_id = i.printing_id
    AND m.provider = CASE i.game WHEN 'mtg' THEN 'scryfall' ELSE 'deckodex' END
  LEFT JOIN catalog_sync_issues s ON s.printing_id = i.printing_id
    AND s.provider = CASE i.game WHEN 'mtg' THEN 'scryfall' ELSE 'deckodex' END;

COMMIT;

