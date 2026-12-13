"""Repeatable transactional tests with simulated worker failure; no model required."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from types import SimpleNamespace
from unittest.mock import patch

import engines
import inference
import ingestion

import learn


class Fake:
    device = "mock"
    truncated = False
    count = 0

    def __init__(self, *a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def ask(self, *a):
        Fake.count += 1
        if Fake.count == 2:
            raise MemoryError("test interruption")
        return "Test" + str(Fake.count)


args = SimpleNamespace(skip_audio=True, ocr=True, vision=True, groups=3, demo=True, device="cpu")
p = learn.ROOT / "samples/pilot.mp4"
db = learn.connect(":memory:")
with (
    TemporaryDirectory() as temp,
    patch.object(ingestion, "HOME", Path(temp)),
    patch.object(inference, "Worker", Fake),
    patch.object(engines, "ocr", lambda: lambda img: ["test text"]),
):
    try:
        learn.ingest(db, p, args)
    except MemoryError:
        pass
    else:
        raise AssertionError("expected interrupt")
    assert db.execute("select count(*) from active_segment").fetchone()[0] == 0
    assert len(list(Path(temp).rglob("*.txt"))) == 1
    learn.ingest(db, p, args)
    assert list(Path(temp).rglob("*.txt")) == []
    assert Fake.count == 4
    assert db.execute("select count(*) from active_segment").fetchone()[0] == 4
    learn.ingest(db, p, args)
    assert Fake.count == 4
print("PASS interruption, resume, dedup and cleanup")
