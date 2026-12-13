"""Validated desktop overrides. Keep user-written TOML and unrelated groups intact."""

import hashlib
import json
import os
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile

from settings import ROOT, SETTINGS, load, overrides

# Bounds are expressed in the units used by the worker. The last value scales the UI.
FIELDS = {
    "learn": {
        "search.max_candidates": ("每次候选上限", "条", 1, 100, 1),
        "search.max_clip_bytes": ("单条媒体大小上限", "MB", 1_000_000, 50_000_000_000, 1_000_000),
        "search.max_clip_seconds": ("视频时长上限", "分钟", 60, 86400, 60),
        "search.download_timeout": ("下载超时", "分钟", 60, 86400, 60),
        "chapters.seconds": ("每章长度", "分钟", 300, 600, 60),
        "chapters.visual_groups": ("每章画面抽样", "组", 1, 24, 1),
    },
    "models": {
        "models.worker_threads": ("模型工作线程", "个", 1, 128, 1),
        "models.context": ("上下文长度", "token", 2048, 131072, 1),
        "models.cuda_min_mib": ("优先使用 GPU 的空闲显存", "MiB", 256, 262144, 1),
        "models.split_min_mib": ("混合模式所需空闲显存", "MiB", 128, 262144, 1),
        "queue.max_pending": ("等待队列上限", "项", 1, 500, 1),
        "queue.job_timeout": ("单项任务总时限", "分钟", 60, 604800, 60),
    },
    "storage": {
        "search.disk_reserve_gib": ("下载后至少预留", "GiB", 1, 100000, 1),
        "cache.max_gib": ("单库缓存软上限", "GiB", 1, 100000, 1),
        "cache.normal_days": ("普通缓存保留", "天", 1, 3650, 1),
        "cache.valuable_days": ("高价值缓存保留", "天", 1, 3650, 1),
        "cache.proofs_per_source": ("每份材料保留证据", "组", 1, 40, 1),
    },
}
ROLES = {
    "vlm": ("画面与归纳", "vlm_revision", "projector"),
    "embedding": ("向量检索", "embedding_revision", "embedding_dims"),
    "asr": ("语音转写", "asr_revision"),
    "ocr_dir": ("文字识别", "ocr_revision"),
}


def model_catalog(base, root=ROOT):
    """Only offer installed models matching the existing local engine layouts."""
    result = {key: {} for key in ROLES}

    def add(role, path, files, **extra):
        folder = root / "models"
        if any(
            not p.is_file() or p.resolve() != p.absolute() or not p.is_relative_to(folder)
            for p in files
        ):
            return
        name = path.relative_to(root).as_posix()
        if name == getattr(base, role):
            return
        version = hashlib.sha256(
            str([(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in files]).encode()
        ).hexdigest()[:16]
        result[role][name] = {role: name, ROLES[role][1]: "local-" + version, **extra}

    models = root / "models"
    for folder in sorted(models.glob("*")):
        if not folder.is_dir() or folder.resolve() != folder.absolute():
            continue
        if folder.name == "asr":
            for path in sorted(folder.glob("*")):
                if path.is_dir() and (path / "tokenizer").is_dir():
                    add(
                        "asr",
                        path,
                        [
                            path / f
                            for f in (
                                ".complete",
                                "conv_frontend.onnx",
                                "encoder.int8.onnx",
                                "decoder.int8.onnx",
                            )
                        ],
                    )
        elif folder.name == "emb":
            for path in sorted(folder.glob("Qwen3-Embedding-0.6B-*.gguf")):
                add("embedding", path, [path], embedding_dims=1024)
        else:
            add(
                "ocr_dir",
                folder,
                [folder / f"ch_PP-OCRv5_{kind}_mobile.onnx" for kind in ("rec", "det")],
            )
            projectors = list(folder.glob("mmproj*.gguf"))
            if len(projectors) == 1:
                projector = projectors[0]
                for path in sorted(folder.glob("*.gguf")):
                    if path != projector:
                        add(
                            "vlm",
                            path,
                            [path, projector],
                            projector=projector.relative_to(root).as_posix(),
                        )
    return result


def version(changes):
    return hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()


def read(home, group):
    if not isinstance(group, str) or group not in FIELDS:
        raise ValueError("未知设置分组。")
    changes = overrides(home)
    base = load(ROOT / "config")
    current = load(ROOT / "config", changes)
    fields = []
    for name, (title, unit, low, high, scale) in FIELDS[group].items():
        section, key = name.split(".")
        fields.append(
            dict(
                name=name,
                title=title,
                unit=unit,
                low=low,
                high=high,
                scale=scale,
                value=getattr(getattr(current, section), key),
                default=getattr(getattr(base, section), key),
            )
        )
    response = dict(fields=fields, version=version(changes))
    if group == "models":
        response["models"] = [
            dict(
                name=k,
                title=ROLES[k][0],
                value=getattr(current.models, k),
                default=getattr(base.models, k),
                choices=list(options),
                revision=getattr(current.models, ROLES[k][1]),
            )
            for k, options in model_catalog(base.models).items()
        ]
    if group == "storage":
        space = shutil.disk_usage(home)
        response["disk"] = dict(
            free=space.free, total=space.total, home=str(home / "data"), backup=str(home / "backups")
        )
    return response


def write(home, changes):
    target = home / "config/workbench.local.json"
    target.parent.mkdir(exist_ok=True)
    if target.resolve() != target.absolute():
        raise ValueError("工作台配置路径无效。")
    with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(changes, ensure_ascii=False, indent=2), encoding="utf8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def save(home, body):
    group = body.get("group")
    values = body.get("values", {})
    if not isinstance(group, str) or group not in FIELDS or not isinstance(values, dict):
        raise ValueError("无效设置。")
    changes = overrides(home)
    if body.get("version") != version(changes):
        raise ValueError("另一窗口已更新设置，请重新载入再修改。")
    base = load(ROOT / "config")
    roles = ROLES if group == "models" else {}
    if values.keys() - FIELDS[group].keys() - roles.keys():
        raise ValueError("此分组包含不支持的字段。")
    reset = body.get("op") == "reset"
    if not reset and (body.get("op") != "save" or not values):
        raise ValueError("没有可保存的修改。")
    touched = set()
    for name, (title, _, low, high, scale) in FIELDS[group].items():
        if not reset and name not in values:
            continue
        section, key = name.split(".")
        touched.add((section, key))
        bucket = changes.setdefault(section, {})
        default = getattr(getattr(base, section), key)
        value = values.get(name)
        if reset or (type(value) is int and value == default):
            bucket.pop(key, None)
        elif type(value) is not int or not low <= value <= high:
            raise ValueError(f"{title}应在 {low / scale:g} 至 {high / scale:g} 之间。")
        else:
            bucket[key] = value
    if roles:
        choices = model_catalog(base.models)
        for name, (_, *related) in roles.items():
            if not reset and name not in values:
                continue
            bucket = changes.setdefault("models", {})
            for key in [name, *related]:
                touched.add(("models", key))
                bucket.pop(key, None)
            if not reset and values[name] != getattr(base.models, name):
                if not isinstance(values[name], str) or values[name] not in choices[name]:
                    raise ValueError("该模型未安装或配套文件不完整。")
                bucket.update(choices[name][values[name]])
    changes = {k: v for k, v in changes.items() if v}
    cfg = load(ROOT / "config", changes)
    write(home, changes)
    # The desk only reads settings. All compute jobs start fresh Python processes.
    for section, key in touched:
        setattr(getattr(SETTINGS, section), key, getattr(getattr(cfg, section), key))
    return dict(message="本页已恢复默认值" if reset else "设置已保存，新任务使用新参数。")
