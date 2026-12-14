"""The Windows adapter's pure rules. Nothing here touches Windows, so it runs everywhere."""

import ctypes

import pytest
from PIL import Image

from yuanji_computer_use.models import ROLE_WORDS, TEXT_ROLES, Abort, Forbidden, Missed
from yuanji_computer_use.platforms import windows
from yuanji_computer_use.platforms.uia_roles import Roles
from yuanji_computer_use.platforms.wheel import Wheel
from yuanji_computer_use.platforms.windows import KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, WindowsDesktop

# Captured before the machine guard replaces it.
_ELEMENT_TEXT = windows.WindowsDesktop.element_text
_GUARD_INPUT = windows.WindowsDesktop._guard_input
_ASSERT_CLICK = windows.WindowsDesktop._assert_click_point
_ARM_STOP = windows.WindowsDesktop._arm_stop
_SCREENSHOT = windows.WindowsDesktop.screenshot

# ------------------------------------------------------------------ roles


def test_control_types_map_onto_the_roles_the_shared_code_knows():
    assert Roles.role_for("ButtonControl") == "AXButton"
    assert Roles.role_for("HyperlinkControl") == "AXLink"
    assert Roles.role_for("EditControl") in TEXT_ROLES  # a focused edit box is a text field
    assert Roles.role_for("ComboBoxControl") in TEXT_ROLES
    assert Roles.role_for("TextControl") == "AXStaticText"  # where a list row's label is recovered from
    assert Roles.focused_role("DocumentControl") == "AXTextArea"  # Notepad's editor, when its state is unreadable
    assert Roles.focused_role("DocumentControl", 0) == "AXTextArea"
    assert Roles.focused_role("DocumentControl", 0x40) == ""  # a read-only document, such as a web page


def test_a_writable_document_is_a_text_area_for_the_walk(monkeypatch):
    monkeypatch.setattr(windows.WindowsDesktop, "_legacy_state", staticmethod(lambda element: 0))
    monkeypatch.setattr(windows.WindowsDesktop, "_ui_frame", staticmethod(lambda element: (1.0, 2.0, 300.0, 200.0)))
    attrs = windows.WindowsDesktop._ui_attrs(type("El", (), {"Name": "文本编辑器", "ControlTypeName": "DocumentControl"})())
    assert attrs.role == "AXTextArea" and attrs.label == "文本编辑器"


def test_a_read_only_document_stays_out_of_the_walk(monkeypatch):
    monkeypatch.setattr(windows.WindowsDesktop, "_legacy_state", staticmethod(lambda element: 0x40))
    monkeypatch.setattr(windows.WindowsDesktop, "_ui_frame", staticmethod(lambda element: (0.0, 0.0, 10.0, 10.0)))
    attrs = windows.WindowsDesktop._ui_attrs(type("El", (), {"Name": "Example", "ControlTypeName": "DocumentControl"})())
    assert attrs.role == ""


def test_an_unknown_control_type_has_no_role():
    assert Roles.role_for("PaneControl") == ""
    assert Roles.role_for("") == ""


def test_every_mapped_control_role_has_a_word_or_is_structural():
    structural = {"AXGroup", "AXStaticText", "AXIncrementor"}
    assert {role for role in windows.CONTROL_TYPE_TO_ROLE.values()} - set(ROLE_WORDS) <= structural


# ------------------------------------------------------------------ what is pressable


def test_an_invoke_pattern_is_pressable():
    assert Roles.pressable(True, "")


def test_a_legacy_default_action_is_pressable():
    assert Roles.pressable(False, "Press")
    assert Roles.pressable(False, "Jump")


def test_the_legacy_pattern_alone_is_not_pressable():
    """Almost every element carries LegacyIAccessible; without a named action it is not a control."""
    assert not Roles.pressable(False, "")
    assert not Roles.pressable(False, "   ")


# ------------------------------------------------------------------ which window is the app


def test_a_checkout_starts_the_capture_module(monkeypatch):
    monkeypatch.delattr(windows.sys, "frozen", raising=False)
    monkeypatch.setattr(windows.sys, "executable", r"C:\Python\python.exe")
    assert windows.WindowsDesktop.capture_command("shot.png", "") == [
        r"C:\Python\python.exe",
        "-m",
        "yuanji_computer_use.platforms.capture_proc",
        "shot.png",
        "",
    ]


def test_a_frozen_build_restarts_itself_for_the_screenshot(monkeypatch):
    monkeypatch.setattr(windows.sys, "frozen", True, raising=False)
    monkeypatch.setattr(windows.sys, "executable", r"C:\Programs\clicker\clicker.exe")
    assert windows.WindowsDesktop.capture_command("shot.png", "chrome") == [
        r"C:\Programs\clicker\clicker.exe",
        "capture-proc",
        "shot.png",
        "chrome",
    ]


def test_the_frozen_entry_peels_the_capture_command_off_argv():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[1] / "packaging" / "windows" / "clicker_entry.py"
    spec = importlib.util.spec_from_file_location("jev_entry_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.capture_arguments(["clicker.exe", "capture-proc", "shot.png", "chrome"]) == [
        "clicker.exe",
        "shot.png",
        "chrome",
    ]
    assert module.capture_arguments(["clicker.exe", "mcp"]) is None
    assert module.listener_arguments(["clicker.exe", "stop-listener", "1", "2", "27"]) == [
        "clicker.exe",
        "1",
        "2",
        "27",
    ]
    assert module.listener_arguments(["clicker.exe", "mcp"]) is None


def test_a_window_process_id_keeps_its_high_bit():
    assert WindowsDesktop.unsigned_pid(4) == 4
    assert WindowsDesktop.unsigned_pid(-1504199776) == 2790767520
    assert WindowsDesktop.unsigned_pid(0) == 0


def test_an_app_matches_its_own_process_exactly():
    assert WindowsDesktop.app_matches("notepad.exe", "Notepad.exe")
    assert WindowsDesktop.app_matches("notepad", "notepad.exe")
    assert WindowsDesktop.app_matches("OUTLOOK", "outlook.exe")


def test_a_browser_matches_by_its_product_name():
    assert WindowsDesktop.app_matches("Google Chrome", "chrome.exe")
    assert WindowsDesktop.app_matches("microsoft edge", "msedge.exe")


def test_no_substring_match():
    assert not WindowsDesktop.app_matches("Outlook", "outlookhelper.exe")
    assert not WindowsDesktop.app_matches("note", "notepad.exe")
    assert not WindowsDesktop.app_matches("Google Chrome", "chromedriver.exe")


def test_a_chrome_tab_named_after_an_app_is_not_that_app():
    """The window title never counts: only the process that owns the window."""
    assert not WindowsDesktop.app_matches("Outlook", "chrome.exe")


def test_a_browser_is_reported_by_its_product_name():
    assert WindowsDesktop.display_name("chrome.exe") == "Google Chrome"
    assert WindowsDesktop.display_name("msedge.exe") == "Microsoft Edge"
    assert WindowsDesktop.display_name("notepad.exe") == "notepad.exe"
    assert WindowsDesktop.app_matches(
        WindowsDesktop.display_name("chrome.exe"), "chrome.exe"
    )  # what is reported can be activated


# ------------------------------------------------------------------ input events


def test_a_plain_key_is_down_then_up():
    assert WindowsDesktop.key_events("return") == [(0x0D, 0), (0x0D, KEYEVENTF_KEYUP)]


def test_command_becomes_control_held_around_the_key():
    assert WindowsDesktop.key_events("a", command=True) == [
        (0x11, 0),
        (0x41, 0),
        (0x41, KEYEVENTF_KEYUP),
        (0x11, KEYEVENTF_KEYUP),
    ]


def test_command_bracket_is_alt_left_the_windows_back():
    ext = KEYEVENTF_EXTENDEDKEY
    assert WindowsDesktop.key_events("[", command=True) == [
        (0x12, 0),
        (0x25, ext),
        (0x25, ext | KEYEVENTF_KEYUP),
        (0x12, KEYEVENTF_KEYUP),
    ]


def test_delete_is_an_extended_key():
    assert WindowsDesktop.key_events("delete") == [(0x2E, KEYEVENTF_EXTENDEDKEY), (0x2E, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP)]


def test_start_is_the_windows_key():
    assert WindowsDesktop.key_events("start") == [(0x5B, KEYEVENTF_EXTENDEDKEY), (0x5B, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP)]


def test_run_is_the_windows_key_held_around_r():
    ext = KEYEVENTF_EXTENDEDKEY
    assert WindowsDesktop.key_events("run") == [(0x5B, ext), (0x52, 0), (0x52, KEYEVENTF_KEYUP), (0x5B, ext | KEYEVENTF_KEYUP)]


def test_text_is_typed_as_unicode_characters_not_keys():
    down, up = KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
    assert WindowsDesktop.unicode_events("aé") == [(ord("a"), down), (ord("a"), up), (0xE9, down), (0xE9, up)]


def test_text_outside_ascii_survives():
    """pyautogui.typewrite dropped every one of these."""
    text = "Zoë, 東京, Ω"
    units = [unit for unit, flags in WindowsDesktop.unicode_events(text) if not flags & KEYEVENTF_KEYUP]
    assert "".join(map(chr, units)) == text


def test_a_character_outside_the_bmp_is_a_surrogate_pair():
    units = [unit for unit, flags in WindowsDesktop.unicode_events("😀") if not flags & KEYEVENTF_KEYUP]
    assert units == [0xD83D, 0xDE00]


def test_the_scroll_the_actions_ask_for_is_whole_notches_in_the_macos_direction():
    assert Wheel.wheel_delta(10) > 0 and Wheel.wheel_delta(-10) < 0  # positive scrolls up on both
    assert Wheel.wheel_delta(-10) == -400  # ten lines at three a notch
    assert Wheel.wheel_delta(3) == windows.WHEEL_DELTA


def test_the_input_record_has_the_size_windows_expects():
    """SendInput rejects a record of the wrong size, so the union must be as wide as MOUSEINPUT."""
    pointer = ctypes.sizeof(ctypes.c_void_p)
    assert ctypes.sizeof(windows._Input) == (40 if pointer == 8 else 28)


# ------------------------------------------------------------------ a click that reads back


def test_a_click_lands_only_where_the_cursor_went():
    assert WindowsDesktop.landed((100, 200), (100.0, 200.0))
    assert WindowsDesktop.landed((100, 200), (101.0, 199.0))
    assert not WindowsDesktop.landed((100, 200), (0.0, 0.0))  # another desktop has the input
    assert not WindowsDesktop.landed((100, 200), (100.0, 260.0))


WORK = (0.0, 0.0, 1280.0, 800.0)


def test_a_window_inside_the_work_area_stays_where_it_is():
    assert WindowsDesktop.placed_origin((10.0, 20.0, 100.0, 80.0), WORK) is None
    assert WindowsDesktop.placed_origin((0.0, 0.0, 2000.0, 2000.0), WORK) is None  # already at the origin, though larger


def test_a_window_outside_the_work_area_is_moved_back_inside():
    assert WindowsDesktop.placed_origin((-40.0, 20.0, 100.0, 80.0), WORK) == (0.0, 20.0)
    assert WindowsDesktop.placed_origin((1250.0, 20.0, 100.0, 80.0), WORK) == (1180.0, 20.0)
    assert WindowsDesktop.placed_origin((10.0, 900.0, 100.0, 80.0), WORK) == (10.0, 720.0)
    assert WindowsDesktop.placed_origin((50.0, 10.0, 2000.0, 80.0), WORK) == (0.0, 10.0)


def test_a_click_that_did_not_land_presses_nothing(monkeypatch):
    sent = []
    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(lambda point: None))
    monkeypatch.setattr(windows.WindowsDesktop, "mouse_location", staticmethod(lambda: (0.0, 0.0)))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    with pytest.raises(Missed, match="not \\(640, 480\\)"):
        windows.WindowsDesktop.click_at((640.0, 480.0))
    assert sent == []


def test_a_modified_click_holds_the_key_and_releases_it_when_the_click_fails(monkeypatch):
    sent = []

    def send(event):
        sent.append(event)
        if event.type == windows.INPUT_MOUSE:
            raise OSError("blocked")

    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(lambda point: None))
    monkeypatch.setattr(windows.WindowsDesktop, "mouse_location", staticmethod(lambda: (10.0, 10.0)))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(send))
    with pytest.raises(OSError):
        windows.WindowsDesktop.click_at((10.0, 10.0), modifier="add")
    assert sent[0].type == windows.INPUT_KEYBOARD and sent[0].u.ki.wVk == windows.VK_CONTROL
    assert sent[1].type == windows.INPUT_MOUSE
    assert sent[-1].type == windows.INPUT_KEYBOARD and sent[-1].u.ki.dwFlags & windows.KEYEVENTF_KEYUP


def test_a_double_right_click_is_two_presses_of_the_right_button(monkeypatch):
    sent = []
    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(lambda point: None))
    monkeypatch.setattr(windows.WindowsDesktop, "mouse_location", staticmethod(lambda: (10.0, 10.0)))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    windows.WindowsDesktop.click_at((10.0, 10.0), button="right", count=2)
    assert [event.u.mi.dwFlags for event in sent] == [windows.MOUSEEVENTF_RIGHTDOWN, windows.MOUSEEVENTF_RIGHTUP] * 2


def test_a_scroll_aimed_at_a_point_parks_the_pointer_there(monkeypatch):
    moved = []
    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(moved.append))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(lambda event: None))
    windows.WindowsDesktop.scroll(-10, at=(30.2, 40.8))
    assert moved == [(30, 41)]


def test_a_drag_presses_moves_and_releases(monkeypatch):
    sent = []
    moved = []
    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(moved.append))
    monkeypatch.setattr(windows.WindowsDesktop, "mouse_location", staticmethod(lambda: (10.0, 20.0)))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    windows.WindowsDesktop.drag((10.0, 20.0), (18.0, 28.0))
    assert moved[0] == (10, 20) and moved[-1] == (18, 28)
    assert sent[0].u.mi.dwFlags == windows.MOUSEEVENTF_LEFTDOWN
    assert sent[-1].u.mi.dwFlags == windows.MOUSEEVENTF_LEFTUP
    assert len(moved) == windows.DRAG_STEPS + 1


def test_a_drag_releases_the_button_when_a_move_fails(monkeypatch):
    sent = []
    moved = []

    def move(point):
        moved.append(point)
        if len(moved) > 2:
            raise OSError("blocked")

    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(move))
    monkeypatch.setattr(windows.WindowsDesktop, "mouse_location", staticmethod(lambda: (10.0, 20.0)))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    with pytest.raises(OSError):
        windows.WindowsDesktop.drag((10.0, 20.0), (50.0, 20.0))
    assert sent[0].u.mi.dwFlags == windows.MOUSEEVENTF_LEFTDOWN
    assert sent[-1].u.mi.dwFlags == windows.MOUSEEVENTF_LEFTUP


def _cursor_denied(monkeypatch):
    """Make `mouse_location` raise the error `except pywintypes.error` catches.

    Off Windows, pywin32 is a stand-in whose attributes raise, so the test installs an exception
    class for the duration of the test. The class goes into the module dict: looking the name up
    on the stand-in raises before `setattr` can see it.
    """
    try:
        denied = windows.pywintypes.__dict__["error"]
    except KeyError:
        denied = type("error", (Exception,), {})
    monkeypatch.setitem(windows.pywintypes.__dict__, "error", denied)

    def refuse() -> tuple[float, float]:
        raise denied(5, "GetCursorPos", "Access is denied.")

    monkeypatch.setattr(windows.WindowsDesktop, "mouse_location", staticmethod(refuse))


def test_a_click_presses_when_the_cursor_cannot_be_read(monkeypatch):
    sent = []
    _cursor_denied(monkeypatch)
    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(lambda point: None))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    windows.WindowsDesktop.click_at((640.0, 480.0))
    assert [event.u.mi.dwFlags for event in sent] == [windows.MOUSEEVENTF_LEFTDOWN, windows.MOUSEEVENTF_LEFTUP]


def test_a_drag_proceeds_when_the_cursor_cannot_be_read(monkeypatch):
    sent = []
    moved = []
    _cursor_denied(monkeypatch)
    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(moved.append))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    windows.WindowsDesktop.drag((10.0, 20.0), (18.0, 28.0))
    assert sent[0].u.mi.dwFlags == windows.MOUSEEVENTF_LEFTDOWN
    assert sent[-1].u.mi.dwFlags == windows.MOUSEEVENTF_LEFTUP
    assert len(moved) == windows.DRAG_STEPS + 1


def test_a_click_that_landed_presses_and_releases(monkeypatch):
    sent = []
    monkeypatch.setattr(windows.WindowsDesktop, "_move", staticmethod(lambda point: None))
    monkeypatch.setattr(windows.WindowsDesktop, "mouse_location", staticmethod(lambda: (640.0, 480.0)))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    windows.WindowsDesktop.click_at((640.4, 479.6))
    assert [event.u.mi.dwFlags for event in sent] == [windows.MOUSEEVENTF_LEFTDOWN, windows.MOUSEEVENTF_LEFTUP]


def test_element_text_reads_the_document_then_the_value_then_nothing(monkeypatch):
    monkeypatch.setattr(windows.WindowsDesktop, "element_text", staticmethod(_ELEMENT_TEXT))

    class Document:
        class DocumentRange:
            @staticmethod
            def GetText(limit):
                return ("the whole note",)

    class Value:
        Value = "just the value"

    class Element:
        def __init__(self, document=None, value=None):
            self.document = document
            self.value = value

        def GetPattern(self, pattern_id):
            if pattern_id == 1:
                return self.document
            if pattern_id == 2:
                return self.value
            return None

    monkeypatch.setattr(windows.WindowsDesktop, "_pattern_id", staticmethod(lambda name: 1 if name == "TextPattern" else 2))
    assert windows.WindowsDesktop.element_text(Element(Document(), Value())) == "the whole note"
    assert windows.WindowsDesktop.element_text(Element(value=Value())) == "just the value"
    assert windows.WindowsDesktop.element_text(Element()) is None
    assert windows.WindowsDesktop.element_text(None) is None


# ------------------------------------------------------------------ integrity and the input desktop


def _restore_guard(monkeypatch, *, desktop="Default", own=0x2000, target=0x2000, front=("notepad.exe", 9), at=None):
    monkeypatch.setattr(windows.WindowsDesktop, "_guard_input", staticmethod(_GUARD_INPUT))
    monkeypatch.setattr(windows.WindowsDesktop, "_input_desktop_name", staticmethod(lambda: desktop))
    monkeypatch.setattr(windows.WindowsDesktop, "_own_integrity", staticmethod(lambda: own))
    monkeypatch.setattr(windows.WindowsDesktop, "_process_integrity", staticmethod(lambda pid: target))
    monkeypatch.setattr(windows.WindowsDesktop, "frontmost_app_and_pid", staticmethod(lambda: front))
    if at is not None:
        monkeypatch.setattr(windows.WindowsDesktop, "app_at", staticmethod(lambda point: at))
    WindowsDesktop._begin_input()


def test_a_medium_foreground_app_may_receive_keys(monkeypatch):
    _restore_guard(monkeypatch)
    WindowsDesktop._guard_input()


def test_an_elevated_foreground_app_is_forbidden(monkeypatch):
    _restore_guard(monkeypatch, target=0x3000)
    with pytest.raises(Forbidden, match="elevated_target:"):
        WindowsDesktop._guard_input()


def test_an_unreadable_target_is_forbidden(monkeypatch):
    _restore_guard(monkeypatch, target=None)
    with pytest.raises(Forbidden, match="target_unconfirmed:"):
        WindowsDesktop._guard_input()


def test_a_secure_desktop_is_forbidden(monkeypatch):
    _restore_guard(monkeypatch, desktop="Winlogon")
    with pytest.raises(Forbidden, match="secure_desktop:"):
        WindowsDesktop._guard_input()


def test_a_click_guards_the_window_under_the_point(monkeypatch):
    _restore_guard(monkeypatch, target=0x3000, at=("consent.exe", 4))
    with pytest.raises(Forbidden, match=r"elevated_target: consent\.exe"):
        WindowsDesktop._guard_input((100.0, 200.0))


def test_integrity_is_read_once_per_call(monkeypatch):
    seen: list[int] = []

    def integrity(pid):
        seen.append(pid)
        return 0x2000

    _restore_guard(monkeypatch)
    monkeypatch.setattr(windows.WindowsDesktop, "_process_integrity", staticmethod(integrity))
    WindowsDesktop._begin_input()
    WindowsDesktop._guard_input()
    WindowsDesktop._guard_input()
    assert seen == [9]
    WindowsDesktop._begin_input()
    WindowsDesktop._guard_input()
    assert seen == [9, 9]


# ------------------------------------------------------------------ click-point verification


def _restore_click_point(
    monkeypatch, *, target=1, target_pid=10, hit=1, hit_pid=10, rect=(0.0, 0.0, 200.0, 100.0), title="", process="notepad.exe"
):
    monkeypatch.setattr(windows.WindowsDesktop, "_assert_click_point", staticmethod(_ASSERT_CLICK))
    monkeypatch.setattr(windows.WindowsDesktop, "_target_click_hwnd", staticmethod(lambda app: target))
    monkeypatch.setattr(windows.WindowsDesktop, "_window_rect", staticmethod(lambda hwnd: rect if hwnd else None))
    monkeypatch.setattr(windows.WindowsDesktop, "_window_from_point", staticmethod(lambda point: hit))
    monkeypatch.setattr(
        windows.WindowsDesktop, "_window_pid", staticmethod(lambda hwnd: target_pid if hwnd == target else hit_pid)
    )
    monkeypatch.setattr(windows.WindowsDesktop, "_window_title", staticmethod(lambda hwnd: title))
    monkeypatch.setattr(windows.WindowsDesktop, "_process_name", staticmethod(lambda pid: process))
    monkeypatch.setattr(windows.WindowsDesktop, "_element_from_point", staticmethod(lambda point: None))
    monkeypatch.setattr(windows.WindowsDesktop, "_element_chain", staticmethod(lambda element, limit=60: ()))


def test_a_click_on_the_target_window_is_allowed(monkeypatch):
    _restore_click_point(monkeypatch)
    WindowsDesktop._assert_click_point((10.0, 10.0))


def test_a_click_on_a_same_process_menu_is_allowed(monkeypatch):
    _restore_click_point(monkeypatch, hit=99, hit_pid=10)
    WindowsDesktop._assert_click_point((10.0, 10.0))


def test_a_covered_window_is_missed(monkeypatch):
    _restore_click_point(monkeypatch, hit=2, hit_pid=20, title="Other", process="other.exe")
    with pytest.raises(Missed, match="covered by"):
        WindowsDesktop._assert_click_point((10.0, 10.0))


def test_a_click_outside_the_target_rect_is_not_a_window_miss(monkeypatch):
    _restore_click_point(monkeypatch, hit=2, hit_pid=20, title="Taskbar", process="explorer.exe")
    WindowsDesktop._assert_click_point((10.0, 500.0))  # rect is 200x100, so y=500 is outside


def test_element_hit_logs_when_the_point_misses(monkeypatch, capsys):
    _restore_click_point(monkeypatch)
    monkeypatch.setattr(windows.WindowsDesktop, "_element_chain", staticmethod(lambda element, limit=60: (element,)))
    monkeypatch.setattr(windows.WindowsDesktop, "_element_from_point", staticmethod(lambda point: "hit"))
    WindowsDesktop._element_hit_notes.clear()
    WindowsDesktop._assert_click_point((10.0, 10.0), ref="target")
    assert WindowsDesktop._element_hit_notes == ["the point is not on the target element"]
    assert "element hit miss" in capsys.readouterr().out


def test_element_hit_on_refuses(monkeypatch):
    _restore_click_point(monkeypatch)
    monkeypatch.setenv("CLICKER_ELEMENT_HIT", "on")
    monkeypatch.setattr(windows.WindowsDesktop, "_element_chain", staticmethod(lambda element, limit=60: (element,)))
    monkeypatch.setattr(windows.WindowsDesktop, "_element_from_point", staticmethod(lambda point: "hit"))
    with pytest.raises(Missed, match="not on the target element"):
        WindowsDesktop._assert_click_point((10.0, 10.0), ref="target")


def test_a_checkout_starts_the_stop_listener_module(monkeypatch):
    monkeypatch.delattr(windows.sys, "frozen", raising=False)
    monkeypatch.setattr(windows.sys, "executable", r"C:\Python\python.exe")
    monkeypatch.setattr(windows.os, "getpid", lambda: 9)
    windows.WindowsDesktop._marker_value = 7
    command = windows.WindowsDesktop.listener_command()
    assert command[:3] == [r"C:\Python\python.exe", "-m", "yuanji_computer_use.platforms.stop_listener"]
    assert command[3:] == ["9", "7", "27"]


def test_a_frozen_build_restarts_itself_for_the_listener(monkeypatch):
    monkeypatch.setattr(windows.sys, "frozen", True, raising=False)
    monkeypatch.setattr(windows.sys, "executable", r"C:\Programs\clicker\clicker.exe")
    monkeypatch.setattr(windows.os, "getpid", lambda: 9)
    windows.WindowsDesktop._marker_value = 7
    assert windows.WindowsDesktop.listener_command() == [
        r"C:\Programs\clicker\clicker.exe",
        "stop-listener",
        "9",
        "7",
        "27",
    ]


def test_synthetic_keys_carry_the_process_marker():
    event = WindowsDesktop._key(vk=0x1B)
    assert event.u.ki.dwExtraInfo == WindowsDesktop.input_marker() != 0


def test_abort_hint_is_esc_unless_the_stop_key_is_off(monkeypatch):
    assert WindowsDesktop.abort_hint() == "Esc"
    monkeypatch.setenv("CLICKER_STOP_KEY", "off")
    assert WindowsDesktop.abort_hint() == "Ctrl-C"


def test_type_text_checks_abort_between_characters_not_between_down_and_up(monkeypatch):
    sent = []

    def abort():
        if len(sent) >= 2:
            raise Abort("stopped by the user (Esc)")

    monkeypatch.setattr(windows.WindowsDesktop, "check_abort", staticmethod(abort))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    with pytest.raises(Abort, match="Esc"):
        windows.WindowsDesktop.type_text("ab")
    assert len(sent) == 2
    assert sent[0].u.ki.dwFlags == KEYEVENTF_UNICODE
    assert sent[1].u.ki.dwFlags == KEYEVENTF_UNICODE | KEYEVENTF_KEYUP


def test_press_does_not_check_abort_between_down_and_up(monkeypatch):
    sent = []
    checks = []

    def abort():
        checks.append(len(sent))

    monkeypatch.setattr(windows.WindowsDesktop, "check_abort", staticmethod(abort))
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    windows.WindowsDesktop.press("a")
    assert checks == [0]
    assert len(sent) == 2


def test_a_stop_releases_only_keys_this_process_still_holds(monkeypatch):
    sent = []
    WindowsDesktop._owned_keys.add(windows.VK_SHIFT)
    WindowsDesktop._owned_buttons.add(windows.MOUSEEVENTF_LEFTDOWN)
    monkeypatch.setattr(windows.WindowsDesktop, "_send", staticmethod(sent.append))
    WindowsDesktop._release_owned()
    assert WindowsDesktop._owned_keys == set()
    assert WindowsDesktop._owned_buttons == set()
    flags = [event.u.ki.dwFlags if event.type == windows.INPUT_KEYBOARD else event.u.mi.dwFlags for event in sent]
    assert any(event.type == windows.INPUT_KEYBOARD and event.u.ki.wVk == windows.VK_SHIFT for event in sent)
    assert any(flag & KEYEVENTF_KEYUP for flag in flags)
    assert windows.MOUSEEVENTF_LEFTUP in flags


def test_a_failed_listener_does_not_block_input(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("YUANJI_COMPUTER_USE_HOME", str(tmp_path))
    monkeypatch.setattr(windows.WindowsDesktop, "_arm_stop", _ARM_STOP)

    def fail(_vk):
        raise OSError("boom")

    monkeypatch.setattr(windows.WindowsDesktop, "_ensure_stop_listener", staticmethod(fail))
    windows.WindowsDesktop._arm_stop()
    warning = windows.WindowsDesktop.stop_warning()
    assert warning is not None and "input continues" in warning
    assert "boom" in capsys.readouterr().out
    assert (tmp_path / "stop-listener.txt").read_text(encoding="utf-8").startswith("Esc listener")


def test_the_child_session_does_not_start_the_listener(monkeypatch):
    monkeypatch.setenv("JEV_SESSION", "1")
    monkeypatch.setattr(windows.WindowsDesktop, "_arm_stop", _ARM_STOP)
    started = []
    monkeypatch.setattr(windows.WindowsDesktop, "_ensure_stop_listener", staticmethod(started.append))
    windows.WindowsDesktop._arm_stop()
    assert started == []


def test_check_abort_raises_when_the_stop_event_is_set(monkeypatch):
    monkeypatch.setattr(windows.WindowsDesktop, "_stop_signaled", staticmethod(lambda: True))
    monkeypatch.setattr(windows.WindowsDesktop, "_release_owned", staticmethod(lambda: None))
    with pytest.raises(Abort, match="stopped by the user \\(Esc\\)"):
        windows.WindowsDesktop.check_abort()


def _restore_shot(monkeypatch, hwnd=5, rect=(10.0, 20.0, 20.0, 10.0), screen=None, print_img=None, unobscured=True, fg=5):
    monkeypatch.setattr(windows.WindowsDesktop, "screenshot", _SCREENSHOT)
    monkeypatch.setattr(
        windows.WindowsDesktop, "_grab_screen", staticmethod(lambda: screen or Image.new("RGB", (100, 80), (1, 2, 3)))
    )
    monkeypatch.setattr(windows.WindowsDesktop, "_foreground_hwnd", staticmethod(lambda: fg))
    monkeypatch.setattr(windows.WindowsDesktop, "_window_unobscured", staticmethod(lambda handle: unobscured))
    monkeypatch.setattr(windows.WindowsDesktop, "_dwm_bounds", staticmethod(lambda handle: rect))
    monkeypatch.setattr(windows.WindowsDesktop, "_window_rect", staticmethod(lambda handle: rect))
    monkeypatch.setattr(windows.WindowsDesktop, "_print_window", staticmethod(lambda handle: print_img))
    monkeypatch.setattr(windows.WindowsDesktop, "_owned_popups", staticmethod(lambda handle: []))
    monkeypatch.setattr(windows.WindowsDesktop, "_window_pid", staticmethod(lambda handle: 1))
    monkeypatch.setattr(windows.WindowsDesktop, "_find_window", staticmethod(lambda app: hwnd))


def test_the_default_capture_is_the_full_screen(monkeypatch):
    grabbed = Image.new("RGB", (8, 6), (4, 5, 6))
    monkeypatch.setattr(windows.WindowsDesktop, "screenshot", _SCREENSHOT)
    monkeypatch.setattr(windows.WindowsDesktop, "_grab_screen", staticmethod(lambda: grabbed))
    assert windows.WindowsDesktop.screenshot() is grabbed
    assert windows.WindowsDesktop.capture_info() == {
        "method": "screen",
        "occluded_possible": False,
        "window_capture_failed": False,
    }


def test_auto_crops_an_unobscured_foreground_window_onto_the_canvas(monkeypatch):
    screen = Image.new("RGB", (100, 80), (0, 0, 0))
    screen.paste(Image.new("RGB", (20, 10), (255, 0, 0)), (10, 20))
    monkeypatch.setenv("CLICKER_CAPTURE", "auto")
    _restore_shot(monkeypatch, screen=screen, print_img=Image.new("RGB", (20, 10), (9, 9, 9)))
    image = windows.WindowsDesktop.screenshot()
    assert image.size == (100, 80)
    assert image.getpixel((10, 20)) == (255, 0, 0)
    assert image.getpixel((0, 0)) == (0, 0, 0)
    assert windows.WindowsDesktop.capture_info()["method"] == "crop"
    assert windows.WindowsDesktop.capture_info()["occluded_possible"] is False


def test_a_black_printwindow_falls_back_to_a_crop_and_flags_occlusion(monkeypatch):
    screen = Image.new("RGB", (100, 80), (0, 0, 0))
    screen.paste(Image.new("RGB", (20, 10), (0, 255, 0)), (10, 20))
    monkeypatch.setenv("CLICKER_CAPTURE", "window")
    _restore_shot(monkeypatch, screen=screen, print_img=Image.new("RGB", (20, 10), (0, 0, 0)), unobscured=False)
    image = windows.WindowsDesktop.screenshot()
    assert image.getpixel((10, 20)) == (0, 255, 0)
    info = windows.WindowsDesktop.capture_info()
    assert info["method"] == "crop"
    assert info["occluded_possible"] is True
    assert info["window_capture_failed"] is True


def test_inspecting_an_app_does_not_use_a_full_screen_grab_when_mode_is_screen(monkeypatch):
    screen = Image.new("RGB", (100, 80), (0, 0, 0))
    screen.paste(Image.new("RGB", (20, 10), (0, 0, 255)), (10, 20))
    _restore_shot(monkeypatch, screen=screen, print_img=Image.new("RGB", (20, 10), (1, 1, 1)))
    image = windows.WindowsDesktop.screenshot(app="notepad.exe", window_only=True)
    assert image.getpixel((10, 20)) == (0, 0, 255)
    assert windows.WindowsDesktop.capture_info()["method"] == "crop"
