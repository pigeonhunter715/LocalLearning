-- Only assets created below this library's managed directory may expire.
CREATE TABLE managed_file(
 name TEXT PRIMARY KEY, url TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('video','audio')),
 size INTEGER NOT NULL, digest TEXT NOT NULL, source_id INTEGER REFERENCES source(id) ON DELETE SET NULL,
 touched INTEGER NOT NULL, policy TEXT NOT NULL DEFAULT 'normal' CHECK(policy IN ('normal','valuable','keep')),
 state TEXT NOT NULL CHECK(state IN ('pending','ready','released')));
CREATE INDEX managed_source_idx ON managed_file(source_id);
CREATE TABLE retained_clip(
 segment_id INTEGER PRIMARY KEY REFERENCES segment(id) ON DELETE CASCADE,
 name TEXT NOT NULL UNIQUE, mime TEXT NOT NULL, digest TEXT NOT NULL, size INTEGER NOT NULL, poster BLOB);
