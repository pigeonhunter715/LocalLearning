"""One bounded public transfer. Only validated bytes may be promoted to a library asset."""

import hashlib
import shutil
import time
import urllib.request as request
from http.client import HTTPException
from urllib.error import HTTPError

from settings import SETTINGS

from .transport import SecureRedirect, permitted

BLOCK = 256 * 1024


def reserve(folder, remaining):
    if shutil.disk_usage(folder).free < SETTINGS.search.disk_reserve_gib * 1024**3 + remaining:
        raise ValueError("磁盘空间不足，需保留视频剩余空间和配置的磁盘余量。")


def connect(url, offset):
    if not permitted(url):
        raise ValueError("仅可访问已配置的媒体接口")
    headers = {
        "User-Agent": "LocalLearningDesktop/0.3 (personal study; Windows)",
        "Accept-Encoding": "identity",
    }
    if offset:
        headers["Range"] = f"bytes={offset}-"
    return request.build_opener(SecureRedirect()).open(
        request.Request(url, headers=headers), timeout=25
    )


def transfer(url, part, size, sha1, listener=None):
    if part.is_symlink() or (part.exists() and (not part.is_file() or part.stat().st_nlink != 1)):
        raise ValueError("不支持链接形式的下载暂存文件")
    offset = part.stat().st_size if part.is_file() else 0
    if offset > size:
        raise ValueError("下载暂存文件超出预期大小")
    reserve(part.parent, size - offset)
    deadline = time.monotonic() + SETTINGS.search.download_timeout
    checksum = hashlib.sha1()
    if offset:
        listener = None  # Sequential recognition needs the original header.
        with part.open("rb") as f:
            while chunk := f.read(BLOCK):
                checksum.update(chunk)
    if offset < size:
        try:
            try:
                response = connect(url, offset)
            except HTTPError as exc:
                if not offset or exc.code not in (400, 416):
                    raise
                exc.close()
                response = connect(url, 0)
            with response as r:
                if not permitted(r.url) or r.headers.get("Content-Encoding", "identity") != "identity":
                    raise ValueError("媒体响应异常")
                if r.status == 206:
                    if r.headers.get("Content-Range") != f"bytes {offset}-{size - 1}/{size}":
                        raise ValueError("续传区间不一致，未追加内容。")
                    print(f"从 {offset / 1e6:.1f} MB 继续下载", flush=True)
                elif r.status == 200:
                    if offset:
                        print("来源不支持续传，本次将从头下载。", flush=True)
                    checksum = hashlib.sha1()
                    offset = 0
                else:
                    raise ValueError("服务器没有返回可用媒体")
                length = r.headers.get("Content-Length")
                if length is not None and int(length) != size - offset:
                    raise ValueError("服务器返回的文件长度与记录不匹配")
                with part.open("ab" if offset else "wb") as f:
                    tick = 0
                    while offset < size:
                        if time.monotonic() > deadline:
                            raise TimeoutError("本次下载超时")
                        if time.monotonic() >= tick:
                            reserve(part.parent, size - offset)
                            print(f"下载 {offset / 1e6:.1f} / {size / 1e6:.1f} MB", flush=True)
                            tick = time.monotonic() + 3
                        chunk = r.read(min(BLOCK, size - offset))
                        if not chunk:
                            raise ConnectionError("媒体传输提前结束")
                        f.write(chunk)
                        if listener:
                            listener(chunk)
                        checksum.update(chunk)
                        offset += len(chunk)
                    if r.read(1):
                        f.truncate(0)
                        raise ValueError("服务器返回的数据超过声明大小")
        except (HTTPException, OSError) as exc:
            raise RuntimeError("下载中断，重试时将尝试续传。" + str(exc)[:90]) from exc
    if checksum.hexdigest() != sha1:
        part.unlink(missing_ok=True)
        raise ValueError("视频校验失败，已清理无效分块，请重新下载。")
