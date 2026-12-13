"""Run protocol tests using fresh STDIO subprocesses, never granting production records."""

import asyncio
import contextlib
import json
import queue
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

import study
import verification as v
from library import ROOT, connect, correct


@contextlib.asynccontextmanager
async def session(cmd, args):
    with subprocess.Popen(
        [cmd, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf8"
    ) as proc:
        results = queue.Queue()

        def read():
            for line in proc.stdout:
                results.put(json.loads(line))

        listener = threading.Thread(target=read, daemon=True)
        listener.start()
        seq = 0

        def request(method, params, notify=False):
            nonlocal seq
            seq += 1
            req = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                req["id"] = seq
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            if not notify:
                reply = results.get(timeout=12)
                assert reply["id"] == seq and "error" not in reply, reply
                return reply["result"]

        try:
            request(
                "initialize",
                dict(
                    protocolVersion="2025-06-18",
                    capabilities={},
                    clientInfo=dict(name="check", version="1"),
                ),
            )
            request("notifications/initialized", {}, True)
            tools = request("tools/list", {})["tools"]
            assert {k["name"] for k in tools} == {"search_knowledge", "get_evidence"}
            assert all(k["annotations"]["readOnlyHint"] for k in tools)
            yield request
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
            listener.join(2)


async def call(c, tool, **fields):
    x = c("tools/call", dict(name=tool, arguments=fields))
    assert not x.get("isError") and len(x["content"]) == 1, x
    return x["content"][0]["text"]


async def test():
    config = json.loads(
        subprocess.check_output(["codex", "mcp", "get", "local_learning", "--json"], encoding="utf8")
    )["transport"]
    assert Path(config["command"]).resolve() == Path(sys.executable).resolve()
    assert Path(config["args"][-1]).resolve() == (ROOT / "tools/knowledge_mcp.py").resolve()
    async with session(config["command"], config["args"]) as client:
        assert "matches" in json.loads(
            await call(client, "search_knowledge", query="无匹配测试词_xregression")
        )
        print("PASS registered STDIO launch, two read-only tools, live query")
    with TemporaryDirectory() as tmp:
        dest = Path(tmp) / "test.db"
        with (
            contextlib.closing(
                sqlite3.connect((ROOT / "data/demo.db").as_uri() + "?mode=ro", uri=True)
            ) as a,
            contextlib.closing(sqlite3.connect(dest)) as b,
        ):
            a.backup(b)
        with contextlib.closing(connect(dest)) as db:
            study.init(db)
            card = next(c for c in v.current(db) if c["state"] == "draft" and "云" in c["text"])
            args = [card["task"], card["id"]]

            def decide(op):
                v.decide(db, *args, op, v.seal(card))

            s = card["evidence"][0]["id"]
            code = "import sys;sys.path.insert(0,sys.argv[1]);import knowledge_mcp as k;from pathlib import Path;k.DB=Path(sys.argv[2]);k.server.run(transport='stdio')"
            async with session(
                sys.executable, ["-X", "utf8", "-c", code, str(ROOT / "tools"), str(dest)]
            ) as c:

                async def matches():
                    return json.loads(await call(c, "search_knowledge", query="云"))["matches"]

                async def read(i):
                    return await call(c, "get_evidence", card_id=card["id"], segment_id=i)

                assert not await matches()
                decide("reviewed")
                assert not await matches()
                decide("share")
                assert len(await matches()) == 1
                assert json.loads(await read(s))["excerpt"] == card["evidence"][0]["body"][:360]
                assert "未找到" in await read(109)
                decide("private")
                assert not await matches()
                decide("share")
                correct(db, s, "不同的证据", "模拟修订")
                assert not await matches() and "未找到" in await read(s)
                print(
                    "PASS isolated share opt-in, read, unrelated segment denial, revocation, revision"
                )


if __name__ == "__main__":
    asyncio.run(test())
