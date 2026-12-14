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
