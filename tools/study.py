"""Persistent, bounded learning tasks. Only a deliberate online command can initiate discovery."""
from pathlib import Path
import os, re, sys, time, json, hashlib, sqlite3, subprocess, shutil
from types import SimpleNamespace
from collections import Counter
from discovery import (discover, clean, clip_license, pick_file, materialize, link_ok, LABELS, CAP)
from library import ROOT, split_text, terms
from synthesis import plan, choose, get_rows, snapshot, distill, archive_notes

VERSION='study-3'
def init(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS study_record(
       mission_id INTEGER PRIMARY KEY REFERENCES mission(id) ON DELETE CASCADE,
       state TEXT NOT NULL,updated_at TEXT DEFAULT CURRENT_TIMESTAMP,payload TEXT NOT NULL CHECK(json_valid(payload)));
      CREATE TABLE IF NOT EXISTS web_origin(
       source_id INTEGER PRIMARY KEY REFERENCES source(id) ON DELETE CASCADE, provider TEXT NOT NULL,
       url TEXT NOT NULL, title TEXT NOT NULL, author TEXT NOT NULL, license TEXT NOT NULL);
    """)
    from verification import init as ensure_reviews
    ensure_reviews(db)
def create(db,goal,mode,video,local_ids=None):
    init(db)
    goal=clean(goal,180)
    if not goal:raise ValueError('请填写学习主题')
    if mode=='web' and (re.search(r'://|[\\/]|@|(?:\d[ -]?){9}|sk-[\w-]{10,}',goal,re.I)):
        raise ValueError('请用公开主题词检索，不要填写路径、账号、网址或长数字。')
    st=dict(goal=goal,mode=mode,version=VERSION,video=video,local_ids=local_ids,candidates=[],errors=[],
            started=time.strftime('%Y-%m-%d %H:%M:%S'),sources=[],downloaded=0,queries=[],matches=[])
    with db:
        st['id']=db.execute('INSERT INTO mission(goal,project,config_json) VALUES(?,?,?)',
            (goal,'learning',json.dumps(dict(mode=mode,video=video,cap=CAP,cloud=False)))).lastrowid
        save(db,st,'待处理')
    return st
def save(db,st,state):
    st['state']=state
    with db:
        db.execute('''INSERT INTO study_record(mission_id,state,payload) VALUES(?,?,?)
          ON CONFLICT(mission_id) DO UPDATE SET state=excluded.state,payload=excluded.payload,updated_at=CURRENT_TIMESTAMP''',
            (st['id'],state,json.dumps(st,ensure_ascii=False)))
def load(db,mid):
    init(db)
    row=db.execute('SELECT payload FROM study_record WHERE mission_id=?',(mid,)).fetchone()
    if not row:raise ValueError('未找到该任务')
    return json.loads(row[0])
def fresh(db,st):
    return bool(st.get('summary') and st.get('fingerprint')==snapshot(get_rows(db,st['matches'])))
def history(db):
    init(db)
    for r in db.execute('SELECT payload FROM study_record ORDER BY mission_id DESC LIMIT 30'):
        x=json.loads(r[0]);state=x['state']
        if x.get('summary') and not fresh(db,x):state='证据已变 · 待重新归纳'
        print(f"#{x['id']}  {x['started']}  {state}  {x['goal']}")
def abstract_parts(body):
    rest=body.strip()
    while rest:
        if len(rest)<=355:yield rest;return
        stop=rest.rfind('. ',190,355)
        if stop!=-1:stop+=1
        else:stop=rest.rfind(' ',230,355)
        if stop<=0:stop=350
        yield rest[:stop].strip()
        rest=rest[stop:].strip()
def remember(db,c,access,body=''):
    group=c.get('author') or c['url']
    rev=hashlib.sha256((c['url']+access+body).encode()).hexdigest()
    if access=='excerpt':
        db.execute("UPDATE source SET access='revoked' WHERE canonical_uri=? AND revision!=? AND access='excerpt'",(c['url'],rev))
    db.execute('''INSERT OR IGNORE INTO source(canonical_uri,revision,title,independence_group,access,policy_note)
        VALUES(?,?,?,?,?,?)''',(c['url'],rev,c['title'],group,access,f"{LABELS[c['provider']]} · {c['license']} · {c['author']}"))
    sid=db.execute('SELECT id,access FROM source WHERE canonical_uri=? AND revision=?',(c['url'],rev)).fetchone()
    if sid['access']=='revoked':return None
    if access=='excerpt':
        for j,s in enumerate(abstract_parts(body),1):
            db.execute('''INSERT OR IGNORE INTO segment(source_id,kind,locator,body,terms,extractor,fingerprint)
               VALUES(?,?,?,?,?,?,?)''',(sid['id'],'passage',f'公开摘要 · 第{j}段',s,terms(s),'openalex-abstract',str(j)))
    return sid['id']
def announce(db,st,c,sid):
    if not sid:return
    db.execute('INSERT OR REPLACE INTO candidate(mission_id,source_id,score,reason) VALUES(?,?,?,?)',
               (st['id'],sid,c['score'],c['reason']))
    if c.get('status') in ('已读摘要','已分析视频'):
        db.execute('INSERT OR REPLACE INTO web_origin VALUES (?,?,?,?,?,?)',
                   (sid,c['provider'],c['url'],c['title'],c['author'],c['license']))
        if sid not in st['sources']:st['sources'].append(sid)
def record_candidates(db,st,items):
    papers=0
    with db:
        for c in items:
            body=c.pop('abstract','')
            c['status']='仅线索'
            keep=bool(body and c['match']>=.50 and papers<2 and c['license'] in ('CC BY','CC0'))
            sid=remember(db,c,'excerpt' if keep else 'link',body if keep else '')
            if keep and sid:
                papers+=1;c.update(status='已读摘要',source=sid)
            if not sid:c['status']='来源已撤销'
            announce(db,st,c,sid)
    st['candidates']=items
def select_clip(st):
    choices=[]
    for c in [a for a in st['candidates'] if a['provider']=='archive' and a['license'] and
              a['match']>=.60 and a['status']!='来源已撤销' and not a['key'].startswith('youtube-')][:5]:
        try:
            f=pick_file(c)
            if f:
                c['file']=f
                choices.append(c)
            else:c['status']='无符合限制的 MP4'
        except Exception as e:c['status']='元数据获取失败';st['errors'].append(clean(e,95))
    if not choices:return None
    return min(choices,key=lambda c:(-c['match'],c['file']['size']))
def import_clip(db,st,demo):
    folder=ROOT/'data'/('demo-media' if demo else 'online-media')
    c=next((r for r in st['candidates'] if r.get('selected')),None)
    if not c:
        c=select_clip(st)
        if not c:st['errors'].append('没有找到主题、授权、格式和体积均合适的短片。');return
        c['selected']=True;save(db,st,'待下载')
    if c.get('source') and c.get('status')=='已分析视频':
        return
    if not clip_license(c['license']):raise ValueError('未识别授权，停止下载')
    print(f"获取候选短片 · {c['title']} · {c['file']['size']/1e6:.2f} MB",flush=True)
    cached=(folder/(c['file']['sha1']+'.mp4')).is_file()
    path=materialize(c,folder)
    if not cached:st['downloaded']+=c['file']['size']
    c['status']='待分析';save(db,st,'分析视频')
    prefix=[sys.executable,'-X','utf8',str(ROOT/'learn.py')]+(['--demo'] if demo else [])
    cmd=prefix+['add',str(path),'--vision','--groups','4']
    run=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=680)
    if run.returncode:
        tail=clean(run.stderr or run.stdout,350)
        raise RuntimeError(tail[-200:] or '分析未完成')
    row=db.execute("""SELECT a.source_id FROM active_segment a WHERE a.canonical_uri=? AND a.kind='frames' LIMIT 1""",(path.as_uri(),)).fetchone()
    if not row:raise ValueError('没有获得有效的画面证据')
    sid=row[0]
    c.update(status='已分析视频',source=sid)
    with db:
        db.execute('UPDATE source SET title=?,policy_note=? WHERE id=?',(c['title'],c['url']+' · '+c['license']+' · '+c['author'],sid))
        announce(db,st,c,sid)
    print('视频证据已入库 · 来源',sid)
def execute(db,st,demo=False,redo=False):
    from study_report import render
    print(f"学习任务 #{st['id']} · {st['goal']}",flush=True)
    if fresh(db,st) and not redo:
        print('复用已生成的笔记');return render(db,st,demo)
    st['summary']=None
    try:
        if st['mode']=='web':
            if not st['queries']:
                save(db,st,'制定计划')
                st['queries'],st['focus'],st['planner']=plan(st['goal'])
            if not st['candidates']:
                print('公开检索词 · '+' / '.join(st['queries']),flush=True)
                save(db,st,'联网检索')
                rows,errors=discover(st['queries']);st['errors']=errors
                record_candidates(db,st,rows);save(db,st,'候选已保存')
                print('去重后候选',len(rows),'· 已读摘要',len(st['sources']),flush=True)
            if st['video']:
                try:import_clip(db,st,demo)
                except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as e:
                    st['errors'].append('视频尚未分析 · '+clean(e,180))
                    for x in st['candidates']:
                        if x.get('selected'):x['status']='待重试'
            for clip in [c for c in st['candidates'] if c.get('selected') and c['status']=='已分析视频']:
                try:
                    from visual_evidence import focused
                    path=ROOT/'data'/('demo-media' if demo else 'online-media')/(clip['file']['sha1']+'.mp4')
                    if not path.is_file() or hashlib.sha1(path.read_bytes()).hexdigest()!=clip['file']['sha1']:
                        raise ValueError('原片不存在或内容已变')
                    save(db,st,'按目标复看')
                    focused(db,clip['source'],path,st['goal'])
                    from deep import scan
                    save(db,st,'镜头深读')
                    scan(db,clip['source'])
                except (ValueError,RuntimeError,MemoryError,OSError) as e:st['errors'].append('复看未完成 · '+clean(e,140))
            save(db,st,'筛选证据')
            rows=choose(db,st['goal'],st['sources'])
        else:
            print('本地归纳，未联网',flush=True)
            rows=choose(db,st['goal'],st.get('local_ids'))
        st['matches']=[x['id'] for x in rows]
        if not rows:
            save(db,st,'缺少证据');return render(db,st,demo)
        st['fingerprint']=snapshot(rows)
        save(db,st,'本地归纳')
        print('供归纳的证据',len(rows),flush=True)
        notes=distill(st['goal'],rows,st.get('focus',''))
        st['summary']=archive_notes(db,st['id'],notes,rows)
        alert=any(p['relation']=='疑似冲突' for p in notes.get('checks',[]))
        save(db,st,'视频待重试' if any(c['status']=='待重试' for c in st['candidates']) else ('存在冲突待核' if alert else '草稿完成'))
    except (OSError,ValueError,RuntimeError,MemoryError,KeyError,TypeError,subprocess.SubprocessError) as e:
        st['errors'].append(clean(str(e),180));save(db,st,'可重试')
    return render(db,st,demo)

def cards(db,query):
    init(db)
    hits=0
    q=clean(query,130).casefold()
    from verification import current
    for card in current(db):
        goal=db.execute('SELECT goal FROM mission WHERE id=?',(card['task'],)).fetchone()[0]
        if q not in (goal+' '+card['text']).casefold():continue
        label={'draft':'草稿','contested':'待核对','reviewed':'已复核'}[card['state']]
        print(f"任务 #{card['task']} · {label} · {card['text']}")
        for item in get_rows(db,[r['id'] for r in card['evidence']]):
            print(f"  [{item['id']}] {item['title']} · {item['locator']}")
        hits+=1
        if hits>=20:return
    if not hits:print('未找到匹配的有效笔记。')

def attach(db,mid,lines):
    from discovery import platform_link
    st=load(db,mid)
    if st['mode']!='web':raise ValueError('仅可向联网任务补充候选。')
    known={x['url'] for x in st['candidates']}
    items=[]
    for line in lines.splitlines():
        if not line.strip():continue
        c=platform_link(line)
        if c['url'] not in known:
            items.append(c);known.add(c['url'])
    if len(items)>20 or len(items)+len(st['candidates'])>100:raise ValueError('一次最多补充 20 条，每个任务最多 100 条候选。')
    with db:
        db.execute('BEGIN IMMEDIATE')
        record=db.execute('SELECT payload FROM study_record WHERE mission_id=?',(mid,)).fetchone()
        if not record or json.loads(record[0])!=st:raise ValueError('任务已变化，请刷新后操作。')
        for c in items:announce(db,st,c,remember(db,c,'link'))
        st['candidates'].extend(items)
        save(db,st,st['state'])
    return len(items)
def cached(db,goal,video):
    init(db)
    sql="""SELECT r.payload FROM study_record r JOIN mission m ON m.id=r.mission_id
       WHERE m.goal=? AND r.state IN ('草稿完成','存在冲突待核') AND m.created_at>=datetime('now','-1 day')
       ORDER BY r.mission_id DESC"""
    for record in db.execute(sql,(clean(goal,180),)):
        prev=json.loads(record[0])
        if prev.get('version')!=VERSION or prev['mode']!='web' or prev['video']!=video:continue
        if fresh(db,prev) and (not video or any(c.get('status')=='已分析视频' for c in prev['candidates'])):return prev
    return None
def dispatch(db,args):
    from study_report import render
    if args.action=='history':return history(db)
    if args.action=='cards':return cards(db,args.query)
    if args.action in ('retry','report'):
        st=load(db,args.task)
        if args.action=='report':out=render(db,st,args.demo)
        else:
            st['errors']=[]
            out=execute(db,st,args.demo,redo=True)
    else:
        online=args.action=='study'
        prev=cached(db,args.goal,args.video) if online and not args.refresh else None
        st=prev or create(db,args.goal,'web' if online else 'local',online and args.video,None if online else args.sources)
        out=execute(db,st,args.demo)
    print(f"#{st['id']} · {st['state']} · {out}")
    for e in st['errors'][-3:]:print('提示 ·',e)
    if not st.get('summary') and args.action!='report':print('本次没有生成笔记，已有候选与证据已保留。')




