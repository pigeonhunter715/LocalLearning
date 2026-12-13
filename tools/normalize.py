import ctypes
import json
import sys
from pathlib import Path

from speech_test import dist, norm


def simplified(s):
    b = ctypes.create_unicode_buffer(len(s) * 2 + 1)
    if ctypes.windll.kernel32.LCMapStringEx("zh-CN", 0x02000000, s, len(s), b, len(b), None, None, 0):
        s = b.value
    return s.translate(str.maketrans("〇零一二三四五六七八九", "00123456789"))


for n in sys.argv[1:]:
    d = Path("reports") / (n + ".json")
    r = json.loads(d.read_text(encoding="utf-8"))
    zh = [v for v in r["items"] if v["id"].startswith("zh") and v["run"] == 0]
    for v in zh:
        a, b = [norm(simplified(v[k]), "zh") for k in ["ref", "pred"]]
        print(n, v["id"], "".join(a), "".join(b))
    r["zh_normalized_cer"] = sum(
        dist(norm(simplified(v["ref"]), "zh"), norm(simplified(v["pred"]), "zh")) for v in zh
    ) / sum(v["units"] for v in zh)
    print("normalized CER", r["zh_normalized_cer"])
    d.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
