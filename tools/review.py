"""Export a local evidence browser. Video stays at its original location."""

import html
from pathlib import Path
from urllib.parse import unquote, urlparse

from library import ROOT, connect


def clock(ms):
    s = ms // 1000
    return f"{s // 60:02}:{s % 60:02}"


def export(db, sid, out):
    source = db.execute("select * from source where id=? and access='media'", (sid,)).fetchone()
    if source is None:
        raise ValueError("无可回放来源")
    uri = source["canonical_uri"]
    if not uri.startswith("file:///"):
        raise ValueError("仅支持本地文件")
    actual = Path(unquote(urlparse(uri).path).lstrip("/"))
    if not actual.is_file():
        raise FileNotFoundError(actual)
    if (
        out.parent.resolve() == ROOT / "reports"
        and actual.name == "pilot.mp4"
        and actual.resolve() == (ROOT / "samples/pilot.mp4").resolve()
    ):
        uri = "../samples/pilot.mp4"
    rows = db.execute(
        "select id,kind,start_ms,end_ms,body,extractor from active_segment where source_id=? and start_ms is not null order by start_ms",
        (sid,),
    ).fetchall()
    if not rows:
        raise ValueError("该来源没有带时间的证据。")
    cards = []
    kinds = {
        "speech": "语音转写",
        "frames": "画面推断",
        "ocr": "屏幕文字",
        "subtitle": "字幕",
        "measurement": "帧间测量",
    }
    for r in rows:
        a, b = r["start_ms"], r["end_ms"]
        k = r["kind"]
        notes = db.execute(
            "SELECT previous_body,reason FROM correction WHERE segment_id=? ORDER BY id DESC LIMIT 1",
            (r["id"],),
        ).fetchone()
        audit = ""
        if notes:
            audit = (
                '<span class="note">已修正 · '
                + html.escape(notes["reason"])
                + "<br>修正前 · "
                + html.escape(notes["previous_body"])
                + "</span>"
            )
        cards.append(
            f"""<button class="record" data-a="{a}" data-b="{b}" data-kind="{k}"><span><em>{kinds.get(k, "片段")}</em>{clock(a)} – {clock(b)}</span>{html.escape(r["body"])}{audit}</button>"""
        )
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>片段回看 · 本地学习</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f3ef;color:#152f32;font:16px/1.65 'Microsoft Yahei',sans-serif}
main{max-width:1270px;margin:0 auto;padding:40px 5%}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border-bottom:1px solid #ccd5d3;padding-bottom:18px}
small{font-weight:bold;color:#147165;letter-spacing:2px}h1{font-size:26px;line-height:1.3;margin:6px 0;word-break:break-all}
section{display:grid;grid-template-columns:1.08fr 1fr;gap:4%;padding-top:28px}
aside{position:sticky;top:20px;align-self:start;min-width:0}video{display:block;width:100%;aspect-ratio:16/9;border-radius:12px;background:#122324}
p{color:#475c5f;margin:12px 0;font-size:14px}button,input,select{font:inherit;color:inherit;background:#fff;border:1px solid #d4deda;padding:8px 12px;border-radius:8px}
button{cursor:pointer}input{width:100%;min-width:0}nav{display:flex;gap:10px;margin-bottom:14px}
article{min-width:0}.record{display:block;width:100%;text-align:left;margin-bottom:10px;padding:14px 18px;white-space:pre-wrap;overflow-wrap:anywhere}
.record:hover,.active{background:#ebfaf2;border-color:#24816b}.record[hidden]{display:none}
.note{color:#925017;margin:8px 0 0}span{display:block;font-size:13px;color:#466367;font-variant-numeric:tabular-nums;margin-bottom:6px}em{color:#086b55;font-style:normal;font-weight:bold;display:inline-block;margin-right:15px}
[data-kind="speech"] em{color:#275caa}
#help{margin-top:20px;border-top:1px solid #ccd5d3;padding-top:14px}
@media(max-width:760px){main{padding:20px 4%}section{display:block;padding-top:15px}aside{position:static}h1{font-size:21px}}
</style>
<main><header><div><small>本地学习 / 片段回看</small><h1>__TITLE__</h1></div><div id="total"></div></header>
<section><aside><video id="v" controls preload="metadata" src="__URI__"></video>
<p id="status" aria-live="polite">点击片段，从对应时间开始播放。</p>
<p id="help">画面推断来自抽样帧，语音转写来自音轨。两者可能描述不同内容，引用前请对照原片。</p>__EXTRA__</aside>
<article><nav><input type="search" aria-label="搜索片段" placeholder="搜索文字或画面描述"><select aria-label="筛选类型"><option value="">全部</option><option value="frames">画面</option><option value="speech">语音</option><option value="ocr">屏幕文字</option><option value="measurement">帧间测量</option></select></nav>
__ITEMS__<p id="empty" hidden>没有匹配的片段。</p></article></section></main>
<script>
const v=document.querySelector('video'),input=document.querySelector('input'),kind=document.querySelector('select'),rows=[...document.querySelectorAll('.record')],msg=document.querySelector('#status');
function filter(){
 let n=0;
 for(const r of rows){r.hidden=(kind.value!==''&&kind.value!==r.dataset.kind)||!r.textContent.toLowerCase().includes(input.value.trim().toLowerCase());if(!r.hidden)n++}
 document.querySelector('#total').textContent=n+' / '+rows.length+' 条证据';
 document.querySelector('#empty').hidden=n!==0;
}
function highlight(){const t=v.currentTime*1000;for(const r of rows){r.classList.toggle('active',+r.dataset.a<=t&&t<+r.dataset.b)}}
for(const r of rows)r.addEventListener('click',()=>{v.currentTime=+r.dataset.a/1000;msg.textContent='正在回看 '+r.querySelector('span').textContent;v.play().catch(()=>{msg.textContent='请点击播放器播放，若原片已移动请恢复原路径。'})});
v.addEventListener('timeupdate',highlight);v.addEventListener('error',()=>msg.textContent='浏览器无法打开本地原片，请检查路径或视频格式。');
input.addEventListener('input',filter);kind.addEventListener('change',filter);filter();
function seekFromLink(){const m=location.hash.match(/^#ms=([0-9]+)$/);if(m)v.currentTime=Number(m[1])/1000}
if(v.readyState)seekFromLink();else v.addEventListener('loadedmetadata',seekFromLink);window.addEventListener('hashchange',seekFromLink);
</script></html>"""
    demo = (
        "<p>这是合成测试片。彩色图形用于验证运动识别，独立配音用于验证中英文转写。两轨刻意分开设计。</p>"
        if uri.startswith("../samples/")
        else ""
    )
    out.write_text(
        page.replace("__URI__", html.escape(uri))
        .replace("__EXTRA__", demo)
        .replace("__TITLE__", html.escape(source["title"]))
        .replace("__ITEMS__", "".join(cards)),
        encoding="utf-8",
    )
    return out


if __name__ == "__main__":
    db = connect(ROOT / "data/demo.db")
    sid = db.execute(
        "select source_id from active_segment where kind='frames' and canonical_uri LIKE '%/samples/pilot.mp4' order by source_id desc limit 1"
    ).fetchone()[0]
    print(export(db, sid, ROOT / "reports/demo.html"))
