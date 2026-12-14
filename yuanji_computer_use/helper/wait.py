"""Cheap waits for the helper: windows and accessibility, not the vision pipeline.

A wait polls `list_windows` and the accessibility tree. OCR, when enabled, runs at most once after
the tree has missed a text condition. The full inspect (icons, OCR, captions) runs only when the
wait ends, so the caller gets a fresh `state_id`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

from PIL import Image

from ..models import AxNode
from ..platforms.adapter import desktop
from .approvals import Gate

# Large enough that a control on any monitor still counts as on-screen during the cheap walk.
DISPLAY_PT = 8192.0

Kind = Literal["duration", "window", "text", "window+text"]


@dataclass(frozen=True)
class Hit:
    """What a wait found. `kind` is `duration` when there was no condition, only a pause."""

    kind: Kind
    title: str | None = None
    app: str | None = None
    text: str | None = None
    role: str | None = None
    source: str | None = None  # ax, ocr, or None

    def as_dict(self) -> dict:
        data: dict = {"kind": self.kind}
        if self.title is not None:
            data["title"] = self.title
        if self.app is not None:
            data["app"] = self.app
        if self.text is not None:
            data["text"] = self.text
        if self.role is not None:
            data["role"] = self.role
        if self.source is not None:
            data["source"] = self.source
        return data


def condition_kind(window_title: str, app: str, text: str, role: str) -> Kind:
    window = bool(window_title.strip() or app.strip())
    control = bool(text.strip() or role.strip())
    if window and control:
        return "window+text"
    if window:
        return "window"
    if control:
        return "text"
    return "duration"


def window_matches(title: str, process: str, window_title: str, app: str) -> bool:
    """Whether one listed window is the one asked for: process by `Gate.app_key`, title as a substring."""
    wanted_app, wanted_title = app.strip(), window_title.strip()
    if wanted_app and Gate.app_key(wanted_app) != Gate.app_key(process):
        return False
    if wanted_title and wanted_title.casefold() not in title.casefold():
        return False
    return bool(wanted_app or wanted_title)


def role_matches(node: AxNode, role: str) -> bool:
    if not role.strip():
        return True
    needle = role.strip().casefold().removeprefix("ax")
    return needle in (node.role.casefold().removeprefix("ax"), node.role_word.casefold())


def node_text(node: AxNode) -> str:
    return " ".join(part for part in (node.label, node.current) if part)


def text_matches(node: AxNode, text: str, role: str) -> bool:
    if not role_matches(node, role):
        return False
    needle = text.strip()
    if not needle:
        return True
    return needle.casefold() in node_text(node).casefold()


def find_window(window_title: str, app: str) -> tuple[str, str] | None:
    try:
        windows = desktop.list_windows()
    except Exception:
        return None
    for _ident, title, process in windows:
        if window_matches(title, process, window_title, app):
            return title, process
    return None


def find_ax(text: str, role: str) -> AxNode | None:
    try:
        _app, pid = desktop.frontmost_app_and_pid()
    except Exception:
        return None
    if not pid:
        return None
    try:
        nodes, hidden, _capped = desktop.actionable_elements(pid, DISPLAY_PT, DISPLAY_PT)
    except Exception:
        return None
    for node in (*nodes, *hidden):
        if text_matches(node, text, role):
            return node
    return None


def find_ocr(text: str, min_confidence: float) -> str | None:
    """One screenshot's OCR. None when the text is missing or the read fails."""
    needle = text.strip()
    if not needle:
        return None
    try:
        image = desktop.screenshot()
    except Exception:
        return None
    if not isinstance(image, Image.Image):
        return None
    try:
        from ..parse.ocr import Ocr

        lines = Ocr.recognize_text(image)
    except Exception:
        return None
    folded = needle.casefold()
    for line, conf, _box in lines:
        if conf >= min_confidence and folded in line.casefold():
            return line
    return None


class Probe:
    """One wait's cheap checks. OCR runs at most once, after the tree has missed a text condition."""

    def __init__(self, window_title: str, app: str, text: str, role: str, allow_ocr: bool, min_ocr_confidence: float) -> None:
        self.window_title = window_title
        self.app = app
        self.text = text
        self.role = role
        self.kind = condition_kind(window_title, app, text, role)
        self.allow_ocr = allow_ocr
        self.min_ocr_confidence = min_ocr_confidence
        self.ocr_used = False

    def check(self) -> Hit | None:
        title = process = None
        if self.kind in ("window", "window+text"):
            found = find_window(self.window_title, self.app)
            if found is None:
                return None
            title, process = found
        node = None
        ocr_line = None
        if self.kind in ("text", "window+text"):
            node = find_ax(self.text, self.role)
            if node is None and self.allow_ocr and self.text.strip() and not self.ocr_used:
                self.ocr_used = True
                ocr_line = find_ocr(self.text, self.min_ocr_confidence)
            if node is None and ocr_line is None:
                return None
        if self.kind == "window":
            return Hit(kind="window", title=title, app=process)
        source = "ocr" if node is None else "ax"
        shown = ocr_line if node is None else node_text(node)
        shown_role = None if node is None else node.role_word
        return Hit(kind=self.kind, title=title, app=process, text=shown, role=shown_role, source=source)


def run_wait(
    window_title: str,
    app: str,
    text: str,
    role: str,
    timeout: float,
    poll: float,
    allow_ocr: bool,
    min_ocr_confidence: float,
) -> tuple[Hit | None, float]:
    """Block until the condition holds or `timeout` elapses. A cancel raises `Abort` at the next check.

    No condition is a pause of `timeout` seconds. The caller inspects the screen after this returns.
    """
    started = time.monotonic()
    kind = condition_kind(window_title, app, text, role)
    if kind == "duration":
        desktop.check_abort()
        if timeout > 0:
            desktop.sleep_watching(timeout)
        desktop.check_abort()
        return Hit(kind="duration"), time.monotonic() - started
    probe = Probe(window_title, app, text, role, allow_ocr, min_ocr_confidence)
    deadline = started + timeout
    while True:
        desktop.check_abort()
        hit = probe.check()
        if hit is not None:
            return hit, time.monotonic() - started
        now = time.monotonic()
        if now >= deadline:
            return None, now - started
        desktop.sleep_watching(min(poll, max(0.0, deadline - now)))
