"""Time and memory of one Qwen3-VL-2B icon-naming call on this machine.

One process, one dtype, one thread count. The driver starts a process per cell so a
dtype that does not fit does not take the others down with it.

    HF_HUB_OFFLINE=1 HF_HUB_CACHE=/mnt/d/jev-build/hf-cache \
        python scripts/qwen_icon_bench.py --dtype bf16 --threads 6 --layout collage
"""

from __future__ import annotations

import argparse
import json
import resource
import time

from PIL import Image

from yuanji_computer_use.parse.caption import CaptionCache
from yuanji_computer_use.parse.name_icons import generate_names, load_model, name_icons

# The labeled icons on the seller capture, in full-image pixels. The bench crops the
# same region the eval reads, so the boxes are shifted into that crop.
REGION = (297, 85, 1623, 968)
BOXES = [
    (611, 161, 635, 185),
    (311, 205, 361, 260),
    (312, 377, 361, 426),
    (309, 435, 359, 485),
    (324, 897, 351, 931),
    (1417, 95, 1444, 131),
    (1481, 95, 1509, 131),
    (1511, 95, 1541, 131),
    (1544, 95, 1574, 131),
    (1577, 100, 1599, 125),
]


def peak_mb() -> float:
    # Linux reports ru_maxrss in kilobytes.
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dtype", choices=("bf16", "fp32"), default="bf16")
    parser.add_argument("--threads", type=int, default=0, help="0 keeps the library default")
    parser.add_argument("--layout", choices=("collage", "window"), default="collage")
    parser.add_argument("--image", default="eval/icons/ali-seller.png")
    args = parser.parse_args()

    import torch

    if args.threads:
        torch.set_num_threads(args.threads)

    image = Image.open(args.image).convert("RGB")
    x1, y1, x2, y2 = REGION
    crop = image.crop((x1, y1, x2, y2))
    boxes = [(b[0] - x1, b[1] - y1, b[2] - x1, b[3] - y1) for b in BOXES]

    started = time.perf_counter()
    load_model(args.dtype)
    load_s = time.perf_counter() - started

    cache = CaptionCache()

    def run(picture, count):
        return generate_names(picture, count, args.dtype)

    started = time.perf_counter()
    names = name_icons(crop, boxes, cache, layout=args.layout, generate=run)
    first_s = time.perf_counter() - started

    started = time.perf_counter()
    again = name_icons(crop, boxes, cache, layout=args.layout, generate=run)
    second_s = time.perf_counter() - started

    print(
        json.dumps(
            {
                "dtype": args.dtype,
                "threads": torch.get_num_threads(),
                "layout": args.layout,
                "load_s": round(load_s, 3),
                "first_s": round(first_s, 3),
                "cached_s": round(second_s, 3),
                "peak_mb": round(peak_mb(), 1),
                "names": names,
                "again": again,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
