"""Bounded public search. No cookies, no API keys and no retrieval of candidate URLs."""
import hashlib, html, http.client, ipaddress, json, os, re, shutil, subprocess, time, unicodedata
import urllib.request as request
from urllib.parse import quote, urlencode, urlsplit
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HOSTS = {'archive.org', 'api.openalex.org', 'sepiasearch.org','api.dailymotion.com'}
CAP = 24_000_000
TTL = 86400
LABELS = {'archive':'Internet Archive','peer':'PeerTube','paper':'OpenAlex','daily':'Dailymotion',
          'bili':'哔哩哔哩','youtube':'YouTube'}
def permitted(url):
    try:
        u=urlsplit(url)
        return (u.scheme=='https' and not u.username and not u.password and u.port in (443,None)
                and (u.hostname in HOSTS or bool(re.fullmatch(r'[a-z0-9.-]+\.archive\.org',u.hostname or '')))
                and not re.search(r'[\s\\@\x00-\x1f]',u.netloc))
    except ValueError:return False

def link_ok(url):
    try:
        u=urlsplit(url);h=u.hostname or ''
        if (u.scheme!='https' or u.username or u.password or u.port not in (443,None)
                or not re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,}',h) or h.endswith(('.local','.internal','.localhost'))
                or re.search(r'[\s\\\x00-\x1f]',url)):return False
        return True
    except (TypeError, ValueError):return False

class SecureRedirect(request.HTTPRedirectHandler):
    max_redirections=4
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not permitted(newurl):raise ValueError('重定向超出检索接口范围')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def fetch(url,limit,seconds=24):
    if not permitted(url):raise ValueError('仅可访问指定检索接口')
    headers={'User-Agent':'LocalLearningDesktop/0.2 (personal study; Windows)','Accept-Encoding':'identity'}
    deadline=time.monotonic()+seconds
    with request.build_opener(SecureRedirect()).open(request.Request(url,headers=headers),timeout=min(seconds,18)) as r:
        if r.status!=200 or not permitted(r.url):raise ValueError('响应不可用')
        if int(r.headers.get('Content-Length',0))>limit:raise ValueError('资源超限')
        buf=bytearray()
        while True:
            if time.monotonic()>deadline:raise TimeoutError('获取超时')
            b=r.read(min(65536,limit+1-len(buf)))
            if not b:break
            buf.extend(b)
            if len(buf)>limit:raise ValueError('资源超限')
        return bytes(buf)

def api(base,params=None):
    url=base+('?'+urlencode(params,doseq=True) if params else '')
    return json.loads(fetch(url,4_000_000))

def clean(x,n=180):
    if isinstance(x,list):x=', '.join(map(str,x))
    s=unicodedata.normalize('NFKC',html.unescape(str(x or '')))
    return re.sub(r'\s+',' ',re.sub(r'<[^>]*>|[\x00-\x1f\u202a-\u202e\u2066-\u2069]',' ',s)).strip()[:n]

def clip_license(s):
    if not isinstance(s,str):return ''
    if re.fullmatch(r'https?://creativecommons\.org/(?:publicdomain/(?:zero|mark)/1\.0|licenses/by/(?:2\.0|2\.5|3\.0|4\.0))/?',s):
        return s.replace('http://','https://')
    return ''

def ident(s):return bool(re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]{0,150}',str(s or '')))
def known_abstract(d):
    inv=d.get('abstract_inverted_index') or {}
    if not isinstance(inv,dict):return ''
    tokens=sorted((pos,word) for word,positions in inv.items() for pos in positions if isinstance(pos,int) and 0<=pos<500)
    return clean(' '.join(w for i,w in tokens),2400)

def archive(q):
    words=[w for w in re.findall(r'[\w]+',q) if w.casefold() not in ('and','of','for','in','the','how','a','to','with','video')][:5]
    if not words:return []
    expr='title:('+' AND '.join('"'+x+'"' for x in words)+') AND mediatype:movies AND licenseurl:*'
    params={'q':expr,'fl[]':['title','licenseurl','creator','identifier','description','item_size'],'rows':22,'output':'json'}
    docs=api('https://archive.org/advancedsearch.php',params)['response']['docs']
    out=[]
    for row in docs:
        iid=row.get('identifier')
        if not ident(iid):continue
        out.append(dict(provider='archive',key=iid,title=clean(row.get('title')),url='https://archive.org/details/'+iid,
            author=clean(row.get('creator')),license=clip_license(row.get('licenseurl')),size=int(row.get('item_size') or 0)))
    return out

def peer(q):
    data=api('https://sepiasearch.org/api/v1/search/videos',dict(search=q,count=8,nsfw='false'))
    return [dict(provider='peer',key=clean(v.get('uuid')),title=clean(v.get('name')),url=v['url'],
                 author=clean((v.get('account') or {}).get('displayName')),license='')
            for v in data.get('data',[]) if not v.get('nsfw') and link_ok(v.get('url',''))]

def paper(q):
    data=api('https://api.openalex.org/works',{'search':q,'per_page':8,'filter':'is_oa:true,has_abstract:true,is_retracted:false',
              'select':'id,title,doi,primary_location,abstract_inverted_index,authorships,publication_year'})
    result=[]
    for d in data.get('results',[]):
        loc=d.get('primary_location') or {}
        lic={'cc-by':'CC BY','cc0':'CC0'}.get(loc.get('license'),'')
        url=d.get('doi') or d.get('id')
        if not link_ok(url):continue
        authors=d.get('authorships') or []
        author=clean((authors[0].get('author') or {}).get('display_name')) if authors else ''
        abstract=known_abstract(d) if lic else ''
        result.append(dict(provider='paper',key=d.get('id'),title=clean(d.get('title')),url=url,author=author,
                           license=lic,year=d.get('publication_year'),abstract=abstract))
    return result

def tokens(q):
    return set(w.casefold() for w in re.findall('[a-zA-Z0-9]{2,}|[\u4e00-\u9fff]',q) if w.lower() not in {'the','and','for','of','with','how','video','to'})

def rank(rows,queries):
    unique={};seen=set()
    for c in rows:
        if not c.get('title') or not link_ok(c['url']):continue
        words=tokens(c['title'])
        relevance=max((len(words & tokens(q))/max(1,len(tokens(q))) for q in queries),default=0)
        usable=bool(c.get('abstract') or (c['provider']=='archive' and c['license']))
        small=0<int(c.get('size',0))<=CAP
        c['score']=round(.62*relevance+.22*usable+.08*small+.08*bool(c.get('author')),3)
        c['reason']=f'标题词重合 {round(relevance*100)}% · '+('可选摘要' if c.get('abstract') else '可检查视频' if usable else '仅线索')
        c['match']=round(relevance,3)
        if c['url'] not in unique or unique[c['url']]['score']<c['score']:unique[c['url']]=c
    out=[]
    for c in sorted(unique.values(),key=lambda r:(-r['score'],r.get('size',0),r['url'])):
        title=re.sub(r'\W','',c['title'].casefold())
        if not title or title in seen:continue
        seen.add(title);out.append(c)
    return out[:60]

def daily(q):
    data=api('https://api.dailymotion.com/videos',dict(search=q,limit=8,fields='id,title,owner.screenname,duration'))
    return [dict(provider='daily',key=v['id'],title=clean(v.get('title')),author=clean(v.get('owner.screenname')),
                 url='https://www.dailymotion.com/video/'+v['id'],license='')
            for v in data.get('list',[]) if re.fullmatch('[A-Za-z0-9]{3,20}',str(v.get('id') or ''))]

def youtube(q):
    # Opt-in official API. The credential does not enter the URL, task or diagnostics.
    class NoRedirect(request.HTTPRedirectHandler):
        def redirect_request(self,*args):raise ValueError('跳过重定向')
    url='https://www.googleapis.com/youtube/v3/search?'+urlencode(dict(part='snippet',type='video',q=q,maxResults=8,safeSearch='strict'))
    req=request.Request(url,headers={'X-Goog-Api-Key':os.environ['YOUTUBE_API_KEY']})
    try:
        with request.build_opener(NoRedirect()).open(req,timeout=12) as res:
            data=json.loads(res.read(800000))
    except Exception:raise ValueError('搜索未成功，请检查接口可用性与配额。') from None
    out=[]
    for v in data.get('items',[]):
        key=v.get('id',{}).get('videoId','')
        if not re.fullmatch('[A-Za-z0-9_-]{11}',key):continue
        sn=v['snippet']
        out.append(dict(provider='youtube',key=key,title=clean(sn.get('title')),author=clean(sn.get('channelTitle')),
                        url='https://www.youtube.com/watch?v='+key,license=''))
    return out

def platform_link(line):
    from urllib.parse import parse_qs
    found=re.search(r'https://[^\s]+',line)
    if not found or not link_ok(found[0]):raise ValueError('请按行粘贴 B 站 BV 或 YouTube 视频完整链接，可附标题。')
    u=urlsplit(found[0]);h=u.hostname
    name=clean(line[:found.start()]+' '+line[found.end():])
    if h in ('www.bilibili.com','bilibili.com','m.bilibili.com') and re.fullmatch('/video/BV[A-Za-z0-9]{10}/?',u.path):
        code=u.path.split('/')[2];kind='bili';url='https://www.bilibili.com/video/'+code
    else:
        if h=='youtu.be':code=u.path[1:]
        elif h in ('youtube.com','www.youtube.com','m.youtube.com'):
            code=parse_qs(u.query).get('v',[''])[0] if u.path=='/watch' else u.path[8:] if u.path.startswith('/shorts/') else ''
        else:code=''
        if not re.fullmatch('[A-Za-z0-9_-]{11}',code):raise ValueError('只接受 B 站 BV 或 YouTube 视频的完整链接。')
        kind='youtube';url='https://www.youtube.com/watch?v='+code
    return dict(provider=kind,key=code,url=url,title=name or LABELS[kind]+' · '+code,author='',license='',
                reason='手动或 AI 提供的候选，未读取视频内容',score=0,match=0,status='仅线索')

def shortcuts(queries):
    if not queries:return []
    en=next((q for q in queries if re.search('[a-zA-Z]',q)),queries[0])
    return [('哔哩哔哩','https://search.bilibili.com/all?'+urlencode(dict(keyword=queries[0]))),
            ('YouTube','https://www.youtube.com/results?'+urlencode(dict(search_query=en)))]

def discover(queries):
    providers={'archive':archive,'paper':paper,'peer':peer}
    providers['daily']=daily
    if os.environ.get('YOUTUBE_API_KEY'):providers['youtube']=youtube
    items=[];errors=[]
    def per_provider(name,func):
        out=[];problems=[]
        search_terms=queries[:3]
        if name in ('daily','youtube'):search_terms=[next((q for q in queries if re.search('[a-zA-Z]',q)),queries[0])]
        for q in search_terms:
            try:out.extend(func(q))
            except Exception as e:problems.append(LABELS[name]+' · '+clean(str(e),110))
            if problems and any(x in problems[-1] for x in ('429','403')):break
        return out,problems
    with ThreadPoolExecutor(max_workers=3) as pool:
        for f in as_completed([pool.submit(per_provider,n,p) for n,p in providers.items()]):
            a,b=f.result();items.extend(a);errors.extend(b)
    return rank(items,queries),errors

def seconds(v):
    try:
        parts=str(v).split(':')
        return sum(float(p)*(60**i) for i,p in enumerate(reversed(parts)))
    except (TypeError,ValueError):return 0

def pick_file(c):
    if c['provider']!='archive' or not ident(c['key']) or not clip_license(c['license']):return None
    obj=api('https://archive.org/metadata/'+c['key'])
    md=obj.get('metadata') or {}
    if (md.get('identifier')!=c['key'] or md.get('mediatype')!='movies' or md.get('access-restricted-item')
        or clip_license(md.get('licenseurl'))!=c['license'] or obj.get('is_dark')):return None
    options=[]
    for f in obj.get('files',[]):
        name=f.get('name','')
        if (not re.fullmatch(r'[\w .()\-]{1,220}\.mp4',name,re.I) or f.get('private')
            or not str(f.get('size','')).isdigit() or not 1000<int(f['size'])<=CAP
            or not 2<=seconds(f.get('length'))<=180 or not re.fullmatch('[0-9a-f]{40}',f.get('sha1',''))):continue
        options.append(dict(name=name,size=int(f['size']),duration=seconds(f['length']),sha1=f['sha1']))
    return min(options,key=lambda a:a['size']) if options else None

def materialize(c,folder):
    f=c['file']
    if (not ident(c['key']) or not clip_license(c['license']) or not re.fullmatch(r'[\w .()\-]{1,220}\.mp4',f['name'],re.I)
        or not re.fullmatch('[0-9a-f]{40}',f['sha1']) or not 0<f['size']<=CAP):raise ValueError('素材记录无效')
    folder.mkdir(exist_ok=True,parents=True)
    dst=folder/(f['sha1']+'.mp4')
    if dst.is_file():
        if dst.stat().st_size!=f['size'] or hashlib.sha1(dst.read_bytes()).hexdigest()!=f['sha1']:raise ValueError('本地缓存校验失败')
        return dst
    if shutil.disk_usage(folder).free<60*1024**3:raise ValueError('磁盘保留空间不足')
    url='https://archive.org/download/'+c['key']+'/'+quote(f['name'],safe='')
    buf=fetch(url,f['size'],150)
    if len(buf)!=f['size'] or hashlib.sha1(buf).hexdigest()!=f['sha1'] or buf[4:8]!=b'ftyp':raise ValueError('视频长度、容器或校验值不符')
    t=dst.with_suffix('.'+str(os.getpid())+'.part')
    try:
        t.write_bytes(buf)
        result=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file','-format_whitelist','mov','-show_entries',
          'format=duration:stream=codec_type,width,height,avg_frame_rate,codec_name','-of','json',str(t)],capture_output=True,check=True,timeout=15)
        info=json.loads(result.stdout)
        if not 2<=float(info['format']['duration'])<=180:raise ValueError('时长超限')
        streams=[s for s in info['streams'] if s['codec_type']=='video']
        if len(streams)!=1 or streams[0].get('codec_name') not in ('h264','hevc','mpeg4') or not 0<streams[0]['width']*streams[0]['height']<=2100000:raise ValueError('视频规格超限')
        t.replace(dst)
    finally:t.unlink(missing_ok=True)
    return dst

