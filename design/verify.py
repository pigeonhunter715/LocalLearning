"""Offline design checks. Standard library only. No files written and no network access."""
from pathlib import Path
import sys,sqlite3,json,hashlib,re,subprocess,shutil
base=Path(__file__).resolve().parent
def load(name):return json.loads((base/name).read_text(encoding='utf-8-sig'))
m=load('resources.json')
p=load('defaults.json')
rows=m['default_models']+m['runtime']+m['optional_comparison_only']
assert len(rows)==len(set(r['path'] for r in rows))==12
assert all(r['url'].startswith('https://') and re.fullmatch(r'[0-9a-f]{64}',r['sha256']) for r in rows)
assert sum(r['bytes'] for r in m['default_models'])==m['model_download_bytes']==4953309255
assert sum(r['bytes'] for r in m['runtime'])==m['runner_download_bytes']==769299696
assert all(v in {r['path'] for r in m['default_models']} for v in [p['vlm']['model'],p['vlm']['projector'],p['retrieval']['model']])
print('PASS resource metadata, references, planned download bytes')
db=sqlite3.connect(':memory:')
sql=(base/'schema.sql').read_text(encoding='utf-8-sig')
for _ in range(2):db.executescript(sql)
db.execute("INSERT INTO source(id,canonical_uri,revision,title,independence_group,access,policy_note) VALUES(1,'local:test','rev1','synthetic','one','media','test only')")
db.execute("INSERT INTO segment VALUES(1,1,'frames','t=15,18',15000,18000,'镜头推近','镜头 头推 推近','demo','abc')")
db.execute("INSERT INTO claim VALUES(1,'demo','test','one clip','observation','reviewed',NULL,'test',CURRENT_TIMESTAMP)")
db.execute("INSERT INTO evidence VALUES(1,1,'support')")
query="SELECT start_ms FROM passage_fts f JOIN active_segment a ON a.id=f.rowid WHERE passage_fts MATCH ?"
def hit():return db.execute(query,('推近',)).fetchall()
def count():return db.execute('SELECT count(*) FROM grounded_claim').fetchone()[0]
assert hit()==[(15000,)] and count()==1
db.execute("UPDATE source SET access='revoked'")
assert count()==0 and hit()==[]
db.execute("UPDATE source SET access='media',expires_at='2000-01-01'")
assert count()==0 and hit()==[]
db.execute("UPDATE source SET expires_at=NULL")
db.execute("UPDATE evidence SET stance='conflict'")
assert count()==0
db.execute("UPDATE evidence SET stance='support'")
assert count()==1
db.execute("DELETE FROM source")
assert hit()==[] and count()==0 and db.execute("SELECT state FROM claim").fetchone()==('draft',)
assert db.execute("SELECT rowid FROM passage_fts WHERE passage_fts MATCH '推近'").fetchall()==[]
assert not db.execute("PRAGMA foreign_key_check").fetchall()
print('PASS SQLite',sqlite3.sqlite_version,'FTS5 retrieval, time locator, revocation, expiry, conflict, cascade and de-index')
if shutil.which('ffmpeg') and shutil.which('ffprobe'):
 audio=subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440:duration=1','-ac','1','-ar','16000','-f','s16le','pipe:1'],capture_output=True,check=True,timeout=20).stdout
 assert len(audio)==32000
 print('PASS FFmpeg synthetic audio to 16 kHz mono PCM')
else:print('SKIP FFmpeg CLI')
if len(sys.argv)==2:
 folder=Path(sys.argv[1]).resolve()
 for row in rows[:9]:
  fn=folder/row['path']
  if not fn.is_file() or fn.stat().st_size!=row['bytes']:sys.exit('Missing or wrong length: '+str(fn))
  with fn.open('rb') as fd:
   if hashlib.file_digest(fd,'sha256').hexdigest()!=row['sha256']:sys.exit('Digest mismatch: '+str(fn))
 print('PASS SHA-256 of all nine primary artifacts')
else:print('SKIP weights not supplied. To verify downloads later, pass the artifact root folder.')

