-- Track the full timeline even when speech ends well before the end of the file.
CREATE TABLE media_info(
 source_id INTEGER PRIMARY KEY REFERENCES source(id) ON DELETE CASCADE,
 duration_ms INTEGER NOT NULL CHECK(duration_ms>0));
-- Only the final validated summary is published as claims. Progress is private to a mission.
CREATE TABLE chapter_cache(
 mission_id INTEGER NOT NULL REFERENCES mission(id) ON DELETE CASCADE,
 source_id INTEGER NOT NULL REFERENCES source(id) ON DELETE CASCADE,
 start_ms INTEGER NOT NULL, signature TEXT NOT NULL,
 payload TEXT NOT NULL CHECK(json_valid(payload)),
 PRIMARY KEY(mission_id,source_id,start_ms));
CREATE TRIGGER clear_retired_chapters AFTER UPDATE OF access ON source
 WHEN NEW.access='revoked' BEGIN
 DELETE FROM chapter_cache WHERE source_id=NEW.id;
END;
