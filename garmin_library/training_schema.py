"""Additive training-plan schema; shared persistence has no feature imports."""


def setup_training_schema(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS training_items(
        id TEXT PRIMARY KEY,title TEXT NOT NULL,sport TEXT NOT NULL,
        week_start TEXT NOT NULL,scheduled_date TEXT,position INTEGER NOT NULL DEFAULT 0,
        duration_s REAL,distance_m REAL,ascent_m REAL,notes TEXT NOT NULL DEFAULT '',
        route_id TEXT REFERENCES planned_routes(id) ON DELETE SET NULL,
        manual_completed INTEGER NOT NULL DEFAULT 0,skipped INTEGER NOT NULL DEFAULT 0,
        revision INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE INDEX IF NOT EXISTS training_week_idx ON training_items(week_start,scheduled_date,position,id);
      CREATE INDEX IF NOT EXISTS training_route_idx ON training_items(route_id);
      CREATE TABLE IF NOT EXISTS training_item_categories(
        item_id TEXT NOT NULL REFERENCES training_items(id) ON DELETE CASCADE,
        category_id TEXT NOT NULL REFERENCES categories(id),PRIMARY KEY(item_id,category_id));
      CREATE INDEX IF NOT EXISTS training_category_idx ON training_item_categories(category_id);
      CREATE TABLE IF NOT EXISTS training_activity_links(
        item_id TEXT NOT NULL REFERENCES training_items(id) ON DELETE CASCADE,
        activity_id TEXT NOT NULL UNIQUE REFERENCES activities(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(item_id,activity_id));
      CREATE TABLE IF NOT EXISTS training_candidate_rejections(
        item_id TEXT NOT NULL REFERENCES training_items(id) ON DELETE CASCADE,
        activity_id TEXT NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
        signature TEXT NOT NULL,PRIMARY KEY(item_id,activity_id));
      CREATE INDEX IF NOT EXISTS training_rejection_activity_idx ON training_candidate_rejections(activity_id);
      CREATE TRIGGER IF NOT EXISTS training_route_delete BEFORE DELETE ON planned_routes BEGIN
        UPDATE training_items SET route_id=NULL,revision=revision+1,updated_at=CURRENT_TIMESTAMP
          WHERE route_id=OLD.id;
      END;
    """)
