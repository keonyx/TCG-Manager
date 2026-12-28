PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS schema_version (
  version INTEGER PRIMARY KEY CHECK(version >= 1)
);
INSERT OR IGNORE INTO schema_version VALUES (1);
INSERT OR IGNORE INTO schema_version VALUES (2);
INSERT OR IGNORE INTO schema_version VALUES (3);
INSERT OR IGNORE INTO schema_version VALUES (4);
INSERT OR IGNORE INTO schema_version VALUES (5);
INSERT OR IGNORE INTO schema_version VALUES (6);
INSERT OR IGNORE INTO schema_version VALUES (7);
INSERT OR IGNORE INTO schema_version VALUES (8);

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

-- Preserve the actual source and valuation date of each game when another
-- game's holdings are carried forward into a new snapshot.
CREATE TABLE IF NOT EXISTS import_sources (
  import_id INTEGER PRIMARY KEY REFERENCES imports(id),
  source TEXT NOT NULL,
  game_scope TEXT REFERENCES games(code)
);

CREATE TABLE IF NOT EXISTS import_game_origins (
  import_id INTEGER NOT NULL REFERENCES imports(id),
  game TEXT NOT NULL REFERENCES games(code),
  origin_import_id INTEGER NOT NULL REFERENCES imports(id),
  PRIMARY KEY(import_id, game)
);

CREATE TABLE IF NOT EXISTS import_folder_scopes (
  import_id INTEGER PRIMARY KEY REFERENCES imports(id),
  location_id INTEGER NOT NULL REFERENCES locations(id)
);

CREATE TABLE IF NOT EXISTS import_additions (
  import_id INTEGER PRIMARY KEY REFERENCES imports(id),
  mode TEXT NOT NULL CHECK(mode IN ('missing', 'all')),
  binder_name TEXT NOT NULL DEFAULT '',
  skipped_quantity INTEGER NOT NULL CHECK(skipped_quantity >= 0),
  added_quantity INTEGER NOT NULL CHECK(added_quantity >= 0)
);

CREATE TABLE IF NOT EXISTS import_location_origins (
  import_id INTEGER NOT NULL REFERENCES imports(id),
  location_id INTEGER NOT NULL REFERENCES locations(id),
  origin_import_id INTEGER NOT NULL REFERENCES imports(id),
  PRIMARY KEY(import_id, location_id)
);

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

-- Operaciones comerciales locales. Las instantáneas de Sorted conservan su historial.
CREATE TABLE IF NOT EXISTS commerce_operations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL UNIQUE,
  request_fingerprint TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('sale', 'trade')),
  created_at TEXT NOT NULL,
  party TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  currency TEXT NOT NULL CHECK(currency IN ('USD','CLP','EUR')),
  cash_minor INTEGER NOT NULL,
  reconciled_import_id INTEGER REFERENCES imports(id),
  voided_at TEXT,
  CHECK(kind <> 'sale' OR cash_minor > 0),
  CHECK(reconciled_import_id IS NULL OR voided_at IS NULL)
);

CREATE TABLE IF NOT EXISTS commerce_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  operation_id INTEGER NOT NULL REFERENCES commerce_operations(id),
  direction TEXT NOT NULL CHECK(direction IN ('out','in')),
  printing_id INTEGER NOT NULL REFERENCES printings(id),
  source_location_id INTEGER NOT NULL REFERENCES locations(id),
  source_board TEXT NOT NULL DEFAULT '',
  condition TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  unit_value_minor INTEGER CHECK(unit_value_minor >= 0),
  location_name TEXT NOT NULL,
  move_target_list_id INTEGER REFERENCES local_lists(id),
  move_target_location_id INTEGER REFERENCES locations(id),
  move_target_board TEXT NOT NULL DEFAULT '',
  CHECK(move_target_list_id IS NULL OR move_target_location_id IS NULL)
);
CREATE INDEX IF NOT EXISTS commerce_lines_operation ON commerce_lines(operation_id);

-- Los objetivos de construcción persisten aun cuando falten copias físicas.
CREATE TABLE IF NOT EXISTS deck_plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  game TEXT NOT NULL REFERENCES games(code),
  format TEXT NOT NULL,
  source TEXT NOT NULL CHECK(source IN ('local','published')),
  source_url TEXT NOT NULL DEFAULT '',
  lines_json TEXT NOT NULL,
  notes_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  target_list_id INTEGER UNIQUE REFERENCES local_lists(id)
);

CREATE TABLE IF NOT EXISTS price_updates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  printing_id INTEGER NOT NULL REFERENCES printings(id),
  source TEXT NOT NULL CHECK(source IN ('manual','scryfall','tcgcsv','sorted')),
  amount_minor INTEGER CHECK(amount_minor > 0 AND amount_minor <= 1000000000000),
  currency TEXT CHECK(currency IN ('USD','EUR','CLP')),
  observed_at TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  source_url TEXT,
  CHECK((source='sorted' AND amount_minor IS NULL AND currency IS NULL)
     OR (source<>'sorted' AND amount_minor IS NOT NULL AND currency IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS price_updates_printing ON price_updates(printing_id, id);

CREATE TABLE IF NOT EXISTS price_sync_issues (
  printing_id INTEGER PRIMARY KEY REFERENCES printings(id),
  provider TEXT NOT NULL CHECK(provider IN ('scryfall','tcgcsv')),
  reason TEXT NOT NULL,
  checked_at TEXT NOT NULL
);

CREATE VIEW IF NOT EXISTS current_price_updates AS
  SELECT p.* FROM price_updates p
  WHERE p.id=(SELECT MAX(x.id) FROM price_updates x WHERE x.printing_id=p.printing_id);

CREATE VIEW IF NOT EXISTS commerce_adjustments AS
 SELECT l.source_location_id, l.printing_id, l.source_board, l.condition,
        SUM(CASE l.direction WHEN 'in' THEN l.quantity ELSE -l.quantity END) AS delta
 FROM commerce_lines l JOIN commerce_operations o ON o.id=l.operation_id
 WHERE o.reconciled_import_id IS NULL AND o.voided_at IS NULL
 GROUP BY l.source_location_id, l.printing_id, l.source_board, l.condition;

CREATE VIEW IF NOT EXISTS latest_import AS
  SELECT * FROM imports WHERE id = (SELECT MAX(id) FROM imports);

DROP VIEW IF EXISTS inventory;
CREATE VIEW inventory AS
  WITH stock AS (
    SELECT h.import_id, h.location_id, h.printing_id, h.board, h.condition,
           h.quantity + COALESCE(a.delta, 0) AS quantity,
           h.market_price_minor, h.market_status
    FROM holdings h JOIN latest_import i ON i.id=h.import_id
    LEFT JOIN commerce_adjustments a ON a.source_location_id=h.location_id AND a.printing_id=h.printing_id
      AND a.source_board=h.board AND a.condition=h.condition
    UNION ALL
    SELECT i.id, a.source_location_id, a.printing_id, a.source_board, a.condition,
           a.delta, NULL, 'unpriced'
    FROM commerce_adjustments a CROSS JOIN latest_import i
    WHERE a.delta > 0 AND NOT EXISTS(
      SELECT 1 FROM holdings h WHERE h.import_id=i.id AND h.location_id=a.source_location_id
      AND h.printing_id=a.printing_id AND h.board=a.source_board AND h.condition=a.condition
    )
  ), valuation AS (
    SELECT h.*, original.currency AS imported_currency, original.imported_at,
           COALESCE(src.source,'sorted') AS import_source,
           CASE WHEN u.source IS NOT NULL AND u.source<>'sorted' THEN u.amount_minor ELSE h.market_price_minor END AS effective_price,
           CASE WHEN u.source IS NOT NULL AND u.source<>'sorted' THEN 'known' ELSE h.market_status END AS effective_status,
           CASE WHEN u.source IS NOT NULL AND u.source<>'sorted' THEN u.currency ELSE original.currency END AS effective_currency,
           CASE WHEN u.source IS NOT NULL AND u.source<>'sorted' THEN u.source ELSE COALESCE(src.source,'sorted') END AS price_source,
           CASE WHEN u.source IS NOT NULL AND u.source<>'sorted' THEN u.observed_at ELSE original.imported_at END AS price_updated_at,
           u.source_url
    FROM stock h JOIN locations l ON l.id=h.location_id
    LEFT JOIN import_game_origins origin ON origin.import_id=h.import_id AND origin.game=l.game
    LEFT JOIN import_location_origins lo ON lo.import_id=h.import_id AND lo.location_id=h.location_id
    JOIN imports original ON original.id=COALESCE(lo.origin_import_id,origin.origin_import_id,h.import_id)
    LEFT JOIN import_sources src ON src.import_id=original.id
    LEFT JOIN current_price_updates u ON u.printing_id=h.printing_id
  )
  SELECT h.import_id, l.game, l.list_type, l.name AS location,
         l.parent_type, l.parent_name, l.format, l.status,
         c.name AS card_name, p.set_code, p.set_name,
         p.collector_number, p.rarity, p.finish, p.language,
         h.condition, h.board, h.quantity, p.id AS printing_id,
         h.effective_price AS market_price_minor, h.effective_status AS market_status, h.effective_currency AS currency,
         EXISTS(
           SELECT 1 FROM review_notes n
           WHERE n.game = l.game AND n.card_name = c.name AND n.status = 'open'
         ) AS review_required,
         CASE
           WHEN h.effective_price IS NOT NULL AND NOT EXISTS(
             SELECT 1 FROM review_notes n
             WHERE n.game = l.game AND n.card_name = c.name AND n.status = 'open'
           ) THEN h.effective_price * h.quantity
         END AS market_total_minor,
         h.market_price_minor AS imported_market_price_minor, h.market_status AS imported_market_status,
         h.imported_currency, h.import_source, h.price_source, h.price_updated_at, h.source_url AS price_source_url,
         issue.reason AS price_issue, issue.checked_at AS price_issue_at
  FROM valuation h
  JOIN locations l ON l.id = h.location_id
  JOIN printings p ON p.id = h.printing_id
  JOIN cards c ON c.id = p.card_id
  LEFT JOIN price_sync_issues issue ON issue.printing_id=p.id
  WHERE h.quantity > 0;

CREATE VIEW IF NOT EXISTS decks AS
  SELECT DISTINCT game, location AS deck_name, parent_type, parent_name, format
  FROM inventory WHERE list_type = 'Deck';

CREATE VIEW IF NOT EXISTS deck_cards AS
  SELECT * FROM inventory WHERE list_type = 'Deck';

CREATE VIEW IF NOT EXISTS available_cards AS
  SELECT * FROM inventory WHERE status = 'available';

DROP VIEW IF EXISTS price_history;
CREATE VIEW price_history AS
  SELECT h.import_id, i.imported_at, p.id AS printing_id, c.name AS card_name,
         p.game, p.set_code, p.collector_number, p.finish, p.language,
         h.condition, h.quantity, h.market_price_minor, h.market_status,
         i.currency, l.name AS location, COALESCE(src.source,'sorted') AS import_source
  FROM holdings h
  JOIN imports i ON i.id = h.import_id
  JOIN printings p ON p.id = h.printing_id
  JOIN cards c ON c.id = p.card_id
  JOIN locations l ON l.id = h.location_id
  LEFT JOIN import_game_origins origin ON origin.import_id=h.import_id AND origin.game=l.game
  LEFT JOIN import_location_origins lo ON lo.import_id=h.import_id AND lo.location_id=h.location_id
  LEFT JOIN import_sources src ON src.import_id=i.id
  WHERE COALESCE(lo.origin_import_id,origin.origin_import_id,i.id)=i.id;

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

