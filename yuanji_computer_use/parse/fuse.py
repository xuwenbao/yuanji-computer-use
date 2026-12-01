"""Icon boxes and OCR lines fused into one element per thing, after OmniParser's `remove_overlap_new`.

Pure geometry on capture pixels; no model, no PyTorch. The rules, in order:

1. Of two icon boxes that overlap by more than `ICON_OVERLAP`, the larger goes. Overlap is the
   most of IoU and the intersection's share of either box, so a box nested in another counts.
2. An icon box that lies mostly (`INSIDE`) within an OCR line is part of that text, and goes.
3. An OCR line that lies mostly within an icon box is that icon's text, and leaves the lines.
   A line joins the first icon that holds it only, so one word never becomes two options.
   Lines on more than one row do not join it, with one exception: a glyph drawn above its label.
   The lowest line sits in the lower half of the box and every line above it is one or two
   characters, the glyph OCR misread. That lowest line names the icon and the short lines go.
   A box tall enough to cover two menu rows keeps none of them, and the icon is left without text.
   One Chinese character alone is a glyph OCR misread, not a label: the icon is left to caption
   and the character is kept on it as a fallback. A Latin letter or a control mark still names it.
4. A short line sitting against an icon's bottom edge, its horizontal center inside the icon, is
   that icon's label (the word drawn under the glyph, only partly inside the box).
5. Every other icon has no text: it is captioned later.

Fusion runs on lines, before lines join into paragraphs: a paragraph's box is wide enough to
swallow the small icon beside it under rule 2.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

Box = tuple[float, float, float, float]
Line = tuple[str, float, Box]  # text, confidence, box

ICON_OVERLAP = 0.7
INSIDE = 0.8
GLYPH_CHARS = 2  # a misread glyph is one or two characters; a menu row is a phrase
BELOW_CHARS = (2, 6)  # a word drawn under an icon, not a paragraph and not a single mark


@dataclass(frozen=True)
class Icon:
    """One detected icon. `text` is the OCR inside it, joined, or None for an icon left to caption."""

    box: Box
    score: float
    text: str | None = None
    text_confidence: float | None = None  # the least confident of the lines that made `text`
    glyph: str | None = None  # one Chinese character read inside the box, kept only if captioning fails


class Fuser:
    """把文字行和图标框合成屏幕上的一项。"""

    @staticmethod
    def area(box: Box) -> float:
        return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])

    @staticmethod
    def intersection(a: Box, b: Box) -> float:
        return Fuser.area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))

    @staticmethod
    def overlap(a: Box, b: Box) -> float:
        """The most of IoU and the intersection's share of either box."""
        inter, area_a, area_b = Fuser.intersection(a, b), Fuser.area(a), Fuser.area(b)
        if area_a <= 0 or area_b <= 0:
            return 0.0
        return max(inter / (area_a + area_b - inter), inter / area_a, inter / area_b)

    @staticmethod
    def inside(inner: Box, outer: Box, share: float = INSIDE) -> bool:
        """Whether more than `share` of `inner` lies within `outer`."""
        a = Fuser.area(inner)
        return a > 0 and Fuser.intersection(inner, outer) / a > share

    @staticmethod
    def one_row(boxes: list[Box]) -> bool:
        """Whether the boxes sit on one row: each overlaps the next in y, top to bottom.

        Two menu rows inside one tall icon box do not. Their y ranges are disjoint, so the lines
        stay text and the icon is left without a name.
        """
        ordered = sorted(boxes, key=lambda box: (box[1], box[0]))
        return all(min(a[3], b[3]) > max(a[1], b[1]) for a, b in itertools.pairwise(ordered))

    @staticmethod
    def distinct_icons(icons: list[tuple[Box, float]], threshold: float = ICON_OVERLAP) -> list[tuple[Box, float]]:
        """Rule 1: drop each icon box that overlaps a smaller one by more than `threshold`."""
        kept = []
        for i, (box, score) in enumerate(icons):
            if Fuser.area(box) <= 0:
                continue
            smaller = any(
                j != i and Fuser.area(other) > 0 and Fuser.overlap(box, other) > threshold and Fuser.area(box) > Fuser.area(other)
                for j, (other, _) in enumerate(icons)
            )
            if not smaller:
                kept.append((box, score))
        return kept

    @staticmethod
    def cjk_glyph(text: str) -> bool:
        """Whether `text` is a single Chinese character, the usual misread of a drawn icon."""
        stripped = text.strip()
        return len(stripped) == 1 and "\u4e00" <= stripped <= "\u9fff"

    @staticmethod
    def under(box: Box, line: Box) -> bool:
        """Whether `line` sits against the bottom of `box`: centered on it, and no farther than half the box."""
        height = box[3] - box[1]
        if height <= 0:
            return False
        if not box[0] <= (line[0] + line[2]) / 2 <= box[2]:
            return False
        if line[1] < box[3] - height / 2:
            return False
        return line[1] - box[3] <= height / 2

    @staticmethod
    def stacked_label(box: Box, held: list[Line]) -> Line | None:
        """The label under a glyph, when the lines inside `box` are that shape and not one row."""
        ordered = sorted(held, key=lambda ln: (ln[2][1], ln[2][0]))
        if len(ordered) < 2 or Fuser.one_row([ln[2] for ln in ordered]):
            return None
        label = ordered[-1]
        mid = (box[1] + box[3]) / 2
        if (label[2][1] + label[2][3]) / 2 <= mid:
            return None
        if any(len(ln[0].strip()) > GLYPH_CHARS for ln in ordered[:-1]):
            return None
        return label

    @staticmethod
    def label_below(box: Box, lines: list[Line], taken: set[int]) -> int | None:
        """The closest short line against `box`'s bottom, or None."""
        best: int | None = None
        best_gap = 0.0
        for index, (text, _, line_box) in enumerate(lines):
            if index in taken or not Fuser.under(box, line_box):
                continue
            if not BELOW_CHARS[0] <= len(text.strip()) <= BELOW_CHARS[1]:
                continue
            gap = abs(line_box[1] - box[3])
            if best is None or gap < best_gap:
                best, best_gap = index, gap
        return best

    @staticmethod
    def fuse(lines: list[Line], icons: list[tuple[Box, float]]) -> tuple[list[Line], list[Icon]]:
        """The OCR lines that stay text, and the icons with their text or None, both in the order given."""
        taken: set[int] = set()
        fused: list[Icon] = []
        for box, score in Fuser.distinct_icons(icons):
            if any(Fuser.inside(box, line_box) for _, _, line_box in lines):
                continue
            held = [i for i, (_, _, line_box) in enumerate(lines) if i not in taken and Fuser.inside(line_box, box)]
            label = Fuser.stacked_label(box, [lines[i] for i in held]) if held and not Fuser.one_row([lines[i][2] for i in held]) else None
            if held and not Fuser.one_row([lines[i][2] for i in held]) and label is None:
                held = []
            taken.update(held)
            if label is not None:
                fused.append(Icon(box, score, label[0], label[1]))
            elif len(held) == 1 and Fuser.cjk_glyph(lines[held[0]][0]):
                fused.append(Icon(box, score, glyph=lines[held[0]][0].strip()))
            elif held:
                text = " ".join(lines[i][0] for i in held)
                fused.append(Icon(box, score, text, min(lines[i][1] for i in held)))
            else:
                fused.append(Icon(box, score))
        for index, icon in enumerate(fused):
            if icon.text is not None:
                continue
            claim = Fuser.label_below(icon.box, lines, taken)
            if claim is None:
                continue
            taken.add(claim)
            text, conf, _ = lines[claim]
            fused[index] = Icon(icon.box, icon.score, text, conf, icon.glyph)
        return [line for i, line in enumerate(lines) if i not in taken], fused
