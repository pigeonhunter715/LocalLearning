"""Load only standard-library data here. MCP must not import model engines."""

from __future__ import annotations

import math
import os
import tomllib
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
# Explicit override for disposable test/worker stores. Model paths stay under ROOT.
HOME = Path(os.environ.get("ZHIYING_HOME", ROOT)).resolve()


def load(config_dir: Path):
    with (config_dir / "runtime.toml").open("rb") as f:
        data = tomllib.load(f)
    local = config_dir / "runtime.local.toml"
    if local.is_file():
        with local.open("rb") as f:
            changes = tomllib.load(f)
        for section, items in changes.items():
            if (
                section not in data
                or not isinstance(items, dict)
                or items.keys() - data[section].keys()
            ):
                raise ValueError(f"不支持的配置项 {section}")
            for key, value in items.items():
                if type(value) is not type(data[section][key]):
                    raise ValueError(f"类型错误 {section}.{key}")
            data[section].update(items)
    for name, section in data.items():
        for key, val in section.items():
            if isinstance(val, (int, float)) and (not math.isfinite(val) or val <= 0):
                raise ValueError(f"配置必须为正数 {name}.{key}")
            if isinstance(val, str) and not val.strip():
                raise ValueError(f"配置不能为空 {name}.{key}")
    if (
        not 300 <= data["chapters"]["seconds"] <= 600
        or not 1 <= data["chapters"]["visual_groups"] <= 24
    ):
        raise ValueError("章节长度应为 300 至 600 秒，每章画面抽样应为 1 至 24 组。")
    if (
        data["cache"]["valuable_days"] < data["cache"]["normal_days"]
        or data["cache"]["proofs_per_source"] > 40
    ):
        raise ValueError("高价值材料保留天数不能更短，每份材料最多保留 40 组证据。")
    if data["models"]["split_min_mib"] > data["models"]["cuda_min_mib"]:
        raise ValueError("混合模式的显存阈值应不高于 CUDA 阈值")
    if not isinstance(data["search"]["enabled"], list) or not all(
        isinstance(x, str) and x for x in data["search"]["enabled"]
    ):
        raise ValueError("检索平台名称无效")
    return SimpleNamespace(**{k: SimpleNamespace(**v) for k, v in data.items()})


SETTINGS = load(ROOT / "config")
