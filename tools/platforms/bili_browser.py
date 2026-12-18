"""Interactive Bilibili login and read-only searches in a dedicated local Edge profile.

Only the official site presents the login UI. Never export browser state, intercept
authentication traffic, or send browser credentials to the desktop or media tools.
"""

import contextlib
import os
import secrets
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from . import vault
from .transport import clean

KEY = "bili_web"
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
    verify_only: bool = False
    reopen: bool = False
    opened: bool = False


def _root():
    path = vault.HOME / "data/bili-edge.local"
    if path.is_symlink() or path.resolve() != path.absolute():
        raise BrowserError("登录目录异常，已停止操作。")
    return path


def _owned(path):
    marker = path / ".owner"
    return marker.is_file() and not marker.is_symlink() and marker.read_bytes() == OWNER.encode()


def _owns_window(proc, path):
    # A saved PID may have been reused by a different Edge profile or a renderer.
    profile = f"--user-data-dir={path}".casefold()
    args = proc.cmdline()
    return not any(arg.startswith("--type=") for arg in args) and any(
        arg.casefold() == profile for arg in args
    )


def _profile_child(pid, path):
    # Edge on Windows may hand its window to a child and exit immediately.
    for child in psutil.process_iter(["ppid", "name"]):
        if child.info["ppid"] != pid or (child.info["name"] or "").casefold() != "msedge.exe":
            continue
        try:
            if _owns_window(child, path):
                return child.pid
        except psutil.NoSuchProcess:
            continue
    return None


def _native_running(path):
    marker = path / ".native-pid"
    if marker.is_symlink() or marker.resolve() != marker.absolute():
        raise BrowserError("登录窗口标记无效，已停止操作。")
    if not marker.exists():
        return False
    try:
        pid = int(marker.read_text(encoding="ascii"))
        if pid <= 0:
            raise ValueError
        try:
            proc = psutil.Process(pid)
            if proc.name().casefold() == "msedge.exe" and _owns_window(proc, path):
                return True
        except psutil.NoSuchProcess:
            pass
        if child := _profile_child(pid, path):
            marker.write_text(str(child), encoding="ascii")
            return True
        return False
    except (ValueError, OSError, psutil.AccessDenied):
        raise BrowserError("无法确认专用窗口已关闭，已保留登录数据。") from None


def _require_closed(path):
    if _native_running(path):
        raise BrowserError("请先关闭刚才的 B 站专用 Edge 窗口，再重试。")


def _clear():
    path = _root()
    if not path.exists():
        return
    if not _owned(path):
        raise BrowserError("无法确认专用登录目录的归属，已保留原文件。")
    _require_closed(path)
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
def _window(*, guest=False):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise BrowserError("缺少登录组件，请按开发与维护指南安装 Playwright。") from None
    if not guest:
        path = _root()
        if not _owned(path):
            raise BrowserError("本机登录已清除，请重新登录。")
        _require_closed(path)
    with sync_playwright() as pw:
        if guest:
            browser = pw.chromium.launch(
                channel="msedge", headless=True, chromium_sandbox=True, timeout=15000
            )
            try:
                yield browser.new_page(locale="zh-CN", accept_downloads=False)
            finally:
                browser.close()
            return
        context = pw.chromium.launch_persistent_context(
            path,
            channel="msedge",
            headless=True,
            chromium_sandbox=True,
            locale="zh-CN",
            accept_downloads=False,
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


def _edge():
    """Use installed Edge directly. A policy overriding the profile would defeat isolation."""
    import winreg

    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, r"Software\Policies\Microsoft\Edge") as key:
                if winreg.QueryValueEx(key, "UserDataDir")[0]:
                    raise BrowserError("本机策略指定了 Edge 数据目录。请使用免登录的公开搜索。")
        except FileNotFoundError:
            pass
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if base := os.getenv(key):
            exe = Path(base) / "Microsoft/Edge/Application/msedge.exe"
            if exe.is_file():
                return str(exe)
    raise BrowserError("未找到 Microsoft Edge，请检查本机浏览器安装。")


def _open_home(path):
    _require_closed(path)
    marker = path / ".native-pid"
    if marker.is_symlink() or marker.resolve() != marker.absolute():
        raise BrowserError("登录窗口标记无效。")
    proc = subprocess.Popen(
        [
            _edge(),
            f"--user-data-dir={path}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-mode",
            "--new-window",
            HOME,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    marker.write_text(str(proc.pid), encoding="ascii")
    return proc


def _interactive(attempt):
    # No browser controller is attached to the window where the user signs in.
    path = _root()
    proc = None if attempt.verify_only else _open_home(path)
    attempt.opened = proc is not None
    if proc is None:
        attempt.message = "请关闭 B 站专用 Edge 窗口，知映会在关闭后重新验证。"
    elif attempt.reopen:
        attempt.message = "请在 B 站首页核对头像。若未登录，点右上角「登录」。完成后关闭专用窗口。"
    else:
        attempt.message = (
            "请在 B 站首页点「登录」。看到自己的头像后，关闭这次打开的 Edge 窗口，知映会自动验证。"
        )
    deadline = time.monotonic() + TIMEOUT
    while (proc is not None and proc.poll() is None) or _native_running(path):
        if attempt.stop.wait(0.4):
            return ""
        if time.monotonic() >= deadline:
            raise BrowserError("已停止等待。登录完成后请关闭专用窗口，再点「重新验证」。")
        if attempt.check.is_set():
            attempt.check.clear()
            attempt.message = "请先关闭这次打开的所有 B 站专用窗口，知映会在关闭后自动验证。"
    if proc is not None and proc.returncode:
        raise BrowserError("Edge 窗口异常退出。请确认已关闭专用窗口后重新打开。")
    if attempt.stop.is_set():
        return ""
    attempt.message = "正在验证 B 站账号…"
    _require_closed(path)
    try:
        with _window() as page:
            _visit(page, HOME)
            name = _identity(page)
    except Exception:
        raise BrowserError("暂时无法核实登录。请确认专用窗口已关闭，稍后点「重新验证」。") from None
    if not name:
        raise BrowserError(
            "未检测到登录。请点「重新打开首页」，从首页右上角进入登录，或使用免登录公开搜索。"
        )
    return name


def _record(row, name, expired=False, *, fresh=False):
    previous = {} if fresh else vault.reveal(KEY, "display", row["account"]) or {}
    session = previous.get("session") or secrets.token_hex(8)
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
            if (row["account"] and not attempt.reopen) or attempt.stop.is_set():
                return
            path = _root()
            created = not path.exists() and not attempt.verify_only
            if created:
                path.mkdir()
                (path / ".owner").write_bytes(OWNER.encode())
            if not _owned(path):
                raise BrowserError("未找到可用的专用窗口，请检查登录目录。")
            saved = False
            try:
                name = _interactive(attempt)
                with _lock:
                    if name and not attempt.stop.is_set() and vault.active("bili"):
                        _record(row, name, fresh=attempt.reopen)
                        saved = True
                        outcome = ""
            finally:
                if not saved and attempt.opened and row["account"]:
                    # The site may now hold a different account. Require explicit revalidation.
                    vault.save(
                        KEY, expected=row["generation"], generation=row["generation"] + 1, account=None
                    )
                if created and not saved and not (path / ".native-pid").exists():
                    _clear()
    except BrowserError as exc:
        outcome = str(exc)
    except Exception:
        # Browser exceptions may contain URLs and page content.
        pass
    finally:
        with _lock:
            if _pending is attempt:
                _message = (
                    "已停止验证。请关闭专用窗口，按需清除本机登录。"
                    if attempt.stop.is_set()
                    else outcome
                )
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
        try:
            pending_profile = not account and _pending is None and _owned(_root())
        except (ValueError, OSError):
            pending_profile = False
        return dict(
            account=account,
            pending_profile=pending_profile,
            waiting=_pending is not None,
            message=_pending.message if _pending else _message,
        )


def begin(verify_only=False, *, reopen=False):
    global _pending, _message
    with _lock:
        if not vault.active("bili"):
            raise ValueError("请先启用哔哩哔哩。")
        if _pending or (not reopen and vault.read(KEY)["account"]):
            raise ValueError("已有登录或登录窗口，请先完成当前操作。")
        attempt = Attempt(verify_only=verify_only, reopen=reopen)
        _pending = attempt
        _message = ""
        attempt.worker = threading.Thread(target=_login, args=(attempt,), daemon=True)
        attempt.worker.start()


def cancel(shutdown=False):
    with _lock:
        attempt = _pending
        if attempt:
            attempt.stop.set()
            attempt.message = "正在停止验证…"
    if shutdown and attempt:
        attempt.worker.join(4)


def confirm():
    with _lock:
        if _pending:
            _pending.check.set()
        elif not vault.read(KEY)["account"] and _owned(_root()):
            begin(verify_only=True)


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


def guest_search(topic):
    """Read the public search page in a temporary context with no saved profile."""
    from .bilibili import shortcut

    if not vault.active("bili"):
        raise BrowserError("请先启用哔哩哔哩。")
    try:
        with _window(guest=True) as page:
            _visit(page, shortcut(topic))
            return _candidates(page)
    except BrowserError:
        raise
    except Exception:
        raise BrowserError("B 站公开搜索暂时没有可读取的结果。请检查网络或手动打开网页搜索。") from None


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

            with _window() as page:
                _visit(page, shortcut(topic) if topic is not None else HOME)
                name = _identity(page)
                if not name:
                    _record(row, "登录已过期", expired=True)
                    raise BrowserError("B 站登录已过期，请重新打开首页登录。")
                _record(row, name)
                return _candidates(page) if topic is not None else name
    except BrowserError:
        raise
    except Exception:
        raise BrowserError("B 站暂时无法验证账号或读取搜索结果，请检查网络并稍后重试。") from None
