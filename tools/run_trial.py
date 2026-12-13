"""Run the local pilot when a suitable resource window opens."""

import os
import subprocess
import sys
import time

from inference import ROOT, available

os.chdir(ROOT)


def wait_for_device(deadline):
    while time.monotonic() < deadline:
        try:
            free, util = map(
                int,
                subprocess.check_output(
                    [
                        "nvidia-smi",
                        "--query-gpu=memory.free,utilization.gpu",
                        "--format=csv,noheader,nounits",
                    ],
                    text=True,
                    timeout=8,
                )
                .splitlines()[0]
                .split(","),
            )
            ram = available()
            print(time.strftime("%H:%M:%S"), free, ram, util, flush=True)
            if util < 65 and free >= 5632 and ram >= 5100:
                return "cuda"
            if util < 55 and free >= 1650 and ram >= 6050:
                return "split"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        time.sleep(10)
    raise TimeoutError("No resource window, try later")


deadline = time.monotonic() + 900


def run(args, log):
    with open("logs/" + log + ".log", "w", encoding="utf-8") as out:
        rc = subprocess.call([sys.executable, "-u", *args], stdout=out, stderr=out)
    text = (ROOT / "logs" / (log + ".log")).read_text(encoding="utf-8", errors="replace")
    print(text[-800:], flush=True)
    if rc and ("可用内存" in text or "空闲显存" in text):
        time.sleep(10)
        return False
    if rc:
        raise RuntimeError(log)
    return True


if __name__ == "__main__":
    if "pilot" in sys.argv:
        while True:
            device = wait_for_device(deadline)
            if run(
                [
                    "learn.py",
                    "--demo",
                    "add",
                    "samples/pilot.mp4",
                    "--vision",
                    "--device",
                    device,
                    "--groups",
                    "6",
                ],
                "pilot-vision",
            ):
                break
        run(["learn.py", "--demo", "find", "红色圆形向右移动", "--semantic"], "pilot-find")
    if "bench" in sys.argv:
        while True:
            device = wait_for_device(deadline)
            if run(["tools/model_test.py", "vision", device, "30"], "vision-all"):
                break
