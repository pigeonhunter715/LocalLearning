-- SQLite + FTS5 / v1. On every connection set foreign_keys=ON.
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS mission(
 id INTEGER PRIMARY KEY, goal TEXT NOT NULL, project TEXT NOT NULL, config_json TEXT NOT NULL CHECK(json_valid(config_json)),
 created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS source(
 id INTEGER PRIMARY KEY, canonical_uri TEXT NOT NULL, revision TEXT NOT NULL,
 title TEXT NOT NULL, independence_group TEXT NOT NULL, retrieved_at TEXT DEFAULT CURRENT_TIMESTAMP,
 access TEXT NOT NULL CHECK(access IN ('link','excerpt','text','media','revoked')),
 allow_cloud INTEGER NOT NULL DEFAULT 0 CHECK(allow_cloud IN (0,1)),
 policy_note TEXT NOT NULL, expires_at TEXT, UNIQUE(canonical_uri,revision)
);
CREATE TABLE IF NOT EXISTS candidate(
 mission_id INTEGER NOT NULL REFERENCES mission ON DELETE CASCADE,
 source_id INTEGER NOT NULL REFERENCES source ON DELETE CASCADE,
 score REAL CHECK(score BETWEEN 0 AND 1),reason TEXT NOT NULL, PRIMARY KEY(mission_id,source_id)
);
CREATE TABLE IF NOT EXISTS job(
 id INTEGER PRIMARY KEY, mission_id INTEGER NOT NULL REFERENCES mission ON DELETE CASCADE,
 source_id INTEGER REFERENCES source ON DELETE CASCADE,
 stage TEXT NOT NULL, cache_key TEXT NOT NULL, lease_until TEXT, attempt INTEGER DEFAULT 0,
 state TEXT NOT NULL CHECK(state IN ('pending','running','waiting_resource','blocked','done','failed','cancelled')),
 last_error TEXT, result_path TEXT, UNIQUE(mission_id,stage,cache_key)
);
CREATE TABLE IF NOT EXISTS cost_event(
 id INTEGER PRIMARY KEY, mission_id INTEGER NOT NULL REFERENCES mission ON DELETE CASCADE,
 event_key TEXT UNIQUE NOT NULL, provider TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('reserved','settled','void')),
 units_json TEXT NOT NULL CHECK(json_valid(units_json)),
 micro_cny INTEGER NOT NULL CHECK(micro_cny>=0), created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS segment(
 id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES source ON DELETE CASCADE,
 kind TEXT NOT NULL CHECK(kind IN ('speech','subtitle','frames','ocr','passage','measurement')),
 locator TEXT NOT NULL CHECK(length(locator)>0), start_ms INTEGER, end_ms INTEGER,
 body TEXT NOT NULL, terms TEXT NOT NULL, extractor TEXT NOT NULL, fingerprint TEXT NOT NULL,
 CHECK((start_ms IS NULL AND end_ms IS NULL) OR
 (start_ms IS NOT NULL AND end_ms IS NOT NULL AND start_ms>=0 AND end_ms>start_ms)),
 CHECK(kind NOT IN ('speech','subtitle','frames','measurement') OR start_ms IS NOT NULL),
 UNIQUE(source_id,fingerprint)
);
CREATE INDEX IF NOT EXISTS seg_source ON segment(source_id,start_ms);
CREATE VIRTUAL TABLE IF NOT EXISTS passage_fts USING fts5(terms, content='segment',content_rowid='id');
CREATE TRIGGER IF NOT EXISTS seg_add AFTER INSERT ON segment BEGIN
 INSERT INTO passage_fts(rowid,terms) VALUES(new.id,new.terms);
END;
CREATE TRIGGER IF NOT EXISTS seg_del AFTER DELETE ON segment BEGIN
 INSERT INTO passage_fts(passage_fts,rowid,terms) VALUES('delete',old.id,old.terms);
END;
CREATE TRIGGER IF NOT EXISTS seg_edit AFTER UPDATE OF terms ON segment BEGIN
 INSERT INTO passage_fts(passage_fts,rowid,terms) VALUES('delete',old.id,old.terms);
 INSERT INTO passage_fts(rowid,terms) VALUES(new.id,new.terms);
END;
CREATE TABLE IF NOT EXISTS embedding(
 segment_id INTEGER NOT NULL REFERENCES segment ON DELETE CASCADE,
 model_rev TEXT NOT NULL, dims INTEGER NOT NULL CHECK(dims>0),
 vector_f32 BLOB NOT NULL CHECK(length(vector_f32)=4*dims), PRIMARY KEY(segment_id,model_rev)
);
CREATE TABLE IF NOT EXISTS claim(
 id INTEGER PRIMARY KEY, project TEXT NOT NULL, statement TEXT NOT NULL,
 scope TEXT NOT NULL, claim_type TEXT NOT NULL CHECK(claim_type IN ('observation','opinion','inference','method')),
 state TEXT NOT NULL CHECK(state IN ('draft','reviewed','contested','retired')),
 supersedes INTEGER REFERENCES claim ON DELETE SET NULL, generator TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS evidence(
 claim_id INTEGER NOT NULL REFERENCES claim ON DELETE CASCADE, segment_id INTEGER NOT NULL REFERENCES segment ON DELETE CASCADE,
 stance TEXT NOT NULL CHECK(stance IN ('support','conflict','context')), PRIMARY KEY(claim_id,segment_id)
);
CREATE INDEX IF NOT EXISTS ev_by_segment ON evidence(segment_id);
CREATE TABLE IF NOT EXISTS feedback(
 id INTEGER PRIMARY KEY, claim_id INTEGER NOT NULL REFERENCES claim ON DELETE CASCADE, task_ref TEXT NOT NULL,
 outcome TEXT NOT NULL CHECK(outcome IN ('useful','incorrect','missing_context')), note TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE VIEW IF NOT EXISTS active_segment AS
 SELECT g.*,s.independence_group,s.canonical_uri,s.allow_cloud FROM segment g JOIN source s ON s.id=g.source_id
 WHERE s.access IN ('excerpt','text','media')
 AND (s.expires_at IS NULL OR datetime(s.expires_at)>datetime('now'))
 AND (g.kind NOT IN ('frames','speech','measurement') OR s.access='media');
-- A claim loses visibility if any of its evidence is unavailable, contested or removed.
CREATE TRIGGER IF NOT EXISTS ev_lost BEFORE DELETE ON evidence BEGIN
 UPDATE claim SET state='draft' WHERE id=old.claim_id AND state='reviewed';
END;
CREATE VIEW IF NOT EXISTS grounded_claim AS
 SELECT c.* FROM claim c WHERE c.state='reviewed'
 AND EXISTS (SELECT 1 FROM evidence e JOIN active_segment a ON a.id=e.segment_id
             WHERE e.claim_id=c.id AND e.stance='support')
 AND NOT EXISTS (SELECT 1 FROM evidence e LEFT JOIN active_segment a ON a.id=e.segment_id
                 WHERE e.claim_id=c.id AND (e.stance='conflict' OR a.id IS NULL));
PRAGMA user_version=1;
