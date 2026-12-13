"""Local learning with explicit, bounded public discovery and offline synthesis."""
from pathlib import Path
import argparse,sys,os,json,subprocess,hashlib,contextlib,gc,math
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'tools'))
from library import *
def stamp(ms):
 hh,rest=divmod(ms,3600000);mm,rest=divmod(rest,60000)
 return f'{hh:02}:{mm:02}:{rest/1000:06.3f}'
def timed(kind,a,b,text,name):return (kind,stamp(a)+' – '+stamp(b),a,b,text,name)
def media(p,args,cached_speech=(),cache=None):
 from engines import vad,asr,frames,scenes,ocr
 from inference import Worker,require_memory
 import cv2,numpy as np
 if p.suffix.lower() in {'.png','.jpg','.jpeg','.webp','.bmp'}:
  im=cv2.imdecode(np.fromfile(p,dtype=np.uint8),cv2.IMREAD_COLOR)
  if im is None:raise ValueError('图片无法读取')
  lines=ocr()(im)
  if lines:yield ('ocr','图中文字',None,None,'\n'.join(lines),'ppocr-v5')
  if args.vision:
   scale=min(1,640/max(im.shape[:2]));small=cv2.resize(im,None,fx=scale,fy=scale)
   with Worker('vision',args.device) as m:
    desc=m.ask('请用中文简述可见主体、环境与构图，只记录能直接看到的内容。',[cv2.imencode('.jpg',small)[1].tobytes()])
    if m.truncated:raise RuntimeError('图片描述超出长度限制，未写入不完整描述。')
    if desc:yield ('passage','画面描述 · 待核实',None,None,desc,'qwen3.5-4b-q4')
  return
 st=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type:stream_disposition=attached_pic','-of','json',str(p)]))['streams']
 if cached_speech:
  yield from cached_speech
 elif not args.skip_audio and any(v['codec_type']=='audio' for v in st):
  print('语音分段与转写…',flush=True)
  model=None
  for a,b,audio in vad(p):
   if model is None:
    require_memory(2300);model=asr()
   text=model(audio)
   if text:yield timed('speech',a,b,text,'qwen3-asr-0.6b-int8')
  del model;gc.collect()
 has_video=any(v['codec_type']=='video' and not v.get('disposition',{}).get('attached_pic') for v in st)
 if has_video and (args.vision or args.ocr):
  print('检测场景…',flush=True)
  cuts=scenes(p)
  if not cuts:raise ValueError('场景检测未能读取视频')
  # Cover long uncut lectures, then distribute the limited budget over the timeline.
  spans=[(t,min(t+30000,b)) for a,b in cuts for t in range(a,b,30000)]
  keep=[spans[int(i)] for i in np.linspace(0,len(spans)-1,min(args.groups,len(spans)))]
  print(f'选中 {len(keep)}/{len(spans)} 个片段，画面结论为抽样结果。',flush=True)
  if args.ocr:
   read=ocr();seen_ocr=set()
   for a,b,images in frames(p,keep,1600):
    text='\n'.join(read(images[len(images)//2]))
    if text and text not in seen_ocr:
     seen_ocr.add(text);yield timed('ocr',a,b,text,'ppocr-v5')
   del read;gc.collect()
  if args.vision:
   cache.mkdir(parents=True,exist_ok=True)
   todo=[]
   for a,b in keep:
    stage=cache/f'{a}-{b}.txt'
    if stage.exists() and stage.stat().st_size:
     yield timed('frames',a,b,stage.read_text(encoding='utf-8'),'qwen3.5-4b-q4-draft')
    else:todo.append((a,b))
   print('复用画面片段',len(keep)-len(todo),flush=True)
   if not todo:return
   with Worker('vision',args.device) as m:
    print('视觉处理',m.device,flush=True)
    for a,b,images in frames(p,todo):
     if len(images)<2:prompt='仅描述这张图片中可见的内容，不推测运动。'
     else:prompt='按时间顺序对比图像。只输出一个不超过35字的中文句子，内容限于可见的主体、外观和主要运动方向。不要描述起点终点坐标或位置、不要逐帧列举、不要开场白、不要猜测原因。无变化就写静止。'
     text=m.ask(prompt,images,128)
     if m.truncated:
      text=m.ask('只写15个字以内的中文短语描述可见变化。不要分点。',images,96)
      if m.truncated:raise RuntimeError('画面描述超出长度限制，未写入不完整描述。')
     if text:
      stage=cache/f'{a}-{b}.txt';tmp=stage.with_suffix('.tmp')
      tmp.write_text(text,encoding='utf-8');tmp.replace(stage)
      print(stamp(a),'已保存画面进度',flush=True)
      yield timed('frames',a,b,text,'qwen3.5-4b-q4-draft')
def ingest(db,p,args):
 p=p.resolve(strict=True)
 if not p.is_file():raise ValueError('请指定文件')
 doc=p.suffix.lower() in ('.md','.txt','.srt','.vtt','.docx','.pdf')
 digest=fingerprint(p)
 config='pilot-v1-doc' if doc else f'pilot-v4-{args.skip_audio}-{args.ocr}-{args.vision}-{args.groups}'
 old=imported(db,p,digest,config)
 if old:
  print('已索引，跳过重复处理',old[0]);return
 cached=[]
 if not args.skip_audio and not doc:
  cached=db.execute("""SELECT a.kind,locator,start_ms,end_ms,body,extractor FROM active_segment a
    JOIN source s ON s.id=a.source_id WHERE a.canonical_uri=? AND s.independence_group=?
    AND (s.revision LIKE '%:pilot-v3-%' OR s.revision LIKE '%:pilot-v4-%')
    AND kind='speech' AND extractor='qwen3-asr-0.6b-int8' ORDER BY start_ms""",(p.resolve().as_uri(),digest)).fetchall()
  if cached:print('复用语音片段',len(cached))
 cache=ROOT/'data'/'staging'/('demo' if args.demo else 'local')/(digest+'-'+config)
 content=list(passages(p) if doc else media(p,args,cached,cache))
 content.sort(key=lambda x:x[2] if x[2] is not None else -1)
 if fingerprint(p)!=digest:raise RuntimeError('文件已改变，请重试')
 sid,count=store(db,p,content,digest,config,'text' if doc else 'media')
 if cache.is_dir():
  for file in cache.glob('*.txt'):
   if re.fullmatch(r'[0-9]+-[0-9]+\.txt',file.name):file.unlink()
  if not any(cache.iterdir()):cache.rmdir()
 print(f'来源 {sid} · 新增 {count} 个证据片段')
def main():
 parser=argparse.ArgumentParser(description='本地学习 · 仅 study 和联网任务重试会访问公开检索接口')
 parser.add_argument('--demo',action='store_true',help='使用独立演示库')
 sub=parser.add_subparsers(dest='action',required=True)
 imp=sub.add_parser('add',help='导入本地视频、音频、文档或图片')
 imp.add_argument('file',type=Path);imp.add_argument('--ocr',action='store_true',help='视频场景抽样识字')
 imp.add_argument('--skip-audio',action='store_true');imp.add_argument('--vision',action='store_true',help='抽样描述画面')
 imp.add_argument('--device',choices=['cpu','cuda','auto','split'],default='auto')
 imp.add_argument('--groups',type=int,default=8,choices=range(1,121),metavar='1-120')
 sub.add_parser('index',help='为已导入文字建立本地向量索引')
 sub.add_parser('list',help='列出当前有效资料')
 cor=sub.add_parser('correct',help='保留原始证据并修正检索文字')
 cor.add_argument('segment',type=int);cor.add_argument('text');cor.add_argument('reason')
 rev=sub.add_parser('review',help='导出本地片段回看页')
 rev.add_argument('source',type=int)
 sub.add_parser('deep',help='深读本地视频的构图、运动、操作与剪辑节奏').add_argument('source',type=int)
 q=sub.add_parser('find',help='检索带时间或位置的证据')
 q.add_argument('query');q.add_argument('--semantic',action='store_true',help='使用本地混合检索')
 study=sub.add_parser('study',help='联网搜索公开主题并在本地归纳')
 study.add_argument('goal')
 study.add_argument('--refresh',action='store_true',help='跳过24小时缓存，重新检索')
 cards=sub.add_parser('cards',help='按主题或词语找到已生成且证据仍有效的知识卡')
 cards.add_argument('query',nargs='?',default='')
 study.add_argument('--video',action='store_true',help='自动处理最多一个具备可识别开放授权的 Archive 短片')
 notes=sub.add_parser('notes',help='仅用已有本地材料归纳')
 notes.add_argument('goal')
 notes.add_argument('--sources',nargs='+',type=int,metavar='来源编号')
 sub.add_parser('history',help='学习任务历史')
 links=sub.add_parser('links',help='将 B 站或 YouTube 候选链接清单补充到联网任务')
 links.add_argument('task',type=int);links.add_argument('file',type=Path)
 for action in ['retry','report']:
  sub.add_parser(action,help='继续学习任务' if action=='retry' else '按当前证据重导出').add_argument('task',type=int)
 args=parser.parse_args()
 with contextlib.closing(connect(ROOT/'data'/('demo.db' if args.demo else 'library.db'))) as db:
  if args.action=='links':
   from study import attach
   if args.file.stat().st_size>64000:raise ValueError('请提供小于 64 KB 的 UTF-8 链接清单')
   print('已添加候选',attach(db,args.task,args.file.read_text(encoding='utf-8-sig')));return
  if args.action in ('study','notes','history','retry','report','cards'):
   from study import dispatch
   return dispatch(db,args)
  if args.action=='add':ingest(db,args.file,args)
  elif args.action=='deep':
   from deep import scan
   scan(db,args.source)
   from review import export
   print(export(db,args.source,ROOT/'reports'/f"{'demo-' if args.demo else ''}deep-{args.source}.html"))
  elif args.action=='correct':
   correct(db,args.segment,args.text,args.reason);print('修正已保存，原始内容保留在历史中。')
  elif args.action=='review':
   from review import export
   name=('demo' if args.demo else 'source')+f'-{args.source}.html'
   print(export(db,args.source,ROOT/'reports'/name))
  elif args.action=='list':
   for row in db.execute('select s.id,s.title,count(*) from source s join active_segment a on a.source_id=s.id group by s.id'):print(*row)
  else:
   if args.action=='find' and args.semantic:
    import psutil
    if psutil.virtual_memory().available < 1950*1048576:
     print('系统内存较低，本次改为关键词检索。')
     args.semantic=False
   from inference import Worker
   with (Worker('emb') if args.action=='index' or args.semantic else contextlib.nullcontext()) as m:
    if m:print('新增向量',vectorize(db,m))
    if args.action=='find':
     rows=search(db,args.query,m)
     if not rows:print('未找到相关内容。')
     for r in rows:
      print(f"\n[{r['id']}] {r['title']} · {r['locator']} · {r['extractor']}\n{r['body']}\n{r['canonical_uri']}")
if __name__=='__main__':
 try:main()
 except (ValueError,OSError,RuntimeError,MemoryError) as exc:
  print('未完成',exc,file=sys.stderr);sys.exit(1)












