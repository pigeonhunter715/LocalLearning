"""Static adapter contracts. Only explicitly registered local modules may run."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict
from urllib.parse import SplitResult


class Candidate(TypedDict):
    provider: str
    key: str
    title: str
    url: str
    author: str
    license: str
    abstract: NotRequired[str]
    size: NotRequired[int]


@dataclass(frozen=True)
class MediaAccess:
    inspect: Callable[[dict], dict | None]
    fetch: Callable[[dict, Path], Path]
    cached: Callable[[dict, Path], Path | None]
    progressive: Callable[[dict, Path, Callable[[bytes], None]], Path] | None = None


@dataclass(frozen=True)
class Platform:
    code: str
    name: str
    search: Callable[[str], list[Candidate]] | None = None
    parse: Callable[[SplitResult], tuple[str, str] | None] | None = None
    shortcut: Callable[[str], str] | None = None
    media: MediaAccess | None = None
    abstracts: bool = False
    prefer_english: bool = False
    required_env: str | None = None

    def queries(self, terms):
        if not terms:
            return []
        if self.prefer_english:
            return [next((q for q in terms if re.search("[a-zA-Z]", q)), terms[0])]
        return terms[:3]

    def ready(self):
        return bool(self.search and (not self.required_env or os.environ.get(self.required_env)))
