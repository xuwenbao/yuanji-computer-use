"""Pure rules for the Esc listener. Nothing here installs a hook or reads the mouse."""

from pathlib import Path

from yuanji_computer_use.platforms.stop_listener import (
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_RIGHTDOWN,
    VK_ESCAPE,
    WM_KEYDOWN,
    WM_SYSKEYDOWN,
    event_names,
    listener_command,
    normalize_stop_key,
    owned_after_key,
    owned_after_mouse,
    parse_args,
    release_mouse_flag,
    should_install_listener,
    should_signal,
    status_text,
    stop_vk,
    swallow_stop_key,
)


def test_esc_is_the_default_stop_key_and_off_disables_it():
    assert stop_vk("esc") == VK_ESCAPE
    assert stop_vk("ESCAPE") == VK_ESCAPE
    assert stop_vk("off") is None
    assert stop_vk("none") is None
    assert normalize_stop_key("escape") == "esc"
    assert normalize_stop_key("off") == "off"


def test_own_input_with_the_process_marker_does_not_stop():
    assert not should_signal(
        ncode=0, wparam=WM_KEYDOWN, vk=VK_ESCAPE, extra_info=0xABCD, stop=VK_ESCAPE, marker=0xABCD, armed=True
    )


def test_a_real_esc_while_armed_stops_even_if_windows_flagged_it_injected():
    """RDP keys arrive with LLKHF_INJECTED. The marker, not that flag, is what we trust."""
    assert should_signal(ncode=0, wparam=WM_KEYDOWN, vk=VK_ESCAPE, extra_info=0, stop=VK_ESCAPE, marker=0xABCD, armed=True)
    assert should_signal(ncode=0, wparam=WM_SYSKEYDOWN, vk=VK_ESCAPE, extra_info=1, stop=VK_ESCAPE, marker=0xABCD, armed=True)


def test_esc_does_nothing_when_not_armed_or_when_it_is_not_esc():
    assert not should_signal(ncode=0, wparam=WM_KEYDOWN, vk=VK_ESCAPE, extra_info=0, stop=VK_ESCAPE, marker=1, armed=False)
    assert not should_signal(ncode=0, wparam=WM_KEYDOWN, vk=0x41, extra_info=0, stop=VK_ESCAPE, marker=1, armed=True)
    assert not should_signal(ncode=-1, wparam=WM_KEYDOWN, vk=VK_ESCAPE, extra_info=0, stop=VK_ESCAPE, marker=1, armed=True)
    assert not should_signal(
        ncode=0,
        wparam=0x0101,
        vk=VK_ESCAPE,
        extra_info=0,
        stop=VK_ESCAPE,
        marker=1,
        armed=True,  # WM_KEYUP
    )


def test_the_hook_does_not_swallow_esc():
    assert swallow_stop_key() is False


def test_owned_keys_track_down_and_up_and_ignore_unicode():
    held = owned_after_key(frozenset(), 0x10, 0)
    assert held == frozenset({0x10})
    held = owned_after_key(held, 0x41, 0)
    assert held == frozenset({0x10, 0x41})
    held = owned_after_key(held, 0x41, KEYEVENTF_KEYUP)
    assert held == frozenset({0x10})
    assert owned_after_key(held, 0, KEYEVENTF_UNICODE) == held


def test_owned_buttons_track_left_and_right():
    held = owned_after_mouse(frozenset(), MOUSEEVENTF_LEFTDOWN)
    assert held == frozenset({MOUSEEVENTF_LEFTDOWN})
    held = owned_after_mouse(held, MOUSEEVENTF_RIGHTDOWN)
    assert MOUSEEVENTF_RIGHTDOWN in held
    held = owned_after_mouse(held, MOUSEEVENTF_LEFTUP)
    assert held == frozenset({MOUSEEVENTF_RIGHTDOWN})
    assert release_mouse_flag(MOUSEEVENTF_LEFTDOWN) == MOUSEEVENTF_LEFTUP


def test_the_child_session_does_not_install_a_hook():
    assert should_install_listener(False, VK_ESCAPE) is True
    assert should_install_listener(True, VK_ESCAPE) is False
    assert should_install_listener(False, None) is False


def test_event_names_are_per_parent_and_local():
    stop, arm, rearm = event_names(42)
    assert "42" in stop and stop.startswith("Local\\")
    assert arm != stop != rearm


def test_a_frozen_build_restarts_itself_for_the_listener():
    assert listener_command(r"C:\Programs\clicker\clicker.exe", True, 9, 7, 27) == [
        r"C:\Programs\clicker\clicker.exe",
        "stop-listener",
        "9",
        "7",
        "27",
    ]
    assert listener_command(r"C:\Python\python.exe", False, 9, 7, 27) == [
        r"C:\Python\python.exe",
        "-m",
        "yuanji_computer_use.platforms.stop_listener",
        "9",
        "7",
        "27",
    ]


def test_parse_args_reads_parent_marker_and_vk():
    assert parse_args(["stop-listener", "11", "22", "27"]) == (11, 22, 27)


def test_status_text_reports_off_ok_warning_and_not_started():
    assert status_text("off", "ok") == "off"
    assert status_text("esc", None) == "not started"
    assert status_text("esc", "ok") == "ok"
    assert "failed" in status_text("esc", "Esc listener did not start (failed); input continues")


def test_the_listener_source_does_not_read_the_mouse():
    source = Path(__file__).resolve().parents[1] / "yuanji_computer_use" / "platforms" / "stop_listener.py"
    text = source.read_text(encoding="utf-8")
    assert "GetCursorPos" not in text
    assert "mouse_location" not in text
