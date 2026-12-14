"""Windows input-safety rules: integrity and the input desktop. No Win32 calls."""

from yuanji_computer_use.models import Abort, Forbidden
from yuanji_computer_use.platforms.win_safety import (
    MEDIUM_INTEGRITY,
    element_hit_reason,
    integrity_reason,
    point_in_rect,
    secure_desktop_reason,
    window_hit_reason,
)


def test_a_higher_integrity_target_is_elevated():
    reason = integrity_reason(MEDIUM_INTEGRITY, 0x3000, "notepad.exe")
    assert reason is not None and reason.startswith("elevated_target:")
    assert "notepad.exe" in reason


def test_the_same_or_lower_integrity_is_allowed():
    assert integrity_reason(MEDIUM_INTEGRITY, MEDIUM_INTEGRITY, "notepad.exe") is None
    assert integrity_reason(0x3000, MEDIUM_INTEGRITY, "notepad.exe") is None


def test_an_unreadable_level_is_unconfirmed():
    assert integrity_reason(MEDIUM_INTEGRITY, None, "consent.exe").startswith("target_unconfirmed:")
    assert integrity_reason(None, MEDIUM_INTEGRITY, "notepad.exe").startswith("target_unconfirmed:")


def test_the_default_desktop_is_allowed():
    assert secure_desktop_reason("Default") is None


def test_another_input_desktop_is_secure():
    assert secure_desktop_reason("Winlogon").startswith("secure_desktop:")
    assert secure_desktop_reason(None).startswith("secure_desktop:")


def test_forbidden_is_an_abort():
    assert issubclass(Forbidden, Abort)


def test_a_point_inside_the_window_rect():
    assert point_in_rect((10.0, 10.0), (0.0, 0.0, 100.0, 80.0))
    assert not point_in_rect((100.0, 10.0), (0.0, 0.0, 100.0, 80.0))
    assert not point_in_rect((10.0, 500.0), (0.0, 0.0, 100.0, 80.0))


def test_another_process_covering_the_window_is_a_miss():
    reason = window_hit_reason(
        in_target_rect=True,
        target_hwnd=1,
        target_pid=10,
        hit_hwnd=2,
        hit_pid=20,
        hit_title="Toast",
        hit_process="notify.exe",
    )
    assert reason == "covered by 'Toast' (notify.exe)"


def test_a_same_process_popup_and_a_point_outside_are_allowed():
    assert (
        window_hit_reason(
            in_target_rect=True, target_hwnd=1, target_pid=10, hit_hwnd=9, hit_pid=10, hit_title="Menu", hit_process="app.exe"
        )
        is None
    )
    assert (
        window_hit_reason(
            in_target_rect=False, target_hwnd=1, target_pid=10, hit_hwnd=2, hit_pid=20, hit_title="Taskbar", hit_process="explorer.exe"
        )
        is None
    )


def test_element_from_point_must_reach_the_target_or_be_its_ancestor():
    assert element_hit_reason((1, 2, 3), (1, 2, 3)) is None
    assert element_hit_reason((4, 1, 2), (1, 2)) is None  # walking up from the hit reaches the target
    assert element_hit_reason((2, 3), (1, 2, 3)) is None  # the hit is an ancestor of the target
    assert element_hit_reason((9, 8), (1, 2)) == "the point is not on the target element"
    assert element_hit_reason((), (1, 2)) is None
