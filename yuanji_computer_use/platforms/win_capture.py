"""Pure rules for per-window screenshots. No Win32 calls, so tests run off Windows."""

from __future__ import annotations

from PIL import Image

BLACK_MAX = 16  # a PrintWindow of a DirectComposition surface is this dark, or darker


def effective_mode(mode: str, app: str | None, window_only: bool) -> str:
    """How to capture. Naming an app or `window_only` upgrades `screen` to `auto` so that window is used."""
    if mode == "screen" and (app or window_only):
        return "auto"
    return mode


def pick_capture_path(mode: str, foreground: bool, unobscured: bool) -> str:
    """`screen` full grab, `crop` the window from the grab, or `printwindow` off-screen."""
    if mode == "screen":
        return "screen"
    if mode == "window":
        return "printwindow"
    if foreground and unobscured:
        return "crop"
    return "printwindow"


def printwindow_accepted(ok: bool, black: bool, rect_changed: bool) -> bool:
    """Whether a PrintWindow result is usable. A black frame or a moved window is not."""
    return bool(ok) and not black and not rect_changed


def is_black_frame(image: Image.Image, limit: int = BLACK_MAX) -> bool:
    """Whether `image` is a DirectComposition / half-paint black fill."""
    rgb = image.convert("RGB")
    extrema = rgb.getextrema()
    if not extrema:
        return True
    return max(channel[1] for channel in extrema) <= limit


def rect_unchanged(
    before: tuple[float, float, float, float] | None, after: tuple[float, float, float, float] | None, slop: float = 1.0
) -> bool:
    """Whether the window stayed put across PrintWindow, within `slop` pixels."""
    if before is None or after is None:
        return False
    return all(abs(a - b) <= slop for a, b in zip(before, after, strict=True))


def crop_box(rect: tuple[float, float, float, float], screen: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Inclusive-exclusive crop box for `rect` (x, y, w, h) on a screen of `screen` size, or None if empty."""
    x, y, w, h = rect
    left = max(0, round(x))
    top = max(0, round(y))
    right = min(screen[0], round(x + w))
    bottom = min(screen[1], round(y + h))
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def compose_on_canvas(screen_size: tuple[int, int], pieces: list[tuple[Image.Image, tuple[int, int]]]) -> Image.Image:
    """Paste each `(image, origin)` onto a primary-screen-sized canvas so screen coordinates stay valid."""
    canvas = Image.new("RGB", screen_size, (0, 0, 0))
    for image, origin in pieces:
        canvas.paste(image, origin)
    return canvas


def capture_record(method: str, occluded_possible: bool, window_capture_failed: bool) -> dict:
    """What the capture child, inspect_screen, and run.json all report."""
    return {
        "method": method,
        "occluded_possible": bool(occluded_possible),
        "window_capture_failed": bool(window_capture_failed),
    }
