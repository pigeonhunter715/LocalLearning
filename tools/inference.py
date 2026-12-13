"""Transient loopback inference workers. No external endpoint or persistent daemon."""

import base64
import json
import os
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request as ur
from pathlib import Path

import numpy as np
import psutil
from settings import HOME, ROOT, SETTINGS

MODEL = SETTINGS.models


def vram():
    try:
        s = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            text=True,
            timeout=6,
            creationflags=0x08000000,
        )
        return int(s.splitlines()[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def available():
    return round(psutil.virtual_memory().available / 1048576)


def require_memory(mib):
    if available() < mib:
        raise MemoryError(f"可用内存 {available()} MiB，当前步骤至少预留 {mib} MiB，任务可稍后重试。")


def worker_args(kind, device):
    exe = ROOT / "runtime/llama/bin/llama-server.exe"
    if not exe.exists():
        raise FileNotFoundError(exe)
    opts = ["-np", "1", "-t", str(MODEL.worker_threads), "-tb", str(MODEL.worker_threads)]
    if kind == "emb":
        opts += [
            "-m",
            str(ROOT / MODEL.embedding),
            "--embedding",
            "--pooling",
            "last",
            "-c",
            "2048",
            "-b",
            "2048",
            "-ub",
            "512",
        ]
        device = "cpu"
    else:
        opts += [
            "-m",
            str(ROOT / MODEL.vlm),
            "--reasoning",
            "off",
            "-c",
            str(MODEL.context),
            "-b",
            "512",
            "-ub",
            "128",
        ]
        if kind == "vision":
            opts += ["--mmproj", str(ROOT / MODEL.projector)]
        if device == "auto":
            free = vram()
            device = (
                "cuda"
                if free >= MODEL.cuda_min_mib
                else ("split" if free >= MODEL.split_min_mib and kind == "vision" else "cpu")
            )
    if device == "cuda":
        if vram() < MODEL.cuda_min_mib:
            raise MemoryError(f"当前空闲显存不足 {MODEL.cuda_min_mib} MiB，稍后重试或切换 CPU。")
        opts += ["-ngl", "99"]
    elif device == "split":
        if vram() < MODEL.split_min_mib:
            raise MemoryError(f"空闲显存不足 {MODEL.split_min_mib} MiB。")
        opts += ["-ngl", "0", "--mmproj-offload"]
    else:
        opts += ["-ngl", "0", "--device", "none"]
        if kind == "vision":
            opts += ["--no-mmproj-offload"]
    return exe, opts, device


class Worker:
    def __init__(self, kind, device="auto"):
        self.kind = kind
        self.device = device
        self.proc = None
        self.tail = ""
        self.http = ur.build_opener(ur.ProxyHandler({}))
        self.token = secrets.token_hex(24)
        self.log = HOME / "logs" / f"{kind}-{os.getpid()}.log"

    def __enter__(self):
        require_memory(MODEL.emb_ram_mib if self.kind == "emb" else MODEL.vlm_ram_mib)
        exe, opts, self.device = worker_args(self.kind, self.device)
        if self.kind != "emb" and self.device != "cuda":
            require_memory(5300 if self.kind == "vision" else 3850)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        args = [
            str(exe),
            *opts,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--api-key",
            self.token,
            "--no-webui",
        ]
        env = os.environ.copy()
        if self.device == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = "-1"
        start = time.perf_counter()
        with self.log.open("wb") as f:
            self.proc = subprocess.Popen(
                args, stdout=f, stderr=f, cwd=exe.parent, env=env, creationflags=0x08000000
            )
        try:
            while time.perf_counter() - start < 180:
                if self.proc.poll() is not None:
                    raise RuntimeError("推理服务未能启动，查看 " + str(self.log))
                try:
                    if self.request("/health", timeout=1).get("status") == "ok":
                        self.load_s = round(time.perf_counter() - start, 3)
                        return self
                except (OSError, ValueError):
                    time.sleep(0.25)
            raise TimeoutError(str(self.log))
        except BaseException:
            self.__exit__()
            raise

    def request(self, path, body=None, timeout=300):
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        rq = ur.Request(
            self.url + path,
            data=payload,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        try:
            with self.http.open(rq, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if path == "/health":
                raise
            raise RuntimeError(str(e.code) + " " + e.read(512).decode("utf-8", "replace")) from e

    def peak(self):
        return round(psutil.Process(self.proc.pid).memory_info().peak_wset / 1048576, 1)

    def __exit__(self, *args):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def embed(self, items, query=False):
        if not items:
            return np.empty((0, MODEL.embedding_dims), dtype=np.float32)
        prefix = (
            "Instruct: Retrieve relevant passages that answer the question.\nQuery: " if query else ""
        )
        out = []
        for s in range(0, len(items), 4):
            batch = [prefix + i for i in items[s : s + 4]]
            response = self.request(
                "/v1/embeddings", dict(input=batch, model="local", encoding_format="float")
            )
            for item in sorted(response["data"], key=lambda x: x["index"]):
                out.append(item["embedding"])
        a = np.array(out, dtype=np.float32)
        if a.shape != (len(items), MODEL.embedding_dims) or not np.isfinite(a).all():
            raise ValueError(a.shape)
        return a / np.maximum(np.linalg.norm(a, axis=1, keepdims=True), 1e-9)

    def ask(self, prompt, frames=(), limit=128, schema=None):
        if available() < 650:
            raise MemoryError("剩余系统内存不足，请在电脑空闲时重试。")
        if self.device != "cpu" and vram() < 300:
            raise MemoryError("显存余量不足，已停止视觉处理。")
        parts = []
        for i, jpg in enumerate(frames):
            if isinstance(jpg, (str, Path)):
                jpg = Path(jpg).read_bytes()
            typ = "png" if jpg.startswith(b"\x89PNG") else "jpeg"
            parts.extend(
                [
                    dict(type="text", text=f"Frame {i + 1}: "),
                    dict(
                        type="image_url",
                        image_url={
                            "url": "data:image/" + typ + ";base64," + base64.b64encode(jpg).decode()
                        },
                    ),
                ]
            )
        parts.append(dict(type="text", text=prompt))
        payload = dict(
            model="local",
            messages=[{"role": "user", "content": parts}],
            temperature=0,
            seed=23,
            max_tokens=limit,
            stream=False,
            chat_template_kwargs={"enable_thinking": False},
        )
        if schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "learning", "strict": True, "schema": schema},
            }
        answer = self.request("/v1/chat/completions", payload)
        self.truncated = answer["choices"][0].get("finish_reason") == "length"
        self.usage = answer.get("usage", {})
        self.timings = answer.get("timings", {})
        return (answer["choices"][0]["message"].get("content") or "").strip()
