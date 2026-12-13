"""Local text and timed evidence library. Embeddings are optional."""
import json,os,hashlib,sqlite3,re,unicodedata,time,contextlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def get_rows(db,ids):
 result=[]
 for k in ids:
  row=db.execute('''SELECT a.*,s.title,s.policy_note FROM active_segment a JOIN source s ON a.source_id=s.id WHERE a.id=?''',(k,)).fetchone()
  if row:result.append(dict(row))
 return result

def snapshot(rows):
 return hashlib.sha256(json.dumps([(r['id'],r['body'],r['extractor']) for r in rows],ensure_ascii=False).encode()).hexdigest()

def pieces(t):
 for w in re.findall(r'[\u3400-\u9fff]+|[a-z0-9]+',unicodedata.normalize('NFKC',t).lower()):
  if len(w)>1 and ord(w[0])>=0x3400:
   yield from (w[i:i+2] for i in range(len(w)-1))
  else:yield w
def terms(s):return ' '.join(pieces(s))
def keyword(s):return ' OR '.join('"'+k+'"' for k in list(dict.fromkeys(pieces(s)))[:64]) or '"_"'
def connect(path=None):
 db=sqlite3.connect(path or ROOT/'data/library.db',timeout=15)
 db.execute('pragma journal_mode=wal')
 db.executescript((ROOT/'design/schema.sql').read_text(encoding='utf-8-sig'))
 db.execute("""CREATE TABLE IF NOT EXISTS correction(id INTEGER PRIMARY KEY,
  segment_id INTEGER NOT NULL REFERENCES segment ON DELETE CASCADE,previous_body TEXT NOT NULL,
  previous_extractor TEXT NOT NULL,reason TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
 db.row_factory=sqlite3.Row
 return db
def fingerprint(path):
 with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def split_text(s):
 s=s.strip()
 for start in range(0,len(s),320):
  chunk=s[start:start+360].strip()
  if chunk:yield chunk
  if start+360>=len(s):break
def passages(path):
 if path.suffix.lower()=='.pdf':
  import pypdf
  doc=pypdf.PdfReader(path)
  for i,page in enumerate(doc.pages):
   for j,c in enumerate(split_text(page.extract_text() or '')):yield ('passage',f'第{i+1}页 · {j+1}',None,None,c,'pypdf')
 elif path.suffix.lower()=='.docx':
  import docx
  for i,para in enumerate(docx.Document(path).paragraphs):
   for j,c in enumerate(split_text(para.text)):yield ('passage',f'段落{i+1} · {j+1}',None,None,c,'docx')
 elif path.suffix.lower() in ('.md','.txt','.srt','.vtt'):
  s=path.read_text(encoding='utf-8-sig')
  for i,c in enumerate(split_text(s)):yield ('passage',f'文本块{i+1}',None,None,c,'utf8')
 else:raise ValueError('不支持的文件类型')
def store(db,path,content,digest,config,access='text'):
 key=digest+':'+config
 uri=path.resolve().as_uri()
 old=db.execute('SELECT id,access FROM source WHERE canonical_uri=? AND revision=?',(uri,key)).fetchone()
 if old and old['access']!='revoked':return old['id'],0
 items=list(content)
 if not items:raise ValueError('没有可索引的信息，未写入。')
 with db:
  db.execute("UPDATE source SET access='revoked' WHERE canonical_uri=?",(uri,))
  if old:
   db.execute('UPDATE source SET access=? WHERE id=?',(access,old['id']))
   return old['id'],0
  sid=db.execute("INSERT INTO source(canonical_uri,revision,title,independence_group,access,policy_note) VALUES(?,?,?,?,?,?)",(uri,key,path.name,digest,access,'local-only')).lastrowid
  for i,seg in enumerate(items):
   kind,loc,start,end,body,model=seg
   db.execute('INSERT INTO segment(source_id,kind,locator,start_ms,end_ms,body,terms,extractor,fingerprint) VALUES(?,?,?,?,?,?,?,?,?)',(sid,kind,loc,start,end,body,terms(body),model,str(i)))
 return sid,len(items)
def imported(db,p,digest,config):
 return db.execute("SELECT id FROM source WHERE canonical_uri=? AND revision=? AND access!='revoked'",(p.resolve().as_uri(),digest+':'+config)).fetchone()
REV='qwen3-emb-0.6b-q8-06507c7b'
def vectorize(db,m):
 todo=db.execute('SELECT a.id,a.body FROM active_segment a WHERE NOT EXISTS (SELECT 1 FROM embedding e WHERE e.segment_id=a.id AND e.model_rev=?)',(REV,)).fetchall()
 for i in range(0,len(todo),4):
  batch=todo[i:i+4]
  vectors=m.embed([r['body'][:360] for r in batch])
  with db:
   db.executemany('INSERT OR IGNORE INTO embedding VALUES(?,?,?,?)',[(r['id'],REV,len(v),v.astype('<f4').tobytes()) for r,v in zip(batch,vectors)])
 return len(todo)
def rank_candidates(f,d):
 rr={k:sum(1/(61+lst.index(k)) for lst in (f,d) if k in lst) for k in set(d+f)}
 return sorted(rr,key=lambda i:(bool(d) and i!=d[0],-rr[i],i))
def search(db,query,m=None,limit=6):
 f=[r[0] for r in db.execute('SELECT a.id FROM passage_fts JOIN active_segment a ON a.id=passage_fts.rowid WHERE passage_fts MATCH ? ORDER BY bm25(passage_fts) LIMIT 30',(keyword(query),))]
 d=[]
 if m is not None:
  import numpy as np
  q=m.embed([query[:360]],True)[0]
  cursor=db.execute('SELECT e.segment_id,e.vector_f32 FROM embedding e JOIN active_segment a ON e.segment_id=a.id WHERE e.model_rev=?',(REV,))
  best=[]
  while batch:=cursor.fetchmany(2048):
   scores=np.frombuffer(b''.join(v[1] for v in batch),dtype='<f4').reshape(-1,1024)@q
   best=sorted(best+[(float(s),r[0]) for r,s in zip(batch,scores)],reverse=True)[:30]
  d=[i for score,i in best]
 res=[];seen={}
 for k in rank_candidates(f,d):
  r=db.execute('SELECT s.title,a.canonical_uri,a.locator,a.kind,a.body,a.start_ms,a.end_ms,a.source_id,a.id,a.extractor FROM active_segment a JOIN source s ON s.id=a.source_id WHERE a.id=?',(k,)).fetchone()
  if not r or seen.get(r['source_id'],0)>=2:continue
  seen[r['source_id']]=seen.get(r['source_id'],0)+1;res.append(dict(r))
  if len(res)>=limit:break
 return res



def correct(db,segment_id,body,reason):
 if not body.strip() or not reason.strip():raise ValueError('需要修正内容和依据')
 with db:
  db.execute('BEGIN IMMEDIATE')
  prior=db.execute('SELECT * FROM active_segment WHERE id=?',(segment_id,)).fetchone()
  if prior is None:raise ValueError('编号不存在或已失效')
  if prior['body']==body.strip():return
  db.execute('INSERT INTO correction(segment_id,previous_body,previous_extractor,reason) VALUES(?,?,?,?)',(segment_id,prior['body'],prior['extractor'],reason.strip()))
  db.execute("UPDATE segment SET body=?,terms=?,extractor='reviewed' WHERE id=?",(body.strip(),terms(body),segment_id))
  db.execute('DELETE FROM embedding WHERE segment_id=?',(segment_id,))
  db.execute("UPDATE claim SET state='draft' WHERE state='reviewed' AND id IN (SELECT claim_id FROM evidence WHERE segment_id=?)",(segment_id,))
