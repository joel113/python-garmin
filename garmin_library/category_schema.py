"""Additive category storage; no feature imports or import-time work."""
STARTERS = [
    ('training','Training','purpose',None), ('competition','Competition','purpose',None),
    ('commute','Commute','purpose',None), ('errands','Errands','purpose',None), ('leisure','Leisure','purpose',None),
    ('recovery','Recovery','session',None), ('endurance','Endurance','session',None),
    ('long-run','Long run','session','running'), ('long-ride','Long ride','session','cycling'),
    ('intervals','Intervals','session',None), ('tempo','Tempo','session',None),
    ('hill-repeats','Hill repeats','session',None), ('city-ride','City ride','session','cycling'),
    *[(f'zone-{n}',f'Zone {n}','intensity',None) for n in range(1,6)],
    ('mixed','Mixed','intensity',None),
]


def setup_category_schema(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS categories(
        id TEXT PRIMARY KEY,name TEXT NOT NULL,dimension TEXT NOT NULL CHECK(dimension IN ('purpose','session','intensity')),
        sport TEXT,archived INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 1);
      CREATE TABLE IF NOT EXISTS category_state(
        id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL DEFAULT 1,settings_revision INTEGER NOT NULL DEFAULT 1,learning_dirty INTEGER NOT NULL DEFAULT 0,
        destination_revision INTEGER NOT NULL DEFAULT -1,timezone TEXT NOT NULL DEFAULT 'Europe/Berlin');
      INSERT OR IGNORE INTO category_state(id) VALUES(1);
      CREATE TABLE IF NOT EXISTS category_zone_profiles(
        id TEXT PRIMARY KEY,sport TEXT NOT NULL,effective_date TEXT NOT NULL,
        preferred_source TEXT NOT NULL,heart_rate_json TEXT,power_json TEXT,
        UNIQUE(sport,effective_date));
      CREATE TABLE IF NOT EXISTS activity_categories(
        activity_id TEXT PRIMARY KEY REFERENCES activities(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL DEFAULT 1,labels_json TEXT NOT NULL DEFAULT '[]',
        reviewed_json TEXT NOT NULL DEFAULT '[]',rejections_json TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE TABLE IF NOT EXISTS category_features(
        activity_id TEXT PRIMARY KEY REFERENCES activities(id) ON DELETE CASCADE,
        fingerprint TEXT NOT NULL,features_json TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS category_suggestions(
        activity_id TEXT PRIMARY KEY REFERENCES activities(id) ON DELETE CASCADE,
        suggestions_json TEXT NOT NULL,analysis_json TEXT NOT NULL,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE TABLE IF NOT EXISTS category_jobs(
        activity_id TEXT PRIMARY KEY REFERENCES activities(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL DEFAULT 1,status TEXT NOT NULL DEFAULT 'pending',error TEXT);
      CREATE INDEX IF NOT EXISTS category_jobs_status_idx ON category_jobs(status,activity_id);
      CREATE TRIGGER IF NOT EXISTS category_activity_insert AFTER INSERT ON activities BEGIN
        INSERT INTO category_jobs(activity_id) VALUES(NEW.id)
          ON CONFLICT(activity_id) DO UPDATE SET revision=revision+1,status='pending',error=NULL;
      END;
      CREATE TRIGGER IF NOT EXISTS category_activity_update AFTER UPDATE OF sport,start_time,distance_m,duration_s ON activities BEGIN
        INSERT INTO category_jobs(activity_id) VALUES(NEW.id)
          ON CONFLICT(activity_id) DO UPDATE SET revision=revision+1,status='pending',error=NULL;
      END;
    """)
    # Seed once: archived/renamed starter labels must never be recreated or reset.
    if not db.execute("SELECT 1 FROM app_migrations WHERE name='categories_v1'").fetchone():
        db.execute('BEGIN IMMEDIATE')
        try:
            if not db.execute("SELECT 1 FROM app_migrations WHERE name='categories_v1'").fetchone():
                db.executemany('INSERT OR IGNORE INTO categories(id,name,dimension,sport) VALUES(?,?,?,?)',STARTERS)
                db.execute("INSERT INTO app_migrations VALUES('categories_v1')")
            db.commit()
        except Exception:
            db.rollback()
            raise
