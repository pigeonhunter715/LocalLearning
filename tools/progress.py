import time

from deploy import root, rows


def status(detail=True):
    total = 0
    for i, item in enumerate(rows):
        dst = root / item["path"]
        k = dst.parent / (dst.name + ".chunks")
        n = (
            dst.stat().st_size
            if dst.exists()
            else sum(
                p.stat().st_size
                for p in [*k.glob("*.block"), dst.parent / (dst.name + ".part")]
                if p.exists()
            )
        )
        total += n
        if detail:
            print(
                f"{i} {item['filename']:56} {n / 1e6:8.1f}/{item['bytes'] / 1e6:7.1f} MB  {100 * n / item['bytes']:5.1f}%"
            )
    print(
        time.strftime("%H:%M:%S"),
        f"{total / 1e6:.1f} MB / {sum(x['bytes'] for x in rows) / 1e6:.1f} MB",
    )
    return total


if __name__ == "__main__":
    status()
