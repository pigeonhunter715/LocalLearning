-- Preserve v1 data. Later changes go in a new numbered migration.
CREATE TABLE IF NOT EXISTS correction(
 id INTEGER PRIMARY KEY, segment_id INTEGER NOT NULL REFERENCES segment ON DELETE CASCADE,
 previous_body TEXT NOT NULL, previous_extractor TEXT NOT NULL, reason TEXT NOT NULL,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS study_record(
 mission_id INTEGER PRIMARY KEY REFERENCES mission(id) ON DELETE CASCADE,
 state TEXT NOT NULL,updated_at TEXT DEFAULT CURRENT_TIMESTAMP,payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE TABLE IF NOT EXISTS web_origin(
 source_id INTEGER PRIMARY KEY REFERENCES source(id) ON DELETE CASCADE, provider TEXT NOT NULL,
 url TEXT NOT NULL, title TEXT NOT NULL, author TEXT NOT NULL, license TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS card_grant(
 claim_id INTEGER PRIMARY KEY REFERENCES claim ON DELETE CASCADE,
 digest TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS invalidate_grant AFTER UPDATE OF state ON claim
 WHEN NEW.state!='reviewed' BEGIN DELETE FROM card_grant WHERE claim_id=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS invalidate_evidence_grant AFTER UPDATE OF body ON segment BEGIN
 DELETE FROM card_grant WHERE claim_id IN (SELECT claim_id FROM evidence WHERE segment_id=NEW.id);
END;

ALTER TABLE source ADD COLUMN superseded INTEGER NOT NULL DEFAULT 0 CHECK(superseded IN (0,1));
CREATE INDEX correction_segment ON correction(segment_id,id);
CREATE INDEX claim_project ON claim(project);
CREATE TRIGGER revoke_source_grants AFTER UPDATE OF access ON source
 WHEN NEW.access='revoked' BEGIN
 DELETE FROM card_grant WHERE claim_id IN (
  SELECT e.claim_id FROM evidence e JOIN segment s ON s.id=e.segment_id WHERE s.source_id=NEW.id);
END;
DELETE FROM card_grant WHERE claim_id NOT IN (SELECT id FROM grounded_claim);

-- Every attempt is a separate checkpoint. study_record holds the last published result.
CREATE TABLE study_run(
 id INTEGER PRIMARY KEY,mission_id INTEGER NOT NULL REFERENCES mission ON DELETE CASCADE,
 state TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)),
 started_at TEXT DEFAULT CURRENT_TIMESTAMP,updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX run_by_mission ON study_run(mission_id,id DESC);
INSERT INTO study_run(mission_id,state,payload,started_at,updated_at)
 SELECT mission_id,state,payload,updated_at,updated_at FROM study_record;
