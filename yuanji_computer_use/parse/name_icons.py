"""One Chinese name for every textless icon on a screen, from a local Qwen3-VL-2B.

Unlike the Florence captioner, which reads one 64x64 crop at a time, this asks the model once for
the whole set. Two layouts are compared by the eval: a numbered collage of padded crops, and the
window itself with a number on each box. The model answers with a JSON object. A missing number,
a broken object, or the word 未知 leaves that icon unnamed instead of inventing a label.

Names are cached by the same 64x64 crop digest as the Florence captions, so a toolbar that does
not change is not sent again. The model loads on the first call, under the same inference lock as
detection and OCR, and never with remote code.
"""

from __future__ import annotations

import functools
import json
import math

from PIL import Image, ImageDraw

from . import weights
from .caption import CaptionCache, Captioner
from .runtime import INFERENCE

Box = tuple[float, float, float, float]

CELL = 96
LONG_SIDE = 900
MAX_NEW_TOKENS = 256
UNKNOWN = "未知"

PROMPT = (
    "图中每个编号是一个界面图标。用中文给每个编号起 2 到 6 个字的功能名，"
    "例如「关闭」「最小化」「搜索」「通讯录」。认不出就写「未知」。"
    '只输出一个 JSON 对象，键是编号，例如 {"1": "关闭"}。'
)


def parse_names(text: str, count: int) -> list[str]:
    """One name per number from 1 to `count`. Missing, invalid, or 未知 is an empty string."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return [""] * count
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return [""] * count
    if not isinstance(data, dict):
        return [""] * count
    names: list[str] = []
    for number in range(1, count + 1):
        value = data.get(str(number), data.get(number))
        if not isinstance(value, str):
            names.append("")
            continue
        name = " ".join(value.split())
        names.append("" if not name or name == UNKNOWN else name[:12])
    return names


def _padded(image: Image.Image, box: Box) -> Image.Image:
    """The icon plus a ring of its surroundings, stretched to one collage cell."""
    width, height = box[2] - box[0], box[3] - box[1]
    pad = max(4, int(0.25 * max(width, height)))
    left, top = max(0, int(box[0]) - pad), max(0, int(box[1]) - pad)
    right, bottom = min(image.width, int(box[2]) + pad), min(image.height, int(box[3]) + pad)
    if right <= left or bottom <= top:
        return Image.new("RGB", (CELL, CELL), "white")
    return image.convert("RGB").crop((left, top, right, bottom)).resize((CELL, CELL), Image.Resampling.BILINEAR)


def collage(image: Image.Image, boxes: list[Box]) -> Image.Image:
    """Each box as a numbered 96x96 tile, in a grid. The number is what the model answers with."""
    cols = max(1, math.ceil(math.sqrt(len(boxes)))) if boxes else 1
    rows = math.ceil(len(boxes) / cols) if boxes else 1
    sheet = Image.new("RGB", (cols * CELL, rows * CELL), "white")
    for number, box in enumerate(boxes, start=1):
        tile = _padded(image, box)
        cell = ImageDraw.Draw(tile)
        cell.rectangle((0, 0, 28, 18), fill="white")
        cell.text((2, 1), str(number), fill="black")
        x, y = ((number - 1) % cols) * CELL, ((number - 1) // cols) * CELL
        sheet.paste(tile, (x, y))
    return sheet


def marked_window(image: Image.Image, boxes: list[Box]) -> Image.Image:
    """The capture with a number on each box, the long side brought down to about 900 pixels."""
    canvas = image.convert("RGB")
    draw = ImageDraw.Draw(canvas)
    for number, box in enumerate(boxes, start=1):
        draw.rectangle(tuple(int(v) for v in box), outline="red", width=2)
        draw.text((int(box[0]), max(0, int(box[1]) - 14)), str(number), fill="red")
    long_side = max(canvas.size)
    if long_side > LONG_SIDE:
        scale = LONG_SIDE / long_side
        canvas = canvas.resize((max(1, int(canvas.width * scale)), max(1, int(canvas.height * scale))))
    return canvas


def name_icons(
    image: Image.Image,
    boxes: list[Box],
    cache: CaptionCache | None = None,
    layout: str = "collage",
    generate=None,
) -> list[str]:
    """One name per box, in order. Empty when the crop is empty, the cache says so, or the model declines.

    `generate`, when given, takes the picture and the count and returns the model's raw text. Tests
    pass one. The real call loads Qwen3-VL-2B.
    """
    cache = cache if cache is not None else CaptionCache()
    crops = [Captioner.crop(image, box) for box in boxes]
    out = [""] * len(boxes)
    pending: dict[str, list[int]] = {}
    for i, icon in enumerate(crops):
        if icon is None:
            continue
        digest = Captioner.key(icon)
        cached = cache.get(digest)
        if cached is not None:
            out[i] = cached
        else:
            pending.setdefault(digest, []).append(i)
    if not pending:
        return out
    digests = list(pending)
    sent = [boxes[pending[digest][0]] for digest in digests]
    picture = collage(image, sent) if layout != "window" else marked_window(image, sent)
    names = parse_names((generate or generate_names)(picture, len(digests)), len(digests))
    for digest, name in zip(digests, names, strict=True):
        cache.put(digest, name)
        for i in pending[digest]:
            out[i] = name
    return out


@functools.cache
def load_model(dtype_name: str = "bf16"):
    """Qwen3-VL-2B and its processor, from the pinned local files, with no remote code.

    The published weights are bf16. `fp32` casts them up, which needs about twice the memory.
    """
    import torch
    from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

    folder = str(weights.folder(weights.QWEN))
    dtype = torch.float32 if dtype_name == "fp32" else torch.bfloat16
    model = Qwen3VLForConditionalGeneration.from_pretrained(folder, dtype=dtype, local_files_only=True)
    processor = AutoProcessor.from_pretrained(folder, local_files_only=True)
    return model.eval(), processor


def generate_names(picture: Image.Image, count: int, dtype_name: str = "bf16") -> str:
    """The model's raw reply for one picture that holds `count` numbered icons."""
    import torch

    model, processor = load_model(dtype_name)
    messages = [{"role": "user", "content": [{"type": "image", "image": picture}, {"type": "text", "text": PROMPT}]}]
    inputs = processor.apply_chat_template(
        messages, add_generation_prompt=True, tokenize=True, return_dict=True, return_tensors="pt"
    )
    inputs = {k: v for k, v in inputs.items()}
    with INFERENCE, torch.inference_mode():
        ids = model.generate(**inputs, max_new_tokens=min(MAX_NEW_TOKENS, 16 * max(count, 1)), do_sample=False)
    trimmed = ids[:, inputs["input_ids"].shape[-1] :]
    return processor.batch_decode(trimmed, skip_special_tokens=True)[0]
