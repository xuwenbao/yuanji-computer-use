"""Esc stop listener: a ctypes-only process with a low-level keyboard hook.

The parent arms a named event while it is driving the machine. This process watches the stop key,
ignores keys stamped with the parent's `dwExtraInfo` marker, and sets a stop event. It never
swallows the key (real Esc still reaches the target app). It exits when the parent dies.

Windows silently drops a slow `WH_KEYBOARD_LL` hook; the parent pulses a rearm event so this
process installs a fresh one. `LLKHF_INJECTED` is not used: an RDP client's real keys are flagged
injected too.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_TIMER = 0x0113
WM_QUIT = 0x0012
VK_ESCAPE = 0x1B
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
EVENT_MODIFY_STATE = 0x0002
TIMER_MS = 50
PARENT_POLL_MS = 200

# Manual-reset named events, unique per parent pid so two yuanji processes do not share a stop.
STOP_EVENT = "Local\\jev-stop-{pid}"
ARM_EVENT = "Local\\jev-arm-{pid}"
REARM_EVENT = "Local\\jev-rearm-{pid}"
STATUS_FILE = "stop-listener.txt"

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010


class _Kbd(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_uint32),
        ("scanCode", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


def stop_vk(name: str) -> int | None:
    """The virtual key `CLICKER_STOP_KEY` names, or None when the listener is off."""
    key = (name or "").strip().lower()
    if key in ("", "off", "none", "false", "0"):
        return None
    if key in ("esc", "escape"):
        return VK_ESCAPE
    return None


def normalize_stop_key(name: str) -> str:
    """`esc` or `off`. Anything else is refused by settings, not guessed here."""
    return "off" if stop_vk(name) is None else "esc"


def event_names(parent_pid: int) -> tuple[str, str, str]:
    """Stop, arm, and rearm event names for `parent_pid`."""
    return STOP_EVENT.format(pid=parent_pid), ARM_EVENT.format(pid=parent_pid), REARM_EVENT.format(pid=parent_pid)


def should_signal(
    *,
    ncode: int,
    wparam: int,
    vk: int,
    extra_info: int,
    stop: int,
    marker: int,
    armed: bool,
) -> bool:
    """Whether this key-down should set the stop event.

    Own input carries `marker` in `dwExtraInfo` and is ignored. A key that is not the stop key,
    a key-up, a hook call Windows asked us to pass on (`ncode < 0`), or an unarmed listener is
    ignored. The injected flag is not consulted.
    """
    if ncode < 0 or not armed:
        return False
    if wparam not in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return False
    if vk != stop:
        return False
    return extra_info != marker


def swallow_stop_key() -> bool:
    """Whether the hook should eat the key. Owner decision: never; Esc reaches the target app."""
    return False


def owned_after_key(owned: frozenset[int], vk: int, flags: int) -> frozenset[int]:
    """Keys yuanji has down after this keyboard event. Unicode units are not virtual keys."""
    if not vk or flags & KEYEVENTF_UNICODE:
        return owned
    if flags & KEYEVENTF_KEYUP:
        return owned - {vk}
    return owned | {vk}


def owned_after_mouse(owned: frozenset[int], flags: int) -> frozenset[int]:
    """Mouse buttons yuanji has down after this mouse event, stored as their DOWN flags."""
    held = set(owned)
    if flags & MOUSEEVENTF_LEFTDOWN:
        held.add(MOUSEEVENTF_LEFTDOWN)
    if flags & MOUSEEVENTF_LEFTUP:
        held.discard(MOUSEEVENTF_LEFTDOWN)
    if flags & MOUSEEVENTF_RIGHTDOWN:
        held.add(MOUSEEVENTF_RIGHTDOWN)
    if flags & MOUSEEVENTF_RIGHTUP:
        held.discard(MOUSEEVENTF_RIGHTDOWN)
    return frozenset(held)


def release_mouse_flag(down: int) -> int:
    """The matching UP flag for a tracked mouse DOWN flag."""
    return {MOUSEEVENTF_LEFTDOWN: MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN: MOUSEEVENTF_RIGHTUP}[down]


def should_install_listener(jev_session: bool, vk: int | None) -> bool:
    """The child session has no physical keyboard; the controller installs the hook instead."""
    return vk is not None and not jev_session


def parse_args(argv: list[str]) -> tuple[int, int, int]:
    """`parent_pid`, `marker`, `stop_vk` from a listener command line (after the program name)."""
    if len(argv) < 4:
        raise SystemExit("stop-listener needs parent pid, marker, and virtual key")
    return int(argv[1]), int(argv[2]), int(argv[3])


def listener_command(executable: str, frozen: bool, parent_pid: int, marker: int, vk: int) -> list[str]:
    """How the parent starts this process. A frozen `clicker.exe` has no Python `-m`."""
    args = [str(parent_pid), str(marker), str(vk)]
    if frozen:
        return [executable, "stop-listener", *args]
    return [executable, "-m", "yuanji_computer_use.platforms.stop_listener", *args]


def status_text(stop_key: str, recorded: str | None) -> str:
    """One `clicker status` line for the listener. `recorded` is the file the parent last wrote."""
    if stop_key == "off":
        return "off"
    if not recorded:
        return "not started"
    return recorded


def _user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetWindowsHookExW.argtypes = (
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.HINSTANCE,
        wintypes.DWORD,
    )
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, ctypes.c_uint, ctypes.c_uint)
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = (wintypes.HWND, ctypes.c_size_t)
    user32.KillTimer.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = (ctypes.c_int,)
    user32.PostQuitMessage.restype = None
    return user32


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel.SetEvent.restype = wintypes.BOOL
    kernel.ResetEvent.argtypes = (wintypes.HANDLE,)
    kernel.ResetEvent.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    return kernel


def _event(kernel, name: str):
    handle = kernel.CreateEventW(None, True, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def run(parent_pid: int, marker: int, vk: int) -> None:
    """Install the hook and pump messages until the parent process exits."""
    user32 = _user32()
    kernel = _kernel32()
    stop_name, arm_name, rearm_name = event_names(parent_pid)
    stop_handle = _event(kernel, stop_name)
    arm_handle = _event(kernel, arm_name)
    rearm_handle = _event(kernel, rearm_name)
    parent = kernel.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, parent_pid)
    if not parent:
        raise ctypes.WinError(ctypes.get_last_error())

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    hook = ctypes.c_void_p()

    def proc(ncode, wparam, lparam):
        info = _Kbd.from_address(int(lparam))
        armed = kernel.WaitForSingleObject(arm_handle, 0) == WAIT_OBJECT_0
        if should_signal(
            ncode=int(ncode),
            wparam=int(wparam),
            vk=int(info.vkCode),
            extra_info=int(info.dwExtraInfo),
            stop=vk,
            marker=marker,
            armed=armed,
        ):
            kernel.SetEvent(stop_handle)
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    callback = HOOKPROC(proc)

    def install() -> None:
        if hook.value:
            user32.UnhookWindowsHookEx(hook)
            hook.value = None
        handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, callback, kernel.GetModuleHandleW(None), 0)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        hook.value = handle

    install()
    user32.SetTimer(None, 1, TIMER_MS, None)
    last_parent_check = 0
    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0):
            if msg.message == WM_TIMER:
                last_parent_check += TIMER_MS
                if last_parent_check >= PARENT_POLL_MS:
                    last_parent_check = 0
                    if kernel.WaitForSingleObject(parent, 0) == WAIT_OBJECT_0:
                        user32.PostQuitMessage(0)
                        continue
                if kernel.WaitForSingleObject(rearm_handle, 0) == WAIT_OBJECT_0:
                    kernel.ResetEvent(rearm_handle)
                    install()
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        user32.KillTimer(None, 1)
        if hook.value:
            user32.UnhookWindowsHookEx(hook)
        kernel.CloseHandle(parent)
        kernel.CloseHandle(stop_handle)
        kernel.CloseHandle(arm_handle)
        kernel.CloseHandle(rearm_handle)


def main(argv: list[str] | None = None) -> None:
    parent_pid, marker, vk = parse_args(argv if argv is not None else sys.argv)
    run(parent_pid, marker, vk)


if __name__ == "__main__":
    main()
