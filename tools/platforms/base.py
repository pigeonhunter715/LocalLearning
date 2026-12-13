"""Static adapter contracts. Only explicitly registered local modules may run."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict
from urllib.parse import SplitResult

from . import vault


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

    one_query: bool = False

    def queries(self, terms):
        if not terms:
            return []
        if self.prefer_english:
            return [next((q for q in terms if re.search("[a-zA-Z]", q)), terms[0])]
        return terms[:1] if self.one_query else terms[:3]

    def configured(self):
        if self.code == "youtube":
            return vault.can_search(self.code, vault.read(self.code))
        import os

        return not self.required_env or bool(os.environ.get(self.required_env))

    def ready(self):
        if not self.search:
            return False
        row = vault.read(self.code)
        return bool(row["enabled"] and vault.automatic(self.code, row) and self.configured())
