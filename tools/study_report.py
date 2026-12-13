"""Render static, local-only evidence reports, using current source status."""

from collections import Counter
from html import escape

from discovery import link_ok
from library import ROOT, fresh, get_rows
from platforms import label as platform_label
from settings import HOME


def e(s):
    return escape(str(s or ""), quote=True)


def anchor(url, text):
    if not link_ok(url):
        return e(text)
    return f'<a target="_blank" rel="noreferrer noopener" href="{e(url)}">{e(text)} ↗</a>'


def render(db, st, demo=False):
    out = HOME / "reports" / ("demo-study-" if demo else "study-")
    path = out.with_name(out.name + str(st["id"]) + ".html")
    rows = get_rows(db, st["matches"])
    current = fresh(db, st)
    stale = st.get("summary") and not current
    data = st.get("summary") if current else None
    state = "证据有变化，原笔记已隐藏" if stale else st["state"]
    providers = Counter(a["provider"] for a in st["candidates"])
    groups = len(set(a["independence_group"] for a in rows))
    cols = []
    if data:

        def add_note(j, n):
            cites = " ".join(f'<a class="cite" href="#s{v}">证据 {v}</a>' for v in n["ids"])
            cites += f" <small>· {n.get('source_count', 1)} 个来源组</small>"
            cols.append(
                f'<div class="line"><b>{j:02d}</b><div>{e(n["text"])}<div>{cites}</div></div></div>'
            )

        if data.get("chapters"):
            cols.append("<h3>全片提要</h3>")
            for j, n in enumerate(data["overview"], 1):
                add_note(j, n)
            cols.append("<h3>分章笔记</h3>")
            for c in data["chapters"]:
                cols.append(f"<h4>{e(c['label'])}</h4>")
                if not c["size"]:
                    cols.append('<p class="warn">缺少证据，未覆盖</p>')
                for j in range(c["offset"], c["offset"] + c["size"]):
                    add_note(j + 1, data["notes"][j])
        else:
            for j, n in enumerate(data["notes"], 1):
                add_note(j, n)
        for pair in data.get("checks", []):
            cols.append("<h3>跨来源对照 · " + e(pair["relation"]) + "（待复核）</h3>")
            for i, quote in zip(pair["ids"], pair["quotes"]):
                cols.append(f'<p><a href="#s{i}">证据 {int(i)}</a>　{e(quote)}</p>')
        for k, label in [
            ("comparison", "来源比较"),
            ("application", "可试验的做法"),
            ("uncertainty", "待验证的问题"),
        ]:
            cols.append(f"<h3>{label}</h3><p>{e(data[k])}</p>")
    elif st["state"] == "预判完成":
        cols.append("<p>仅检查公开信息，未下载媒体。</p>")
    else:
        cols.append("<p>暂无有效笔记。检查来源、下载情况或模型资源，再通过任务编号重试。</p>")
    segs = []
    made = set()
    for r in rows:
        sid = r["source_id"]
        uri = r["canonical_uri"]
        origin = db.execute("SELECT * FROM web_origin WHERE source_id=?", (sid,)).fetchone()
        name = anchor(origin["url"], origin["title"]) if origin else e(r["title"])
        author = (
            " · ".join(e(i) for i in (origin["author"], origin["license"]) if i)
            if origin
            else "本地资料"
        )
        ref = ""
        if r["start_ms"] is not None and uri.startswith("file:///"):
            from review import export

            loc = f"{'demo-' if demo else ''}review-{sid}.html"
            if sid not in made:
                try:
                    export(db, sid, path.parent / loc)
                    made.add(sid)
                except (ValueError, OSError):
                    pass
            if sid in made:
                ref = f' · <a href="{loc}#ms={int(r["start_ms"])}">回看</a>'
        media = {
            "speech": "转写",
            "frames": "画面推断",
            "ocr": "图中文字",
            "passage": "文本",
            "subtitle": "字幕",
            "measurement": "帧间测量",
        }.get(r["kind"], "证据")
        segs.append(
            f'<section id="s{r["id"]}"><small>证据 {r["id"]} ／ {media} · {e(r["locator"])}{ref}</small><h4>{name}</h4><small>{author}</small><p>{e(r["body"])}</p></section>'
        )
    review = e(data.get("review")) if data else ""
    candidates = []
    for c in st["candidates"]:
        who = " · ".join(
            e(x) for x in [platform_label(c["provider"]), c.get("author"), c.get("license")] if x
        )
        candidates.append(
            f'<div class="candidate"><span>{e(c["status"])}</span><div>{anchor(c["url"], c["title"])}<br><small>{who}<br>{e(c["reason"])} · 排序分 {c["score"]:.2f}</small></div></div>'
        )
    title = e(st["goal"])
    mode = "公开检索" if st["mode"] == "web" else "本地资料"
    detail = " · ".join(f"{platform_label(k)} {v}" for k, v in providers.items())
    q = " / ".join(map(e, st.get("queries", [])))
    header = (
        f"<p>检索词　{q}</p><small>{detail}　｜　{st['downloaded'] / 1e6:.2f} MB 新增视频　｜　{e(st.get('planner'))}</small>"
        if q
        else ""
    )
    if st.get("target") or st.get("smart"):
        mode = "指定链接" if st.get("target") else "自动选轨"
        if st.get("assessment"):
            from direct import describe

            header = f"<p>{e(describe(st['assessment']))}</p><small>本次获取 {st['downloaded'] / 1e6:.2f} MB</small>"
    from discovery import shortcuts

    if st["mode"] == "web" and st.get("queries"):
        header += (
            "<p>继续搜索　"
            + "　".join(anchor(url, name) for name, url in shortcuts(st["queries"]))
            + "</p>"
        )
    notices = "".join(f'<p class="warn">{e(x)}</p>' for x in st.get("errors", []))
    limits = (
        "依据不足两个独立来源组，不能视为交叉验证。"
        if groups < 2
        else "来源分组按作者或原文件计算，不能保证相互独立。"
    )
    if data:
        cited = {sid for n in data["notes"] for sid in n["ids"]}
        cited_groups = {r["independence_group"] for r in rows if r["id"] in cited}
        if len(cited_groups) == 1:
            limits = "各条发现实际引用同一来源组，缺少独立对照。其余材料只能作背景。"
    css = (ROOT / "tools/study.css").read_text(encoding="utf-8-sig")
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>{title} · 学习笔记</title><style>{css}</style><main>
<header><small>本地学习　/　{mode}　/　任务 {st["id"]:03}　　{e(st["started"])}</small>
<h1>{title}</h1><p>{e(st.get("focus"))}</p><div class="tags"><span>{e(state)}</span><span>{len(st["candidates"])} 条候选</span><span>{len(rows)} 段证据</span><span>{groups} 个候选证据组</span></div>
{header}{notices}</header>
<div class="grid"><article><h2>学习笔记</h2><small>{review}　{limits}</small>{"".join(cols)}</article>
<aside><h2>证据与出处</h2><small>点击证据编号定位原文。链接线索不参与归纳。</small>{"".join(segs)}</aside></div>
{("<details><summary>查看全部 " + str(len(candidates)) + " 条候选及排序依据</summary>" + "".join(candidates) + "</details>") if candidates else ""}
<footer>本地快照 · 来源或修订变化后请重新导出。网页和媒体版权归原作者。外部链接仅在点击时打开。</footer></main></html>"""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(path)
    return path
