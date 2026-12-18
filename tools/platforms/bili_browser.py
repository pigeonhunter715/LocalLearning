"""Interactive Bilibili login and read-only searches in a dedicated local Edge profile.

Only the official site presents the login UI. Never export browser state, intercept
authentication traffic, or send browser credentials to the desktop or media tools.
"""

import contextlib
import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from . import vault
from .transport import clean

KEY = "bili_web"
LOGIN = "https://passport.bilibili.com/login?gourl=https%3A%2F%2Fwww.bilibili.com%2F"
HOME = "https://www.bilibili.com/"
TIMEOUT = 600
OWNER = "zhiying-bili-browser-v1"
_lock = threading.RLock()
_pending = None
_message = ""


class BrowserError(ValueError):
    """Only fixed, user-facing messages cross the browser boundary."""


@dataclass
class Attempt:
    stop: threading.Event = field(default_factory=threading.Event)
    check: threading.Event = field(default_factory=threading.Event)
    message: str = "正在打开 B 站登录窗口…"
    worker: threading.Thread | None = None


def _root():
    path = vault.HOME / "data/bili-edge.local"
    if path.is_symlink() or path.resolve() != path.absolute():
        raise BrowserError("登录目录异常，已停止操作。")
    return path


def _owned(path):
    marker = path / ".owner"
    return marker.is_file() and not marker.is_symlink() and marker.read_bytes() == OWNER.encode()


def _clear():
    path = _root()
    if not path.exists():
        return
    if not _owned(path):
        raise BrowserError("无法确认专用登录目录的归属，已保留原文件。")
    # Edge can keep its last cache handles open briefly after the window closes.
    for attempt in range(8):
        try:
            for child in path.iterdir():
                if child.name == ".owner":
                    continue
                if child.is_symlink() or child.resolve() != child.absolute():
                    raise BrowserError("专用目录含外部链接，已停止清理。")
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            (path / ".owner").unlink()
            path.rmdir()
            return
        except OSError:
            if attempt == 7:
                raise BrowserError("请先关闭知映的 B 站专用窗口，然后重试清除登录。") from None
            time.sleep(0.2)


@contextlib.contextmanager
def _exclusive():
    """Do not let a worker search while a login, verification or logout owns the profile."""
    import msvcrt

    file = _root().parent / "bili-edge.local.lock"
    file.parent.mkdir(parents=True, exist_ok=True)
    if file.resolve() != file.absolute():
        raise BrowserError("无法访问本机登录目录。")
    with file.open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise BrowserError("B 站窗口正在使用中，请稍后重试。") from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def _window(visible):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise BrowserError("缺少登录组件，请按开发与维护指南安装 Playwright。") from None
    path = _root()
    if not _owned(path):
        raise BrowserError("本机登录已清除，请重新登录。")
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            path,
            channel="msedge",
            headless=not visible,
            chromium_sandbox=True,
            locale="zh-CN",
            accept_downloads=False,
            no_viewport=visible,
            args=["--disable-sync", "--disable-save-password-bubble"],
            timeout=15000,
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(12000)
            yield page
        finally:
            context.close()


def _visit(page, url):
    response = page.goto(url, wait_until="domcontentloaded", timeout=20000)
    if response and response.status >= 400:
        raise BrowserError("B 站暂未开放此页面，请稍后重试。")


def _origin(page):
    address = urlsplit(page.url)
    return address.netloc if address.scheme == "https" else ""


def _identity(page):
    """Project the first-party navigation status down to a display name only."""
    if _origin(page) not in ("www.bilibili.com", "search.bilibili.com"):
        raise BrowserError("未进入 B 站官方页面，请重新登录。")
    result = page.evaluate("""async () => {
        if (!['https://www.bilibili.com','https://search.bilibili.com'].includes(location.origin)) return null
        const r = await fetch('https://api.bilibili.com/x/web-interface/nav', {
            credentials:'include', redirect:'error', cache:'no-store', signal:AbortSignal.timeout(8000)
        })
        if (!r.ok) return null
        const j = await r.json()
        if (j.code === -101 && j.data?.isLogin === false) return false
        return j.code === 0 && j.data?.isLogin === true ? (j.data.uname || '哔哩哔哩用户') : null
    }""")
    if result is False:
        return ""
    if not isinstance(result, str) or not clean(result, 64):
        raise BrowserError("暂时无法确认 B 站登录状态，请稍后重试。")
    return clean(result, 64)


def _interactive(attempt):
    deadline = time.monotonic() + TIMEOUT
    with _window(True) as page:
        _visit(page, LOGIN)
        attempt.message = "请在 Edge 的 B 站官网完成登录。请保留窗口，确认成功后会自动关闭。"
        checked_home = False
        while not attempt.stop.is_set() and time.monotonic() < deadline:
            if page.is_closed():
                break
            home = _origin(page) == "www.bilibili.com"
            if not home:
                checked_home = False
            if attempt.check.is_set() or (home and not checked_home):
                attempt.check.clear()
                checked_home = home
                probe = None
                try:
                    if not home:
                        probe = page.context.new_page()
                        _visit(probe, HOME)
                    name = _identity(probe or page)
                    if name:
                        return name
                    attempt.message = "尚未检测到账号。请在官网完成验证，再点「我已登录」。"
                except Exception:
                    attempt.message = "暂时无法确认登录，请保留官网窗口，稍后点「我已登录」重试。"
                finally:
                    if probe:
                        probe.close()
            try:
                page.wait_for_timeout(550)
            except Exception:
                if page.is_closed():
                    break
                raise
    if attempt.stop.is_set():
        return ""
    if time.monotonic() >= deadline:
        raise BrowserError("本次登录已超时，请重新打开 B 站登录窗口。")
    raise BrowserError("登录窗口已关闭，未确认登录。")


def _record(row, name, expired=False):
    session = (vault.reveal(KEY, "display", row["account"]) or {}).get("session") or secrets.token_hex(
        8
    )
    vault.save(
        KEY,
        expected=row["generation"],
        generation=row["generation"] + 1,
        account=vault.protect(
            KEY, "display", dict(name=name, checked=int(time.time()), expired=expired, session=session)
        ),
    )


def _login(attempt):
    global _pending, _message
    outcome = "打开 B 站失败，请检查 Microsoft Edge 和网络后重试。"
    try:
        with _exclusive():
            row = vault.read(KEY)
            if row["account"] or attempt.stop.is_set():
                return
            _clear()
            path = _root()
            path.mkdir()
            (path / ".owner").write_bytes(OWNER.encode())
            saved = False
            try:
                name = _interactive(attempt)
                with _lock:
                    if name and not attempt.stop.is_set() and vault.active("bili"):
                        _record(row, name)
                        saved = True
                        outcome = "B 站账号已登录。"
            finally:
                if not saved:
                    _clear()
    except BrowserError as exc:
        outcome = str(exc)
    except Exception:
        # Browser exceptions may contain URLs and page content.
        pass
    finally:
        with _lock:
            if _pending is attempt:
                _message = "本次登录已取消。" if attempt.stop.is_set() else outcome
                _pending = None


def status():
    with _lock:
        row = vault.read(KEY)
        account = None
        if row["account"]:
            try:
                account = vault.reveal(KEY, "display", row["account"])
                if not _owned(_root()):
                    account["expired"] = True
            except (ValueError, OSError):
                account = dict(name="本机登录不可用", checked=0, expired=True)
        return dict(
            account=account,
            waiting=_pending is not None,
            message=_pending.message if _pending else _message,
        )


def begin():
    global _pending, _message
    with _lock:
        if not vault.active("bili"):
            raise ValueError("请先启用哔哩哔哩。")
        if _pending or vault.read(KEY)["account"]:
            raise ValueError("已有登录或登录窗口，请先取消或退出。")
        attempt = Attempt()
        _pending = attempt
        _message = ""
        attempt.worker = threading.Thread(target=_login, args=(attempt,), daemon=True)
        attempt.worker.start()


def cancel(shutdown=False):
    with _lock:
        attempt = _pending
        if attempt:
            attempt.stop.set()
            attempt.message = "正在关闭专用窗口…"
    if shutdown and attempt:
        attempt.worker.join(4)


def confirm():
    with _lock:
        if _pending:
            _pending.check.set()


def forget():
    global _message
    with _exclusive(), _lock:
        row = vault.read(KEY)
        _clear()
        vault.save(KEY, expected=row["generation"], generation=row["generation"] + 1, account=None)
        _message = ""


def _candidates(page):
    if _origin(page) != "search.bilibili.com":
        raise BrowserError("本次没有进入搜索结果页。请检查 B 站账号状态。")
    cards = page.locator(".bili-video-card")
    cards.locator('a[href*="/video/BV"]').first.wait_for(state="attached", timeout=10000)
    return cards.evaluate_all("""cards => cards.slice(0, 20).map(card => ({
        href:card.querySelector('a[href*="/video/BV"]')?.href,
        title:card.querySelector('h3')?.textContent,
        author:card.querySelector('.bili-video-card__info--author')?.textContent
    }))""")


def use(topic=None):
    """The only actions on the saved website session are verification and video title search."""
    try:
        with _exclusive():
            if not vault.active("bili"):
                raise BrowserError("请先启用哔哩哔哩。")
            row = vault.read(KEY)
            if not row["account"]:
                raise BrowserError("请先登录 B 站账号。")
            from .bilibili import shortcut

            with _window(False) as page:
                _visit(page, shortcut(topic) if topic is not None else HOME)
                name = _identity(page)
                if not name:
                    _record(row, "登录已过期", expired=True)
                    raise BrowserError("B 站登录已过期，请清除本机登录后重新登录。")
                _record(row, name)
                return _candidates(page) if topic is not None else name
    except BrowserError:
        raise
    except Exception:
        raise BrowserError("B 站暂时无法验证账号或读取搜索结果，请检查网络并稍后重试。") from None
