"""Windows adapter: synthetic input, app control, screen capture, and the focused UI Automation element.

Experimental. This is the only module that touches pywin32, UI Automation, or Win32 SendInput;
macos.py provides the same functions for macOS, and platform_adapter.py picks one.
The bounded tree walk itself lives in ax_walk.py, shared by both.

Once the process is per-monitor DPI aware (set below), Windows has no Retina-style point and pixel
split, so a screen point here already is a capture pixel. The pure rules (the role names, what counts
as pressable, which window belongs to an app, the input events) are plain functions, tested off Windows.
"""

from __future__ import annotations

import ctypes
import functools
import os
import secrets
import shutil
import subprocess
import sys
import time
import webbrowser
from contextlib import suppress
from pathlib import Path
from typing import ClassVar

import psutil
import pywintypes
import uiautomation as auto
import win32api
import win32con
import win32gui
import win32process
from PIL import Image, ImageGrab

from ..models import Abort, AxNode, ElementState, Field, Forbidden, Missed
from .ax_walk import AX_PRESS, AxAttrs, AxFacts, AxWalk, Frame
from .stop_listener import (
    STATUS_FILE,
    owned_after_key,
    owned_after_mouse,
    release_mouse_flag,
    should_install_listener,
    stop_vk,
)
from .uia_patterns import OPERATION_PATTERN, PATTERN_IDS
from .uia_roles import CONTROL_TYPE_TO_ROLE as CONTROL_TYPE_TO_ROLE
from .uia_roles import Roles
from .wheel import LINES_PER_NOTCH as LINES_PER_NOTCH
from .wheel import WHEEL_DELTA as WHEEL_DELTA
from .wheel import Wheel
from .win_capture import (
    capture_record,
    compose_on_canvas,
    crop_box,
    effective_mode,
    is_black_frame,
    pick_capture_path,
    printwindow_accepted,
    rect_unchanged,
)
from .win_safety import (
    ELEMENT_HIT_WALK,
    element_hit_reason,
    integrity_reason,
    point_in_rect,
    secure_desktop_reason,
    window_hit_reason,
)

with suppress(AttributeError, OSError):  # pre-8.1 Windows without shcore, or awareness set by the host process
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE

MIN_WINDOW_SIDE_PT = 50.0  # anything smaller is a palette or a shadow, not the window being worked in
EVENT_GAP = 0.04  # seconds between synthetic events, as on macOS
CLICK_TOLERANCE_PX = 1  # how far the cursor may land from its target before a click is refused

# The role table itself lives in uia_roles.py, shared with the WAA VM walk. The names below are
# re-exported so this module still answers `role_for` and `pressable`.

# The browsers the site catalog can open, by the name CLICKER_BROWSER gives and their executable.
# The frontmost app is reported by the same name, so the classifier sees one browser, not two.
BROWSER_EXES = {"Google Chrome": "chrome", "Microsoft Edge": "msedge", "Firefox": "firefox", "Brave Browser": "brave"}

# Virtual keys for the keys the actions press. macOS's Command becomes Control, except Command-[,
# a browser's Back, which is Alt-Left on Windows.
VK = {
    "return": 0x0D,
    "tab": 0x09,
    "escape": 0x1B,
    "delete": 0x2E,
    "[": 0xDB,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "pageup": 0x21,
    "pagedown": 0x22,
    "home": 0x24,
    "end": 0x23,
    "a": 0x41,
    "c": 0x43,
    "f": 0x46,
    "s": 0x53,
    "v": 0x56,
    "x": 0x58,
    "z": 0x5A,
    "space": 0x20,
    "backspace": 0x08,
    "f2": 0x71,
    "f5": 0x74,
    "start": 0x5B,  # VK_LWIN: the Start menu
    **{ch: ord(ch.upper()) for ch in "bdefghijklmnopqrtuwy"},
    **{d: ord(d) for d in "0123456789"},
}
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_ALT = 0x12
EXTENDED_KEYS = {0x2E, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x5B}  # Delete, the page keys, the arrows, and Start
COMMAND_CHORDS = {"[": (VK_ALT, VK["left"])}

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25
DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2
GA_ROOT = 2
GA_ROOTOWNER = 3


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _TokenMandatoryLabel(ctypes.Structure):
    _fields_ = [("Label", _SidAndAttributes)]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("mi", _MouseInput), ("ki", _KeyboardInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("u", _InputUnion)]


DRAG_STEPS = 8  # the button stays down across these moves, so a drop lands where the last one did

# An element accepts these directly, so a press lands on the control the app declared rather than
# on whatever pixel happens to sit at its center. Every one of them is best effort: the element may
# be dead, the app may refuse, and the bridge raises on both. False means "use synthetic input".


class WindowsDesktop:
    """The Windows desktop: input, windows, capture, and accessibility."""

    _integrity_cache: tuple[int, str | None] | None = None
    _element_hit_notes: ClassVar[list[str]] = []
    _marker_value: ClassVar[int | None] = None
    _owned_keys: ClassVar[set[int]] = set()
    _owned_buttons: ClassVar[set[int]] = set()
    _stop_proc: ClassVar[subprocess.Popen | None] = None
    _stop_warning: ClassVar[str | None] = None
    _stop_handles: ClassVar[tuple | None] = None
    _last_capture: ClassVar[dict | None] = None

    @staticmethod
    def exe_stem(name: str) -> str:
        """`Chrome.exe`, `chrome` and ` CHROME ` are one process name."""
        stem = name.strip().lower()
        return stem.removesuffix(".exe")

    @staticmethod
    def app_matches(app: str, process_name: str) -> bool:
        """Whether a process is the app a caller named: the executable itself, or a known browser by
        its product name. Exact, never a substring, and never by window title, so a Chrome tab named
        after an app is not that app."""
        wanted = WindowsDesktop.exe_stem(app)
        browsers = {name.lower(): exe for name, exe in BROWSER_EXES.items()}
        return WindowsDesktop.exe_stem(process_name) in {wanted, browsers.get(wanted, wanted)}

    @staticmethod
    def display_name(process_name: str) -> str:
        """The name to report for a process: a known browser by its product name, anything else as is."""
        stem = WindowsDesktop.exe_stem(process_name)
        return next((name for name, exe in BROWSER_EXES.items() if exe == stem), process_name)

    @staticmethod
    def key_events(key: str, command: bool = False) -> list[tuple[int, int]]:
        """(virtual key, flags) for pressing a key, with its modifiers held around it."""
        # `run` is the Run dialog: the Windows key held around R. It is not a key of its own.
        if key == "run" and not command:
            win = 0x5B  # VK_LWIN
            letter = VK["r"]
            return [
                (win, KEYEVENTF_EXTENDEDKEY),
                (letter, 0),
                (letter, KEYEVENTF_KEYUP),
                (win, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP),
            ]
        keys = COMMAND_CHORDS.get(key, (VK_CONTROL, VK[key])) if command else (VK[key],)
        down = [(vk, KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_KEYS else 0) for vk in keys]
        up = [(vk, flags | KEYEVENTF_KEYUP) for vk, flags in reversed(down)]
        return down + up

    @staticmethod
    def unicode_events(text: str) -> list[tuple[int, int]]:
        """(UTF-16 code unit, flags) for typing text as characters, not keys, so any script and any
        emoji arrive whatever the keyboard layout. A character outside the BMP is two units."""
        data = text.encode("utf-16-le")
        units = [int.from_bytes(data[i : i + 2], "little") for i in range(0, len(data), 2)]
        return [(unit, flags) for unit in units for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]

    @staticmethod
    def landed(target: tuple[int, int], actual: tuple[float, float]) -> bool:
        return abs(actual[0] - target[0]) <= CLICK_TOLERANCE_PX and abs(actual[1] - target[1]) <= CLICK_TOLERANCE_PX

    @staticmethod
    def placed_origin(
        rect: tuple[float, float, float, float], work: tuple[float, float, float, float]
    ) -> tuple[float, float] | None:
        """Where to move `rect` so it sits inside `work`, or None when it already does.

        Both are x, y, w, h. The size stays. A window larger than the work area keeps the work
        area's origin, so it still starts on the visible desktop instead of off to one side.
        """
        x, y, w, h = rect
        left, top, width, height = work
        nx = left if w > width else min(max(x, left), left + width - w)
        ny = top if h > height else min(max(y, top), top + height - h)
        if nx == x and ny == y:
            return None
        return nx, ny

    @staticmethod
    @functools.cache
    def _user32():
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendInput.argtypes = (ctypes.c_uint, ctypes.POINTER(_Input), ctypes.c_int)
        user32.SendInput.restype = ctypes.c_uint
        return user32

    @staticmethod
    def input_marker() -> int:
        """A per-process value stamped on `dwExtraInfo` so the Esc listener ignores our own keys."""
        if WindowsDesktop._marker_value is None:
            WindowsDesktop._marker_value = secrets.randbits(32) or 1
        return WindowsDesktop._marker_value

    @staticmethod
    def _track(event: _Input) -> None:
        """Remember keys and buttons this process has down, so a stop lifts only those."""
        if event.type == INPUT_KEYBOARD:
            WindowsDesktop._owned_keys = set(
                owned_after_key(frozenset(WindowsDesktop._owned_keys), int(event.u.ki.wVk), int(event.u.ki.dwFlags))
            )
        elif event.type == INPUT_MOUSE:
            WindowsDesktop._owned_buttons = set(
                owned_after_mouse(frozenset(WindowsDesktop._owned_buttons), int(event.u.mi.dwFlags))
            )

    @staticmethod
    def _send(event: _Input) -> None:
        """One synthetic event, then the same pause macOS leaves. A blocked event (a UAC prompt or the
        lock screen has the input desktop) raises rather than going missing."""
        WindowsDesktop._track(event)
        if WindowsDesktop._user32().SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input)) != 1:
            raise ctypes.WinError(ctypes.get_last_error())
        time.sleep(EVENT_GAP)

    @staticmethod
    def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> _Input:
        return _Input(
            type=INPUT_KEYBOARD,
            u=_InputUnion(ki=_KeyboardInput(wVk=vk, wScan=scan, dwFlags=flags, dwExtraInfo=WindowsDesktop.input_marker())),
        )

    @staticmethod
    def _mouse(flags: int, data: int = 0) -> _Input:
        return _Input(
            type=INPUT_MOUSE,
            u=_InputUnion(mi=_MouseInput(mouseData=data & 0xFFFFFFFF, dwFlags=flags, dwExtraInfo=WindowsDesktop.input_marker())),
        )

    @staticmethod
    def mouse_location() -> tuple[float, float]:
        x, y = win32api.GetCursorPos()
        return float(x), float(y)

    @staticmethod
    def check_abort() -> None:
        if os.environ.get("JEV_SESSION") == "1":
            from .windows_session import WindowsSession

            if WindowsSession.session_cancelled():
                raise Abort("the session was cancelled")
            return
        if WindowsDesktop._stop_signaled():
            WindowsDesktop._release_owned()
            raise Abort("stopped by the user (Esc)")

    @staticmethod
    def abort_hint() -> str:
        from ..config import Config

        return "Esc" if Config.settings().stop_key != "off" else "Ctrl-C"

    @staticmethod
    def arm_abort() -> None:
        WindowsDesktop._arm_stop(rearm=True)

    @staticmethod
    def disarm_abort() -> None:
        WindowsDesktop._set_armed(False)

    @staticmethod
    def stop_warning() -> str | None:
        return WindowsDesktop._stop_warning

    @staticmethod
    def listener_command() -> list[str]:
        """The Esc-listener child. A frozen `clicker.exe` has no Python `-m`, so it restarts itself."""
        from ..config import Config
        from .stop_listener import listener_command as argv_for_listener

        vk = stop_vk(Config.settings().stop_key) or VK["escape"]
        return argv_for_listener(
            sys.executable, bool(getattr(sys, "frozen", False)), os.getpid(), WindowsDesktop.input_marker(), vk
        )

    @staticmethod
    def _kernel32():
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
        kernel.CreateEventW.restype = ctypes.c_void_p
        kernel.SetEvent.argtypes = (ctypes.c_void_p,)
        kernel.SetEvent.restype = ctypes.c_int
        kernel.ResetEvent.argtypes = (ctypes.c_void_p,)
        kernel.ResetEvent.restype = ctypes.c_int
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        return kernel

    @staticmethod
    def _open_stop_events() -> tuple:
        if WindowsDesktop._stop_handles is not None:
            return WindowsDesktop._stop_handles
        from .stop_listener import event_names

        kernel = WindowsDesktop._kernel32()
        handles = tuple(kernel.CreateEventW(None, True, False, name) for name in event_names(os.getpid()))
        if not all(handles):
            raise ctypes.WinError(ctypes.get_last_error())
        WindowsDesktop._stop_handles = handles
        return handles

    @staticmethod
    def _stop_signaled() -> bool:
        handles = WindowsDesktop._stop_handles
        if not handles:
            return False
        return WindowsDesktop._kernel32().WaitForSingleObject(handles[0], 0) == 0

    @staticmethod
    def _set_armed(armed: bool) -> None:
        handles = WindowsDesktop._stop_handles
        if not handles:
            return
        kernel = WindowsDesktop._kernel32()
        if armed:
            kernel.SetEvent(handles[1])
        else:
            kernel.ResetEvent(handles[1])

    @staticmethod
    def _pulse_rearm() -> None:
        handles = WindowsDesktop._stop_handles
        if not handles:
            return
        WindowsDesktop._kernel32().SetEvent(handles[2])

    @staticmethod
    def _write_stop_status(text: str) -> None:
        try:
            from ..helper.home import Home

            path = Home.root() / STATUS_FILE
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError:
            return

    @staticmethod
    def _note_stop_warning(message: str) -> None:
        WindowsDesktop._stop_warning = message
        print(f"warning: {message}", flush=True)
        WindowsDesktop._write_stop_status(message)

    @staticmethod
    def _note_stop_ok() -> None:
        WindowsDesktop._stop_warning = None
        WindowsDesktop._write_stop_status("ok")

    @staticmethod
    def _ensure_stop_listener(vk: int) -> None:
        proc = WindowsDesktop._stop_proc
        if proc is not None and proc.poll() is None:
            WindowsDesktop._note_stop_ok()
            return
        if proc is not None:
            WindowsDesktop._note_stop_warning("Esc listener exited; input continues")
            WindowsDesktop._stop_proc = None
        WindowsDesktop._open_stop_events()
        spawned = subprocess.Popen(
            WindowsDesktop.listener_command(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        WindowsDesktop._stop_proc = spawned
        time.sleep(0.05)
        if spawned.poll() is not None:
            WindowsDesktop._stop_proc = None
            raise OSError("the Esc listener exited at once")
        WindowsDesktop._note_stop_ok()

    @staticmethod
    def _arm_stop(rearm: bool = True) -> None:
        """Start the Esc listener if needed, arm it, and reinstall its hook. Fail open on errors."""
        from ..config import Config

        vk = stop_vk(Config.settings().stop_key)
        if not should_install_listener(os.environ.get("JEV_SESSION") == "1", vk):
            return
        try:
            WindowsDesktop._ensure_stop_listener(vk or VK["escape"])
            WindowsDesktop._set_armed(True)
            if rearm:
                WindowsDesktop._pulse_rearm()
        except Exception as e:
            WindowsDesktop._note_stop_warning(f"Esc listener did not start ({e}); input continues")

    @staticmethod
    def _release_owned() -> None:
        """Lift only keys and buttons this process pressed and has not released."""
        keys = list(WindowsDesktop._owned_keys)
        buttons = list(WindowsDesktop._owned_buttons)
        WindowsDesktop._owned_keys.clear()
        WindowsDesktop._owned_buttons.clear()
        for vk in keys:
            flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_KEYS else 0)
            with suppress(Exception):
                WindowsDesktop._send(WindowsDesktop._key(vk=vk, flags=flags))
        for down in buttons:
            with suppress(Exception):
                WindowsDesktop._send(WindowsDesktop._mouse(release_mouse_flag(down)))

    @staticmethod
    def _begin_input() -> None:
        """Drop the per-call integrity cache so the next guard looks again, and arm the Esc stop."""
        WindowsDesktop._integrity_cache = None
        WindowsDesktop.arm_abort()
        WindowsDesktop.check_abort()

    @staticmethod
    def _own_integrity() -> int | None:
        return WindowsDesktop._process_integrity(os.getpid())

    @staticmethod
    def _guard_input(point: tuple[float, float] | None = None) -> None:
        """Refuse input aimed at a higher-integrity process, an unreadable one, or a secure desktop.

        Keyboard input (no point) uses the foreground window. Click, drag, and scroll use the window
        under the point. The integrity read is cached until `_begin_input`, so typing does not
        re-open the token for every character.
        """
        reason = secure_desktop_reason(WindowsDesktop._input_desktop_name())
        if reason:
            raise Forbidden(reason)
        if point is None:
            name, pid = WindowsDesktop.frontmost_app_and_pid()
        else:
            name, pid = WindowsDesktop.app_at(point)
        cached = WindowsDesktop._integrity_cache
        if cached is not None and cached[0] == pid:
            if cached[1]:
                raise Forbidden(cached[1])
            return
        reason = integrity_reason(WindowsDesktop._own_integrity(), WindowsDesktop._process_integrity(pid), name)
        WindowsDesktop._integrity_cache = (pid, reason)
        if reason:
            raise Forbidden(reason)

    @staticmethod
    def _input_desktop_name() -> str | None:
        """The desktop that currently receives input, or None when Windows will not say.

        OpenInputDesktop fails on the UAC secure desktop from a medium-integrity process, which is
        also "not Default".
        """
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.OpenInputDesktop.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.GetUserObjectInformationW.argtypes = (
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        )
        user32.GetUserObjectInformationW.restype = ctypes.c_int
        user32.CloseDesktop.argtypes = (ctypes.c_void_p,)
        user32.CloseDesktop.restype = ctypes.c_int
        handle = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(256)
            needed = ctypes.c_uint32()
            if not user32.GetUserObjectInformationW(handle, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
                return None
            return buf.value or None
        finally:
            user32.CloseDesktop(handle)

    @staticmethod
    def _process_integrity(pid: int) -> int | None:
        """The mandatory integrity RID of `pid`, or None when the process or its token cannot be opened."""
        if pid <= 0:
            return None
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel.CloseHandle.restype = ctypes.c_int
        adv.OpenProcessToken.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))
        adv.OpenProcessToken.restype = ctypes.c_int
        adv.GetTokenInformation.argtypes = (
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        )
        adv.GetTokenInformation.restype = ctypes.c_int
        adv.GetSidSubAuthorityCount.argtypes = (ctypes.c_void_p,)
        adv.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        adv.GetSidSubAuthority.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        adv.GetSidSubAuthority.restype = ctypes.POINTER(ctypes.c_uint32)
        process = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not process:
            return None
        try:
            token = ctypes.c_void_p()
            if not adv.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
                return None
            try:
                size = ctypes.c_uint32()
                adv.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(size))
                if not size.value:
                    return None
                buf = ctypes.create_string_buffer(size.value)
                if not adv.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buf, size.value, ctypes.byref(size)):
                    return None
                label = ctypes.cast(buf, ctypes.POINTER(_TokenMandatoryLabel)).contents
                sid = label.Label.Sid
                if not sid:
                    return None
                count = adv.GetSidSubAuthorityCount(sid).contents
                return int(adv.GetSidSubAuthority(sid, count - 1).contents)
            finally:
                kernel.CloseHandle(token)
        finally:
            kernel.CloseHandle(process)

    @staticmethod
    def _window_from_point(point: tuple[float, float]) -> int:
        """Top-level owner of the window at `point`, or 0 when there is none."""
        hwnd = int(win32gui.WindowFromPoint((round(point[0]), round(point[1]))) or 0)
        if not hwnd:
            return 0
        try:
            root = int(win32gui.GetAncestor(hwnd, GA_ROOTOWNER) or 0)
            if not root:
                root = int(win32gui.GetAncestor(hwnd, GA_ROOT) or 0)
        except pywintypes.error:
            return hwnd
        return root or hwnd

    @staticmethod
    def app_at(point: tuple[float, float]) -> tuple[str, int]:
        """Name and pid of the process that owns the window under `point`."""
        hwnd = WindowsDesktop._window_from_point(point)
        if not hwnd:
            return WindowsDesktop.frontmost_app_and_pid()
        pid = WindowsDesktop._window_pid(hwnd)
        return WindowsDesktop.display_name(WindowsDesktop._process_name(pid)), pid

    @staticmethod
    def _target_click_hwnd(app: str | None) -> int:
        """The window a click is aimed at: `app`'s top window, or the foreground one."""
        if app:
            hwnd = WindowsDesktop._find_window(app)
            return int(hwnd or 0)
        return int(win32gui.GetForegroundWindow() or 0)

    @staticmethod
    def _window_title(hwnd: int) -> str:
        if not hwnd:
            return ""
        try:
            return win32gui.GetWindowText(hwnd) or ""
        except pywintypes.error:
            return ""

    @staticmethod
    def _element_from_point(point: tuple[float, float]):
        try:
            return auto.ControlFromPoint(round(point[0]), round(point[1]))
        except Exception:
            return None

    @staticmethod
    def _element_parent(element):
        try:
            return element.GetParentControl()
        except Exception:
            return None

    @staticmethod
    def _element_id(element) -> tuple | None:
        try:
            ident = element.GetRuntimeId()
        except Exception:
            return None
        if not ident:
            return None
        return tuple(ident)

    @staticmethod
    def _element_chain(element, limit: int = ELEMENT_HIT_WALK) -> tuple:
        chain: list[tuple] = []
        seen: set[tuple] = set()
        current = element
        for _ in range(limit):
            if current is None:
                break
            ident = WindowsDesktop._element_id(current)
            if ident is None or ident in seen:
                break
            seen.add(ident)
            chain.append(ident)
            current = WindowsDesktop._element_parent(current)
        return tuple(chain)

    @staticmethod
    def _assert_click_point(point: tuple[float, float], app: str | None = None, ref=None) -> None:
        """Refuse a click that would land on another process's window, or (when enabled) the wrong element."""
        from ..config import Config

        target_hwnd = WindowsDesktop._target_click_hwnd(app)
        target_pid = WindowsDesktop._window_pid(target_hwnd) if target_hwnd else 0
        rect = WindowsDesktop._window_rect(target_hwnd) if target_hwnd else None
        in_rect = bool(rect) and point_in_rect(point, rect)
        hit_hwnd = WindowsDesktop._window_from_point(point)
        hit_pid = WindowsDesktop._window_pid(hit_hwnd) if hit_hwnd else 0
        reason = window_hit_reason(
            in_target_rect=in_rect,
            target_hwnd=target_hwnd,
            target_pid=target_pid,
            hit_hwnd=hit_hwnd,
            hit_pid=hit_pid,
            hit_title=WindowsDesktop._window_title(hit_hwnd),
            hit_process=WindowsDesktop._process_name(hit_pid),
        )
        if reason:
            raise Missed(reason)
        if ref is None:
            return
        mode = Config.settings().element_hit
        if mode == "off":
            return
        miss = element_hit_reason(
            WindowsDesktop._element_chain(WindowsDesktop._element_from_point(point)), WindowsDesktop._element_chain(ref)
        )
        if not miss:
            return
        if mode == "on":
            raise Missed(miss)
        WindowsDesktop._element_hit_notes.append(miss)
        print(f"element hit miss: {miss}", flush=True)

    @staticmethod
    def _cursor_after_move() -> tuple[float, float] | None:
        """Where the cursor is, or None when Windows refuses the read.

        A child session sometimes answers GetCursorPos with access denied. The click still goes
        where the move sent it; skipping the check is safer than stopping the run.
        """
        try:
            return WindowsDesktop.mouse_location()
        except pywintypes.error:
            return None

    @staticmethod
    def sleep_watching(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            WindowsDesktop.check_abort()
            time.sleep(0.1)

    @staticmethod
    def accessibility_trusted() -> bool:
        """Windows has no Accessibility permission gate; confirm UI Automation can reach the desktop instead."""
        try:
            return auto.GetRootControl() is not None
        except Exception:
            return False

    @staticmethod
    def _move(point: tuple[int, int]) -> None:
        win32api.SetCursorPos(point)
        time.sleep(EVENT_GAP)

    @staticmethod
    def click_at(
        point: tuple[float, float],
        button: str = "left",
        count: int = 1,
        modifier: str | None = None,
        app: str | None = None,
        ref: object | None = None,
    ) -> None:
        """Move, read back where the cursor landed, then press and release there.

        A cursor that did not reach the target (another desktop has the input, or the point is off
        every monitor) means the click would land somewhere unknown, so nothing is pressed. When
        Windows refuses the read, the check is skipped and the button is pressed at the point the
        move was sent to. `button` is left or right, `count` is 2 for a double-click, and `modifier`
        is `add` (Control) or `range` (Shift), held around the click and released even when the click
        fails. Integrity of the window under the point is checked first. `app` names the window the
        click should hit; `ref` is an accessibility element for the optional element-level check.
        """
        WindowsDesktop._begin_input()
        WindowsDesktop._assert_click_point(point, app=app, ref=ref)
        WindowsDesktop._guard_input(point)
        target = (round(point[0]), round(point[1]))
        WindowsDesktop._move(target)
        actual = WindowsDesktop._cursor_after_move()
        if actual is not None and not WindowsDesktop.landed(target, actual):
            raise Missed(f"the cursor went to {actual}, not {target}")
        if button == "left" and count == 1 and not modifier:
            WindowsDesktop._send(WindowsDesktop._mouse(MOUSEEVENTF_LEFTDOWN))
            WindowsDesktop._send(WindowsDesktop._mouse(MOUSEEVENTF_LEFTUP))
            return
        down, up = {
            "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        }[button]
        vk = {"add": VK_CONTROL, "range": VK_SHIFT}.get(modifier or "")
        if modifier and vk is None:
            raise ValueError(f"unknown modifier {modifier!r}")
        try:
            if vk is not None:
                WindowsDesktop._send(WindowsDesktop._key(vk=vk))
            for _ in range(count):
                WindowsDesktop._send(WindowsDesktop._mouse(down))
                WindowsDesktop._send(WindowsDesktop._mouse(up))
        finally:
            if vk is not None:
                WindowsDesktop._send(WindowsDesktop._key(vk=vk, flags=KEYEVENTF_KEYUP))

    @staticmethod
    def drag(start: tuple[float, float], end: tuple[float, float]) -> None:
        """Press at `start`, move to `end`, and release, including when a move in between fails.

        When Windows refuses to say where the cursor landed, the check is skipped and the button
        goes down at the point the move was sent to.
        """
        WindowsDesktop._begin_input()
        WindowsDesktop._guard_input(start)
        origin = (round(start[0]), round(start[1]))
        dest = (round(end[0]), round(end[1]))
        WindowsDesktop._move(origin)
        actual = WindowsDesktop._cursor_after_move()
        if actual is not None and not WindowsDesktop.landed(origin, actual):
            raise Missed(f"the cursor went to {actual}, not {origin}")
        WindowsDesktop._send(WindowsDesktop._mouse(MOUSEEVENTF_LEFTDOWN))
        try:
            for step in range(1, DRAG_STEPS + 1):
                x = round(origin[0] + (dest[0] - origin[0]) * step / DRAG_STEPS)
                y = round(origin[1] + (dest[1] - origin[1]) * step / DRAG_STEPS)
                WindowsDesktop._move((x, y))
        finally:
            WindowsDesktop._send(WindowsDesktop._mouse(MOUSEEVENTF_LEFTUP))

    @staticmethod
    def press(key: str, command: bool = False) -> None:
        WindowsDesktop._begin_input()
        WindowsDesktop._guard_input()
        for vk, flags in WindowsDesktop.key_events(key, command):
            WindowsDesktop._send(WindowsDesktop._key(vk=vk, flags=flags))

    @staticmethod
    def clipboard_files() -> tuple[str, ...]:
        """File names on the clipboard, without their directories. Empty when it holds no files."""
        import win32clipboard

        try:
            win32clipboard.OpenClipboard()
        except Exception:
            return ()
        try:
            if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_HDROP):
                return ()
            paths = win32clipboard.GetClipboardData(win32con.CF_HDROP)
        except Exception:
            return ()
        finally:
            win32clipboard.CloseClipboard()
        return tuple(Path(path).name for path in paths)

    @staticmethod
    def type_text(text: str) -> None:
        """One character at a time, checking abort between characters, never between down and up."""
        WindowsDesktop._begin_input()
        WindowsDesktop._guard_input()
        events = WindowsDesktop.unicode_events(text)
        for i in range(0, len(events), 2):
            WindowsDesktop.check_abort()
            WindowsDesktop._send(WindowsDesktop._key(scan=events[i][0], flags=events[i][1]))
            if i + 1 < len(events):
                WindowsDesktop._send(WindowsDesktop._key(scan=events[i + 1][0], flags=events[i + 1][1]))

    @staticmethod
    def clear_field() -> None:
        WindowsDesktop.press("a", command=True)
        WindowsDesktop.press("delete")

    @staticmethod
    def scroll(lines: int, at: tuple[float, float] | None = None) -> None:
        """Scroll the view under the cursor. Park it on `at`, or over the frontmost window."""
        WindowsDesktop._begin_input()
        WindowsDesktop._guard_input(at)
        center = at if at is not None else WindowsDesktop.frontmost_window_center()
        if center is not None:
            WindowsDesktop._move((round(center[0]), round(center[1])))
        WindowsDesktop._send(WindowsDesktop._mouse(MOUSEEVENTF_WHEEL, Wheel.wheel_delta(lines)))

    @staticmethod
    def unsigned_pid(raw: int) -> int:
        """A process id from the window manager. The API returns a DWORD, which arrives signed."""
        return int(raw) & 0xFFFFFFFF

    @staticmethod
    def _process_name(pid: int) -> str:
        if pid <= 0:
            return ""
        try:
            return psutil.Process(pid).name()
        except (psutil.Error, ValueError):
            return ""

    @staticmethod
    def _window_pid(hwnd: int) -> int:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return WindowsDesktop.unsigned_pid(pid)

    @staticmethod
    def frontmost_app() -> str:
        name, _ = WindowsDesktop.frontmost_app_and_pid()
        return name

    @staticmethod
    def frontmost_app_and_pid() -> tuple[str, int]:
        """Name and pid of the foreground window's process."""
        pid = WindowsDesktop.frontmost_pid()
        return WindowsDesktop.display_name(WindowsDesktop._process_name(pid)), pid

    @staticmethod
    def frontmost_pid() -> int:
        return WindowsDesktop._window_pid(WindowsDesktop._foreground_hwnd())

    @staticmethod
    def _foreground_hwnd() -> int:
        return int(win32gui.GetForegroundWindow() or 0)

    @staticmethod
    def _find_window(app: str) -> int | None:
        """The topmost visible, titled top-level window whose process is `app` (see app_matches)."""
        found: list[int] = []

        def visit(hwnd, _):  # returns None, so the enumeration runs to the end without raising
            titled = not found and win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd)
            if titled and WindowsDesktop.app_matches(app, WindowsDesktop._process_name(WindowsDesktop._window_pid(hwnd))):
                found.append(hwnd)

        win32gui.EnumWindows(visit, None)  # top of the z-order first
        return found[0] if found else None

    @staticmethod
    def list_windows() -> list[tuple[str, str, str]]:
        """Visible titled top-level windows as (id, title, process), frontmost first."""
        found: list[tuple[str, str, str]] = []

        def visit(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            process = WindowsDesktop._process_name(WindowsDesktop._window_pid(hwnd))
            if title and process:
                found.append((str(len(found) + 1), title, process))

        win32gui.EnumWindows(visit, None)
        return found

    @staticmethod
    def launch_app(name: str) -> None:
        """Start `name` with ShellExecute. No arguments and no shell, so the name cannot carry a command."""
        WindowsDesktop.check_abort()
        started = int(win32api.ShellExecute(0, "open", name, None, None, win32con.SW_SHOWNORMAL))
        if started <= 32:
            raise OSError(f"could not start {name}")

    @staticmethod
    def activate(app: str, timeout: float = 3.0) -> bool:
        """Bring an app's visible window to the front and confirm that window is the foreground one.

        A process name on the foreground window is not enough: the window may be restored off the
        desktop this session can show. A task-scheduler process is often refused `SetForegroundWindow`,
        so a momentary Alt is sent once to let this session accept the change.
        """
        hwnd = WindowsDesktop._find_window(app)
        if hwnd is None:
            return False
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        WindowsDesktop._move_into_work_area(hwnd)
        WindowsDesktop._claim_foreground(hwnd)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if win32gui.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.1)
        return win32gui.GetForegroundWindow() == hwnd

    @staticmethod
    def _work_area() -> tuple[float, float, float, float]:
        """The desktop's work area as x, y, w, h. The full screen stands in when Windows will not say."""
        rect = ctypes.wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return float(rect.left), float(rect.top), float(rect.right - rect.left), float(rect.bottom - rect.top)
        return 0.0, 0.0, float(win32api.GetSystemMetrics(0)), float(win32api.GetSystemMetrics(1))

    @staticmethod
    def _move_into_work_area(hwnd: int) -> None:
        try:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        except pywintypes.error:
            return
        origin = WindowsDesktop.placed_origin(
            (float(left), float(top), float(right - left), float(bottom - top)), WindowsDesktop._work_area()
        )
        if origin is None:
            return
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, int(origin[0]), int(origin[1]), 0, 0, win32con.SWP_NOSIZE)

    @staticmethod
    def _claim_foreground(hwnd: int) -> None:
        with suppress(Exception):
            win32gui.SetForegroundWindow(hwnd)
        if win32gui.GetForegroundWindow() == hwnd:
            return
        with suppress(Exception):
            WindowsDesktop._send(WindowsDesktop._key(VK_ALT))
        with suppress(Exception):
            win32gui.SetForegroundWindow(hwnd)
        with suppress(Exception):
            WindowsDesktop._send(WindowsDesktop._key(VK_ALT, flags=KEYEVENTF_KEYUP))

    @staticmethod
    def open_url(browser: str, url: str) -> bool:
        exe = next((exe for name, exe in BROWSER_EXES.items() if name.lower() == browser.strip().lower()), None)
        if exe and shutil.which(exe):
            subprocess.Popen([exe, url])
        else:
            webbrowser.open(url)
        return WindowsDesktop.activate(browser)

    @staticmethod
    def browser_url(browser: str) -> str | None:
        """The address bar's text, read through UI Automation. No AppleScript-style API exists for this
        on Windows, so it depends on the browser exposing an Edit control named for the address bar,
        which Chrome, Edge, and Firefox do. Chrome and Edge show it without the scheme."""
        hwnd = WindowsDesktop._find_window(browser)
        if hwnd is None:
            return None
        try:
            window = auto.ControlFromHandle(hwnd)
            edit = window.EditControl(searchDepth=20, RegexName="(?i)address")
            if not edit.Exists(0, 0):
                return None
            return WindowsDesktop._ui_value(edit) or None
        except Exception:
            return None

    @staticmethod
    def open_path(path: Path, as_text: bool = False) -> None:
        """Show a file to the user in its default app; a .txt already opens in the text editor."""
        os.startfile(path)

    @staticmethod
    def _window_rect(hwnd: int) -> tuple[float, float, float, float] | None:
        """A visible window's bounds, or None when it is missing or only a shadow."""
        try:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        except pywintypes.error:
            return None
        w, h = float(right - left), float(bottom - top)
        if w > MIN_WINDOW_SIDE_PT and h > MIN_WINDOW_SIDE_PT:
            return float(left), float(top), w, h
        return None

    @staticmethod
    def frontmost_window_bounds(pid: int | None = None) -> tuple[float, float, float, float] | None:
        """The foreground window's bounds as x, y, w, h in screen pixels.

        Pass the pid when the caller already has it, to confirm the foreground window still belongs
        to that process rather than one that grabbed focus since.
        """
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or (pid is not None and WindowsDesktop._window_pid(hwnd) != pid):
            return None
        return WindowsDesktop._window_rect(hwnd)

    @staticmethod
    def _focused_root() -> int:
        """The top-level window that holds the focused control, or 0 when focus cannot be read."""
        try:
            element = auto.GetFocusedControl()
        except Exception:
            return 0
        if element is None:
            return 0
        try:
            handle = int(getattr(element, "NativeWindowHandle", 0) or 0)
        except (TypeError, ValueError):
            return 0
        if not handle:
            return 0
        try:
            return int(win32gui.GetAncestor(handle, win32con.GA_ROOT) or 0)
        except pywintypes.error:
            return 0

    @staticmethod
    def _owned_popups(owner: int) -> list[int]:
        """Visible top-level windows owned by `owner` (menus, dropdowns)."""
        found: list[int] = []

        def visit(hwnd, _):
            try:
                if win32gui.GetWindow(hwnd, win32con.GW_OWNER) == owner and win32gui.IsWindowVisible(hwnd):
                    found.append(int(hwnd))
            except pywintypes.error:
                pass
            return True

        win32gui.EnumWindows(visit, None)
        return found

    @staticmethod
    def _popup_hwnds(pid: int | None) -> list[int]:
        """Owned top-level windows of the foreground window, plus the focused control's own root.

        A menu that opens beside the window is a separate window. Both kinds have to be visible, belong
        to the same process, and be large enough not to be a shadow.
        """
        foreground = win32gui.GetForegroundWindow()
        if not foreground:
            return []
        owner_pid = WindowsDesktop._window_pid(foreground)
        if pid is not None and owner_pid != pid:
            return []
        found: list[int] = []
        seen = {foreground}

        def consider(hwnd: int) -> None:
            if not hwnd or hwnd in seen or not win32gui.IsWindowVisible(hwnd):
                return
            if WindowsDesktop._window_pid(hwnd) != owner_pid or WindowsDesktop._window_rect(hwnd) is None:
                return
            seen.add(hwnd)
            found.append(hwnd)

        def visit(hwnd, _lparam) -> bool:
            try:
                if win32gui.GetWindow(hwnd, win32con.GW_OWNER) == foreground:
                    consider(hwnd)
            except pywintypes.error:
                pass
            return True

        win32gui.EnumWindows(visit, None)
        consider(WindowsDesktop._focused_root())
        return found

    @staticmethod
    def owned_popup_bounds(pid: int | None = None) -> tuple[tuple[float, float, float, float], ...]:
        """Those popups as x, y, w, h in screen pixels. Empty when the foreground window is not this process."""
        return tuple(rect for hwnd in WindowsDesktop._popup_hwnds(pid) if (rect := WindowsDesktop._window_rect(hwnd)) is not None)

    @staticmethod
    def frontmost_window_center(pid: int | None = None) -> tuple[float, float] | None:
        """Center of the frontmost app's topmost on-screen window, in screen pixels."""
        bounds = WindowsDesktop.frontmost_window_bounds(pid)
        if bounds is None:
            return None
        x, y, w, h = bounds
        return x + w / 2, y + h / 2

    @staticmethod
    def has_menu_bar() -> bool:
        """Windows has no strip above every window. The taskbar is part of whichever window it belongs to."""
        return False

    @staticmethod
    def _grab_screen() -> Image.Image:
        return ImageGrab.grab().convert("RGB")

    @staticmethod
    def capture_info() -> dict | None:
        return WindowsDesktop._last_capture

    @staticmethod
    def _dwm_bounds(hwnd: int) -> tuple[float, float, float, float] | None:
        """The DWM extended frame as x, y, w, h, or None when DWM will not say."""
        if not hwnd:
            return None
        rect = ctypes.wintypes.RECT()
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmGetWindowAttribute.argtypes = (
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
        )
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
        if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)):  # DWMWA_EXTENDED_FRAME_BOUNDS
            return None
        w, h = float(rect.right - rect.left), float(rect.bottom - rect.top)
        if w <= 0 or h <= 0:
            return None
        return float(rect.left), float(rect.top), w, h

    @staticmethod
    def _print_window(hwnd: int) -> Image.Image | None:
        """The window as PrintWindow(PW_RENDERFULLCONTENT) sees it, or None when that fails."""
        import win32ui

        rect = WindowsDesktop._dwm_bounds(hwnd) or WindowsDesktop._window_rect(hwnd)
        if rect is None:
            return None
        width, height = max(1, round(rect[2])), max(1, round(rect[3]))
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        src = win32ui.CreateDCFromHandle(hwnd_dc)
        mem = src.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(src, width, height)
        mem.SelectObject(bitmap)
        try:
            user32 = WindowsDesktop._user32()
            user32.PrintWindow.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
            user32.PrintWindow.restype = ctypes.c_int
            ok = user32.PrintWindow(hwnd, mem.GetSafeHdc(), 2)  # PW_RENDERFULLCONTENT
            if not ok:
                return None
            info = bitmap.GetInfo()
            bits = bitmap.GetBitmapBits(True)
            return Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bits, "raw", "BGRX", 0, 1).copy()
        except Exception:
            return None
        finally:
            win32gui.DeleteObject(bitmap.GetHandle())
            mem.DeleteDC()
            src.DeleteDC()
            win32gui.ReleaseDC(hwnd, hwnd_dc)

    @staticmethod
    def _window_unobscured(hwnd: int) -> bool:
        rect = WindowsDesktop._window_rect(hwnd) or WindowsDesktop._dwm_bounds(hwnd)
        if not rect:
            return False
        hit = WindowsDesktop._window_from_point((rect[0] + rect[2] / 2, rect[1] + rect[3] / 2))
        return bool(hit) and (hit == hwnd or WindowsDesktop._window_pid(hit) == WindowsDesktop._window_pid(hwnd))

    @staticmethod
    def screenshot(app: str | None = None, window_only: bool = False) -> Image.Image:
        """The primary monitor, or a window composited onto a primary-sized canvas.

        `app` names a window to capture without activating it. `window_only` forces the window path
        even when `CLICKER_CAPTURE` is `screen`.
        """
        from ..config import Config

        screen = WindowsDesktop._grab_screen()
        info = capture_record("screen", False, False)
        mode = effective_mode(Config.settings().capture, app, window_only)
        path = pick_capture_path(mode, False, False)
        hwnd = 0
        if path != "screen":
            if app:
                found = WindowsDesktop._find_window(app)
                hwnd = int(found or 0)
            else:
                hwnd = WindowsDesktop._foreground_hwnd()
            if not hwnd:
                info = capture_record("screen", False, True)
                WindowsDesktop._last_capture = info
                return screen
            foreground = WindowsDesktop._foreground_hwnd() == hwnd
            path = pick_capture_path(mode, foreground, WindowsDesktop._window_unobscured(hwnd))
        if path == "screen":
            WindowsDesktop._last_capture = info
            return screen
        rect = WindowsDesktop._dwm_bounds(hwnd) or WindowsDesktop._window_rect(hwnd)
        window_img = None
        method = path
        occluded = False
        failed = False
        if path == "crop" and rect:
            box = crop_box(rect, screen.size)
            window_img = screen.crop(box) if box else None
            method = "crop"
        if path == "printwindow":
            before = rect
            window_img = WindowsDesktop._print_window(hwnd)
            after = WindowsDesktop._dwm_bounds(hwnd) or WindowsDesktop._window_rect(hwnd)
            black = window_img is not None and is_black_frame(window_img)
            if printwindow_accepted(window_img is not None, black, not rect_unchanged(before, after)):
                method = "printwindow"
                rect = after or before
            else:
                failed = True
                occluded = True
                method = "crop"
                rect = after or before
                box = crop_box(rect, screen.size) if rect else None
                window_img = screen.crop(box) if box else None
        if window_img is None or rect is None:
            info = capture_record("screen", occluded, True)
            WindowsDesktop._last_capture = info
            return screen
        pieces = [(window_img, (round(rect[0]), round(rect[1])))]
        for popup in WindowsDesktop._owned_popups(hwnd):
            pop_rect = WindowsDesktop._window_rect(popup) or WindowsDesktop._dwm_bounds(popup)
            if not pop_rect:
                continue
            box = crop_box(pop_rect, screen.size)
            if box:
                pieces.append((screen.crop(box), (round(pop_rect[0]), round(pop_rect[1]))))
        composed = compose_on_canvas(screen.size, pieces)
        WindowsDesktop._last_capture = capture_record(method, occluded, failed)
        return composed

    @staticmethod
    def display_scale(image: Image.Image) -> float:
        """Per-monitor DPI awareness keeps every coordinate in physical pixels, so a screen point
        already is a capture pixel; unlike macOS, there is no separate points-vs-pixels scale."""
        return 1.0

    @staticmethod
    def capture_command(png: str, browser: str, app: str = "", window_only: bool = False) -> list[str]:
        """The screenshot child. A frozen `clicker.exe` has no Python `-m`, so it restarts itself."""
        if getattr(sys, "frozen", False):
            command = [sys.executable, "capture-proc", png, browser]
        else:
            command = [sys.executable, "-m", "yuanji_computer_use.platforms.capture_proc", png, browser]
        if app or window_only:
            command += [app, "1" if window_only else "0"]
        return command

    @staticmethod
    def read_capture(
        browser: str,
        shot_wait: float,
        detail_wait: float,
        timing: dict | None = None,
        app: str | None = None,
        window_only: bool = False,
    ):
        """Screenshot, focused control, and address bar from a process this one can kill.

        The screenshot is kept when the later read does not return. No screenshot raises CaptureTimeout.
        The call stays off this thread, so a stuck UI Automation call cannot be delivered back here.
        """
        import tempfile
        import threading

        from .bound import Bound, CaptureLines, SilentEvent

        folder = tempfile.mkdtemp(prefix="jev-capture-")
        png = os.path.join(folder, "shot.png")
        shot, done = SilentEvent(), SilentEvent()
        lines = CaptureLines(shot, done)
        proc = subprocess.Popen(
            WindowsDesktop.capture_command(png, browser, app or "", window_only),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        def pump() -> None:
            if proc.stdout is None:
                return
            for line in proc.stdout:
                lines.feed(line)

        threading.Thread(target=pump, name="jev-capture", daemon=True).start()
        try:
            got_shot, got_detail = Bound.await_capture(
                shot, done, shot_wait, detail_wait, lambda: WindowsDesktop._stop_process(proc)
            )
            image = None
            if got_shot and os.path.exists(png):
                with Image.open(png) as opened:
                    image = opened.convert("RGB")
            found, field_data, url, capture = Bound.assemble_capture(
                got_shot, lines.detail if got_detail else None, image, timing
            )
            WindowsDesktop._last_capture = capture
            field = None if field_data is None else Field(**field_data)
            return found, field, url
        finally:
            WindowsDesktop._stop_process(proc)
            shot.close()
            done.close()
            shutil.rmtree(folder, ignore_errors=True)

    @staticmethod
    def _stop_process(proc) -> None:
        with suppress(OSError):
            proc.kill()
        with suppress(Exception):
            proc.wait(timeout=2)

    @staticmethod
    def _pattern(element, pattern_id):
        """A UI Automation pattern, or None when the element does not support it or has died."""
        try:
            return element.GetPattern(pattern_id)
        except Exception:
            return None

    @staticmethod
    def _ui_value(element) -> str | None:
        pattern = WindowsDesktop._pattern(element, auto.PatternId.ValuePattern)
        try:
            return pattern.Value if pattern is not None else None
        except Exception:
            return None

    @staticmethod
    def _ui_placeholder(element) -> str:
        legacy = WindowsDesktop._pattern(element, auto.PatternId.LegacyIAccessiblePattern)
        try:
            return (legacy.Description or "") if legacy is not None else ""
        except Exception:
            return ""

    @staticmethod
    def _ui_default_action(element) -> str:
        legacy = WindowsDesktop._pattern(element, auto.PatternId.LegacyIAccessiblePattern)
        try:
            return (legacy.DefaultAction or "") if legacy is not None else ""
        except Exception:
            return ""

    @staticmethod
    def _legacy_state(element) -> int | None:
        """The LegacyIAccessible state, or None when the control does not say."""
        legacy = WindowsDesktop._pattern(element, auto.PatternId.LegacyIAccessiblePattern)
        if legacy is None:
            return None
        try:
            return int(legacy.State)
        except Exception:
            return None

    @staticmethod
    def focused_field() -> Field | None:
        try:
            element = auto.GetFocusedControl()
        except Exception:
            return None
        if element is None:
            return None
        frame = WindowsDesktop._ui_frame(element)
        x, y, w, h = frame if frame is not None else (0.0, 0.0, 0.0, 0.0)
        return Field(
            role=Roles.focused_role(getattr(element, "ControlTypeName", ""), WindowsDesktop._legacy_state(element)),
            label=(getattr(element, "Name", "") or "").strip(),
            placeholder=WindowsDesktop._ui_placeholder(element),
            value=WindowsDesktop._ui_value(element) or "",
            x=x,
            y=y,
            w=w,
            h=h,
            ref=element,
        )

    @staticmethod
    def ax_press(ref) -> bool:
        """Invoke an element, or run its named legacy default action: the same rule as `pressable`."""
        invoke = WindowsDesktop._pattern(ref, auto.PatternId.InvokePattern)
        try:
            if invoke is not None:
                invoke.Invoke()
                return True
            if WindowsDesktop._ui_default_action(ref).strip():
                WindowsDesktop._pattern(ref, auto.PatternId.LegacyIAccessiblePattern).DoDefaultAction()
                return True
        except Exception:
            pass
        return False

    @staticmethod
    def ax_focus(ref) -> bool:
        """Give an element the keyboard focus."""
        try:
            return bool(ref.SetFocus())
        except Exception:
            return False

    @staticmethod
    def ax_set_value(ref, text: str) -> bool:
        """Write an element's value. A read-only or unwilling element reports an error."""
        pattern = WindowsDesktop._pattern(ref, auto.PatternId.ValuePattern)
        try:
            return pattern is not None and bool(pattern.SetValue(text))
        except Exception:
            return False

    @staticmethod
    def ax_value(ref) -> str | None:
        """An element's value, when it has a textual one."""
        return WindowsDesktop._ui_value(ref)

    @staticmethod
    def _pattern_id(name: str):
        """A UI Automation pattern id. Tests replace this; the real ids live on the stubbed module."""
        return getattr(auto.PatternId, name)

    @staticmethod
    def _document_text(element) -> str | None:
        """The whole document a text control holds, or None when it has no TextPattern."""
        pattern = WindowsDesktop._pattern(element, WindowsDesktop._pattern_id("TextPattern"))
        if pattern is None:
            return None
        try:
            text = pattern.DocumentRange.GetText(-1)
        except Exception:
            return None
        if isinstance(text, tuple):
            text = text[0]
        text = text or ""
        return text if str(text).strip() else None

    @staticmethod
    def element_text(ref) -> str | None:
        """The control's own text: the document range first, then its value. None when it has neither."""
        WindowsDesktop.check_abort()
        if ref is None:
            return None
        document = WindowsDesktop._document_text(ref)
        if document:
            return document
        pattern = WindowsDesktop._pattern(ref, WindowsDesktop._pattern_id("ValuePattern"))
        try:
            value = pattern.Value if pattern is not None else None
        except Exception:
            value = None
        return value or None

    @staticmethod
    def ax_operate(ref, operation: str, value: str | None = None) -> bool:
        """Run one UIA operation. False when the element does not support it or refuses it."""
        WindowsDesktop.check_abort()
        pattern_name = OPERATION_PATTERN.get(operation)
        if pattern_name is None:
            return False
        pattern = WindowsDesktop._pattern(ref, PATTERN_IDS[pattern_name])
        if pattern is None:
            return False
        try:
            if operation == "toggle":
                pattern.Toggle()
            elif operation == "select":
                pattern.Select()
            elif operation == "add_select":
                pattern.AddToSelection()
            elif operation == "expand_toggle":
                if int(getattr(pattern, "ExpandCollapseState", 0)) == 0:
                    pattern.Expand()
                else:
                    pattern.Collapse()
            elif operation == "scroll_into_view":
                pattern.ScrollIntoView()
            elif operation == "set_range":
                number = float(value) if value is not None else None
                if number is None:
                    return False
                low, high = float(pattern.Minimum), float(pattern.Maximum)
                if number < low or number > high:
                    return False
                pattern.SetValue(number)
                return abs(float(pattern.Value) - number) < 1e-3
            else:
                return False
        except Exception:
            return False
        return True

    @staticmethod
    def element_state(ref) -> ElementState | None:
        """Whether this element is still there, on screen, and enabled. None when it cannot be asked."""
        return WindowsDesktop.read_uia_state(ref)

    @staticmethod
    def element_frame(ref) -> Frame | None:
        """The element's box in screen pixels, read now. None when it cannot be read.

        The box captured with the screen is where the element was then. After ScrollIntoView the
        element may have moved, and only this read knows the place a click would land.
        """
        if ref is None:
            return None
        WindowsDesktop.check_abort()
        return WindowsDesktop._ui_frame(ref)

    @staticmethod
    def read_uia_state(element) -> ElementState | None:
        """The same facts from an element or a stand-in. A dead element, or one that raises, is unknown."""
        if element is None:
            return None
        try:
            offscreen = bool(element.IsOffscreen)
            try:
                enabled = bool(element.IsEnabled)
            except Exception:
                enabled = None
        except Exception:
            return None
        return ElementState(True, not offscreen, enabled)

    @staticmethod
    def _ui_children(element) -> list:
        try:
            return list(element.GetChildren())
        except Exception:
            return []

    @staticmethod
    def _ui_frame(element) -> Frame | None:
        try:
            rect = element.BoundingRectangle
        except Exception:
            return None
        if rect is None:
            return None
        return float(rect.left), float(rect.top), float(rect.width()), float(rect.height())

    @staticmethod
    def _ui_attrs(element) -> AxAttrs:
        """Role, label, and frame. A writable document is a text area, the same rule as the focused field.

        `role_for` has no Document control: a web page is read-only and is not a control, while Notepad's
        editor is, and it is the element whose text a later read has to ask for.
        """
        label = (getattr(element, "Name", "") or "").strip()
        name = getattr(element, "ControlTypeName", "") or ""
        role = (
            Roles.focused_role(name, WindowsDesktop._legacy_state(element)) if name == "DocumentControl" else Roles.role_for(name)
        )
        return AxAttrs(role, label, WindowsDesktop._ui_frame(element))

    @staticmethod
    def _toggle_state(element) -> bool | None:
        pattern = WindowsDesktop._pattern(element, PATTERN_IDS["toggle"])
        try:
            return bool(int(pattern.ToggleState)) if pattern is not None else None
        except Exception:
            return None

    @staticmethod
    def _expand_state(element) -> bool | None:
        pattern = WindowsDesktop._pattern(element, PATTERN_IDS["expand_collapse"])
        try:
            # 0 is collapsed. Anything expanded counts as open.
            return int(pattern.ExpandCollapseState) != 0 if pattern is not None else None
        except Exception:
            return None

    @staticmethod
    def _range_bounds(element) -> tuple[float | None, float | None]:
        pattern = WindowsDesktop._pattern(element, PATTERN_IDS["range_value"])
        try:
            return (float(pattern.Minimum), float(pattern.Maximum)) if pattern is not None else (None, None)
        except Exception:
            return None, None

    @staticmethod
    def ax_selected(ref) -> bool | None:
        """Whether this element is in the selection now. None when it cannot say."""
        if ref is None:
            return None
        WindowsDesktop.check_abort()
        return WindowsDesktop._selected(ref)

    @staticmethod
    def _selected(element) -> bool | None:
        """Whether a list row is in the selection. None when it has no SelectionItem pattern."""
        pattern = WindowsDesktop._pattern(element, PATTERN_IDS["selection_item"])
        try:
            return bool(pattern.IsSelected) if pattern is not None else None
        except Exception:
            return None

    @staticmethod
    def _writable(element) -> bool | None:
        pattern = WindowsDesktop._pattern(element, PATTERN_IDS["value"])
        try:
            return (not bool(pattern.IsReadOnly)) if pattern is not None else None
        except Exception:
            return None

    @staticmethod
    def _ui_actions(element) -> AxFacts:
        """Pressability, the operations the element supports, and the state a click needs to see."""
        names: list[str] = []
        for name, pattern_id in PATTERN_IDS.items():
            if WindowsDesktop._pattern(element, pattern_id) is not None:
                names.append(name)
        has_invoke = "invoke" in names
        if Roles.pressable(has_invoke, "" if has_invoke else WindowsDesktop._ui_default_action(element)):
            names.insert(0, AX_PRESS)
        try:
            enabled: bool | None = bool(element.IsEnabled)
        except Exception:
            enabled = None
        low, high = WindowsDesktop._range_bounds(element)
        return AxFacts(
            tuple(dict.fromkeys(names)),
            enabled,
            WindowsDesktop._toggle_state(element),
            WindowsDesktop._expand_state(element),
            WindowsDesktop._ui_value(element),
            low,
            high,
            WindowsDesktop._writable(element),
            WindowsDesktop._selected(element),
        )

    @staticmethod
    def actionable_elements(pid: int, display_w_pt: float, display_h_pt: float) -> tuple[list[AxNode], list[AxNode], bool]:
        """Labelled controls of the foreground window and its popups, in screen pixels, and the pressable
        off-screen ones. Best effort: a window that refuses UI Automation, or belongs to a different
        process, or has none, yields nothing. A popup that refuses is skipped; the others are still walked."""
        hwnd = win32gui.GetForegroundWindow()
        if WindowsDesktop._window_pid(hwnd) != pid:
            return [], [], False
        found: list[AxNode] = []
        hidden: list[AxNode] = []
        capped = False
        for root_hwnd in (hwnd, *WindowsDesktop._popup_hwnds(pid)):
            try:
                root = auto.ControlFromHandle(root_hwnd)
            except Exception:
                continue
            nodes, off, cut = AxWalk.walk_actionable(
                root,
                WindowsDesktop._ui_children,
                WindowsDesktop._ui_attrs,
                WindowsDesktop._ui_actions,
                display_w_pt,
                display_h_pt,
            )
            found.extend(nodes)
            hidden.extend(off)
            capped = capped or cut
        return found, hidden, capped
