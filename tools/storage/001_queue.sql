CREATE TABLE IF NOT EXISTS work(
 id INTEGER PRIMARY KEY, scope TEXT, label TEXT, spec TEXT, state TEXT, detail TEXT DEFAULT '',
 task INTEGER, source INTEGER, created TEXT DEFAULT (datetime('now','localtime')));
CREATE INDEX work_by_state ON work(state,id);
CREATE INDEX work_by_scope ON work(scope,id);
