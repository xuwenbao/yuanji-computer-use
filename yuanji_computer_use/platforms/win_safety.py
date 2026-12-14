"""Pure Windows input-safety rules. No Win32 calls, so tests run off Windows."""

from __future__ import annotations

MEDIUM_INTEGRITY = 0x2000


def integrity_reason(own: int | None, target: int | None, target_name: str) -> str | None:
    """`forbidden` reason when the target is unsafe to drive, or None when it is allowed.

    Unreadable levels are refused: a UAC prompt and some system processes deny the token, and
    guessing Medium would send input at a desktop yuanji must not touch.
    """
    who = target_name.strip() or "the target process"
    if own is None or target is None:
        return f"target_unconfirmed: could not read the integrity of {who}"
    if target > own:
        return f"elevated_target: {who} is higher integrity than yuanji-computer-use"
    return None


def secure_desktop_reason(name: str | None) -> str | None:
    """`forbidden` reason when the input desktop is not the interactive Default desktop."""
    if name is None:
        return "secure_desktop: could not read the input desktop"
    if name != "Default":
        return f"secure_desktop: the input desktop is {name!r}, not Default"
    return None


def point_in_rect(point: tuple[float, float], rect: tuple[float, float, float, float]) -> bool:
    """Whether `point` sits inside `rect` as x, y, w, h. The right and bottom edges are outside."""
    x, y = point
    left, top, width, height = rect
    return left <= x < left + width and top <= y < top + height


def window_hit_reason(
    *,
    in_target_rect: bool,
    target_hwnd: int,
    target_pid: int,
    hit_hwnd: int,
    hit_pid: int,
    hit_title: str,
    hit_process: str,
) -> str | None:
    """`missed` reason when another process's window covers the click point.

    A point outside the target rect (taskbar, desktop) is not refused here. A hit that belongs to
    the same process (a menu, dropdown, or dialog) is allowed.
    """
    if not in_target_rect or not target_hwnd or not hit_hwnd:
        return None
    if hit_hwnd == target_hwnd or (target_pid and hit_pid == target_pid):
        return None
    title = (hit_title or "").strip() or "a window"
    process = (hit_process or "").strip() or "unknown"
    return f"covered by {title!r} ({process})"


ELEMENT_HIT_WALK = 60


def element_hit_reason(hit_chain: tuple, target_chain: tuple) -> str | None:
    """`missed` reason when UIA-from-point does not reach the target element.

    `hit_chain` and `target_chain` are ancestor ids from the element up, the element first.
    A hit that is an ancestor of the target is allowed (a list that contains the row). Empty
    chains cannot be judged and are not refused.
    """
    if not hit_chain or not target_chain:
        return None
    target_id, hit_id = target_chain[0], hit_chain[0]
    if target_id in hit_chain or hit_id in target_chain:
        return None
    return "the point is not on the target element"
