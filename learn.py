"""Local learning with explicit, bounded public discovery and offline synthesis."""

import argparse
import contextlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
from ingestion import ingest
from ingestion import timed as timed
from jobs_protocol import compute_lock, emit
from library import connect, correct, search, vectorize
from settings import HOME


def main():
    parser = argparse.ArgumentParser(
        description="本地学习 · 仅 link、study 和联网任务重试会访问公开检索接口"
    )
    parser.add_argument("--demo", action="store_true", help="使用独立演示库")
    sub = parser.add_subparsers(dest="action", required=True)
    imp = sub.add_parser("add", help="导入本地视频、音频、文档或图片")
    imp.add_argument("file", type=Path)
    imp.add_argument("--ocr", action="store_true", help="视频场景抽样识字")
    imp.add_argument("--skip-audio", action="store_true")
    imp.add_argument("--vision", action="store_true", help="抽样描述画面")
    imp.add_argument("--device", choices=["cpu", "cuda", "auto", "split"], default="auto")
    imp.add_argument("--groups", type=int, default=8, choices=range(1, 121), metavar="1-120")
    sub.add_parser("index", help="为已导入文字建立本地向量索引")
    sub.add_parser("list", help="列出当前有效资料")
    cor = sub.add_parser("correct", help="保留原始证据并修正检索文字")
    cor.add_argument("segment", type=int)
    cor.add_argument("text")
    cor.add_argument("reason")
    rev = sub.add_parser("review", help="导出本地片段回看页")
    rev.add_argument("source", type=int)
    sub.add_parser("deep", help="深读本地视频的构图、运动、操作与剪辑节奏").add_argument(
        "source", type=int
    )
    q = sub.add_parser("find", help="检索带时间或位置的证据")
    q.add_argument("query")
    q.add_argument("--semantic", action="store_true", help="使用本地混合检索")
    link = sub.add_parser("link", help="按指定公开视频链接学习")
    link.add_argument("url")
    link.add_argument("--goal", default="按顺序梳理主要知识点和操作步骤")
    link.add_argument(
        "--mode", choices=["auto", "subtitle", "audio", "video", "inspect"], default="auto"
    )
    study = sub.add_parser("study", help="联网搜索公开主题并在本地归纳")
    study.add_argument("goal")
    study.add_argument(
        "--smart", action="store_true", help="自动选择一个开放条目的字幕、独立音轨或画面"
    )
    study.add_argument("--refresh", action="store_true", help="跳过24小时缓存，重新检索")
    cards = sub.add_parser("cards", help="按主题或词语找到已生成且证据仍有效的知识卡")
    cards.add_argument("query", nargs="?", default="")
    study.add_argument(
        "--video", action="store_true", help="自动处理最多一个具备可识别开放授权的 Archive 视频"
    )
    study.add_argument(
        "--long-video", action="store_true", help="仅选择超过一章的开放视频，自动启用视频分析"
    )
    notes = sub.add_parser("notes", help="仅用已有本地材料归纳")
    notes.add_argument("goal")
    notes.add_argument("--sources", nargs="+", type=int, metavar="来源编号")
    sub.add_parser("history", help="学习任务历史")
    links = sub.add_parser("links", help="将 B 站或 YouTube 候选链接清单补充到联网任务")
    links.add_argument("task", type=int)
    links.add_argument("file", type=Path)
    for action in ["retry", "report"]:
        sub.add_parser(
            action, help="继续学习任务" if action == "retry" else "按当前证据重导出"
        ).add_argument("task", type=int)
    args = parser.parse_args()
    for folder in ("data", "reports", "logs"):
        (HOME / folder).mkdir(parents=True, exist_ok=True)
    if getattr(args, "smart", False) and (args.video or args.long_video):
        study.error("--smart 与 --video、--long-video 不能同时使用")
    heavy = args.action in ("add", "link", "study", "retry", "notes", "deep", "index") or getattr(
        args, "semantic", False
    )
    with (
        compute_lock(HOME / "data") if heavy else contextlib.nullcontext(),
        contextlib.closing(connect(HOME / "data" / ("demo.db" if args.demo else "library.db"))) as db,
    ):
        if args.action == "links":
            from study import attach

            if args.file.stat().st_size > 64000:
                raise ValueError("请提供小于 64 KB 的 UTF-8 链接清单")
            print("已添加候选", attach(db, args.task, args.file.read_text(encoding="utf-8-sig")))
            return
        if args.action in ("link", "study", "notes", "history", "retry", "report", "cards"):
            from study import dispatch

            return dispatch(db, args)
        if args.action == "add":
            sid = ingest(db, args.file, args)
            emit("done", source=sid, phase="资料已入库")
        elif args.action == "deep":
            from deep import scan

            emit("progress", source=args.source, phase="镜头深读")
            scan(db, args.source)
            from review import export

            print(
                export(
                    db,
                    args.source,
                    HOME / "reports" / f"{'demo-' if args.demo else ''}deep-{args.source}.html",
                )
            )
            emit("done", source=args.source, phase="镜头深读完成")
        elif args.action == "correct":
            correct(db, args.segment, args.text, args.reason)
            print("修正已保存，原始内容保留在历史中。")
        elif args.action == "review":
            from review import export

            name = ("demo" if args.demo else "source") + f"-{args.source}.html"
            print(export(db, args.source, HOME / "reports" / name))
        elif args.action == "list":
            for row in db.execute(
                "select s.id,s.title,count(*) from source s join active_segment a on a.source_id=s.id group by s.id"
            ):
                print(*row)
        else:
            if args.action == "find" and args.semantic:
                import psutil

                if psutil.virtual_memory().available < 1950 * 1048576:
                    print("系统内存较低，本次改为关键词检索。")
                    args.semantic = False
            from inference import Worker

            with (
                Worker("emb") if args.action == "index" or args.semantic else contextlib.nullcontext()
            ) as m:
                if m:
                    print("新增向量", vectorize(db, m))
                if args.action == "find":
                    rows = search(db, args.query, m)
                    if not rows:
                        print("未找到相关内容。")
                    for r in rows:
                        print(
                            f"\n[{r['id']}] {r['title']} · {r['locator']} · {r['extractor']}\n{r['body']}\n{r['canonical_uri']}"
                        )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, MemoryError) as exc:
        print("未完成", exc, file=sys.stderr)
        sys.exit(1)
