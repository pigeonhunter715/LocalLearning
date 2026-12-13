"""Interactive console for the local pilot."""

import os
import subprocess
import sys
from pathlib import Path

from platforms import capabilities
from settings import SETTINGS

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    subprocess.run([sys.executable, str(ROOT / "learn.py"), *args], cwd=ROOT)


def main():
    print("\n本地学习 · 资料检索与归纳\n文件和推理留在本机。仅联网学习和对应任务重试发送检索词。")
    while True:
        print(
            "\n1  导入文件（视频只转写）    2  导入并抽样看画面\n3  语义检索                  4  关键词检索\n5  列出已导入文件            6  体验演示库\n7  导出片段回看页            8  联网找资料并学习\n9  从本地库归纳笔记         10  历史与报告\n11 重新处理已有任务         12  搜索知识卡\n13 打开联网学习示例         14  图形工作台\n15 本地视频镜头深读          0  退出"
        )
        k = input("\n选择功能 > ").strip()
        if k in ("0", ""):
            return
        if k in ["1", "2"]:
            p = input("拖入单个文件或粘贴完整路径 > ").strip().strip('"')
            if p and Path(p).is_file():
                run("add", str(Path(p).resolve()), *(["--vision", "--ocr"] if k == "2" else []))
            elif p:
                print("没有找到该文件。")
        elif k in ["3", "4", "6"]:
            q = input(
                "输入问题或关键词" + ("（回车查询“在哪里修改分辨率”）" if k == "6" else "") + " > "
            ).strip()
            if not q and k == "6":
                q = "在哪里修改分辨率"
            if q:
                run(*(["--demo"] if k == "6" else []), "find", q, *(["--semantic"] if k != "4" else []))
        elif k == "5":
            run("list")
        elif k == "7":
            run("list")
            sid = input("输入视频来源编号 > ").strip()
            if sid.isdecimal():
                run("review", sid)
        elif k == "8":
            print(
                "只输入可公开的主题。当前检索来源为 "
                + "、".join(p["name"] for p in capabilities() if p["search"])
            )
            q = input("学习目标 > ").strip()
            if not q:
                continue
            mode = input(
                f"1 检索和读取开放摘要    2 分析一个开放视频    3 只选长视频（最多{SETTINGS.search.max_clip_bytes / 1e6:g}MB） > "
            ).strip()
            if mode in ("1", "2", "3"):
                run("study", q, *{"1": [], "2": ["--video"], "3": ["--long-video"]}[mode])
        elif k == "9":
            run("list")
            q = input("本地归纳目标 > ").strip()
            if not q:
                continue
            ids = input("来源编号，多个用空格分隔。回车按主题选择 > ").split()
            if all(x.isdecimal() for x in ids):
                run("notes", q, *(["--sources", *ids] if ids else []))
            else:
                print("请只输入数字编号")
        elif k in ("10", "11"):
            run("history")
            if k == "11":
                print("若原任务是联网学习，将按原设置重试网络操作。")
            mid = input(
                "输入任务编号" + ("导出报告" if k == "10" else "重新处理") + "，回车返回 > "
            ).strip()
            if mid.isdecimal():
                run("report" if k == "10" else "retry", mid)
        elif k == "12":
            tag = input("卡片关键词，回车查看最近的草稿 > ").strip()
            run("cards", *([tag] if tag else []))
        elif k == "13":
            sample = ROOT / "reports/demo-study-1.html"
            if sample.is_file():
                os.startfile(str(sample))
            else:
                print("演示报告不存在。")
        elif k == "14":
            subprocess.run([sys.executable, str(ROOT / "tools/desk.py")], cwd=ROOT)
        elif k == "15":
            run("list")
            sid = input("输入视频来源编号 > ").strip()
            if sid.isdecimal():
                run("deep", sid)
        else:
            print("请输入 0 至 15 的数字。")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        pass
