"""wait_for: cheap window and accessibility polls, then a fresh inspect."""

import pytest
from helper_fakes import FakeDesktop
from PIL import Image

from yuanji_computer_use.helper import service as service_module
from yuanji_computer_use.helper.approvals import Gate
from yuanji_computer_use.helper.guard import GuardedDesktop
from yuanji_computer_use.helper.service import Caller, Service, ToolFailure
from yuanji_computer_use.helper.wait import Hit, condition_kind, role_matches, run_wait, text_matches, window_matches
from yuanji_computer_use.models import AxNode, Item, Screen
from yuanji_computer_use.platforms.adapter import using

ITEMS = [Item(1, "Save", 1.0, 100, 200, 300, 240, role="button", source="ax")]


@pytest.fixture
def jev_home(tmp_path, monkeypatch):
    monkeypatch.setenv("YUANJI_COMPUTER_USE_HOME", str(tmp_path / "yuanji-computer-use"))
    return tmp_path / "yuanji-computer-use"


@pytest.fixture
def screen_reader(monkeypatch):
    def capture(**kwargs):
        return Screen(
            image=Image.new("RGB", (1600, 1000)), scale=2.0, app="notepad.exe", field=None, url=None, window=(0, 0, 800, 500)
        )

    def perceive(screen, budget, goal, *args, **kwargs):
        screen.ax_refs[1] = "save-ref"
        return list(ITEMS)

    monkeypatch.setattr(service_module.Capture, "capture", staticmethod(capture))
    monkeypatch.setattr(service_module.Perceiver, "perceive", staticmethod(perceive))


@pytest.fixture
def fake_desk():
    fake = FakeDesktop()
    with using(fake):
        yield fake


@pytest.fixture
def wait_clock(monkeypatch):
    """Advance a fake clock when the wait sleeps, so timeouts do not hang when sleep is instant."""
    now = {"t": 100.0}

    def monotonic():
        return now["t"]

    def instant(self, seconds):
        self.check_abort()
        now["t"] += seconds

    monkeypatch.setattr("yuanji_computer_use.helper.wait.time.monotonic", monotonic)
    monkeypatch.setattr(GuardedDesktop, "sleep_watching", instant)
    monkeypatch.setattr(FakeDesktop, "sleep_watching", instant)
    return now


class OpenLock:
    def try_acquire(self) -> bool:
        return True

    def release(self) -> None:
        return None


def approving():
    return Caller(Gate())


def new_service(desk_lock=None) -> Service:
    return Service(desk_lock=desk_lock or OpenLock())


def call(service, caller, tool, **args):
    return service.call(tool, args, caller, call_id=1)


def failure(service, caller, tool, **args) -> ToolFailure:
    with pytest.raises(ToolFailure) as caught:
        call(service, caller, tool, **args)
    return caught.value


def button(label: str, role: str = "AXButton") -> AxNode:
    return AxNode(role=role, label=label, x=10, y=10, w=80, h=24, pressable=True, current=None)


def test_window_and_text_conditions_are_named():
    assert condition_kind("", "", "", "") == "duration"
    assert condition_kind("Notepad", "", "", "") == "window"
    assert condition_kind("", "notepad.exe", "", "") == "window"
    assert condition_kind("", "", "Save", "") == "text"
    assert condition_kind("", "", "", "button") == "text"
    assert condition_kind("Notepad", "", "Save", "") == "window+text"


def test_a_window_matches_title_substring_and_app_key():
    assert window_matches("Untitled - Notepad", "notepad.exe", "notepad", "")
    assert window_matches("Untitled - Notepad", "notepad.exe", "", "Notepad")
    assert window_matches("Gmail", "chrome.exe", "gmail", "Google Chrome")
    assert not window_matches("Untitled - Notepad", "notepad.exe", "Excel", "")
    assert not window_matches("Gmail", "chrome.exe", "gmail", "notepad.exe")
    assert not window_matches("Untitled - Notepad", "notepad.exe", "", "")


def test_a_control_matches_visible_text_and_role_word():
    node = button("Save")
    assert text_matches(node, "save", "")
    assert text_matches(node, "Save", "button")
    assert text_matches(node, "Save", "AXButton")
    assert not text_matches(node, "Save", "field")
    assert not text_matches(node, "Open", "")
    field = AxNode(role="AXTextField", label="Name", x=0, y=0, w=10, h=10, pressable=False, current="hello")
    assert text_matches(field, "hello", "field")
    assert role_matches(field, "AXTextField")


def test_wait_for_hits_immediately_and_returns_a_fresh_state(jev_home, screen_reader, fake_desk, wait_clock):
    fake_desk.windows = [("1", "Untitled - Notepad", "notepad.exe")]
    out = call(new_service(), approving(), "wait_for", window_title="Notepad", timeout=10)
    data = out["data"]
    assert data["matched"] is True
    assert data["match"] == {"kind": "window", "title": "Untitled - Notepad", "app": "notepad.exe"}
    assert data["state_id"] and data["elements"][0]["text"] == "Save"
    assert data["waited"] == 0
    assert fake_desk.calls == []
    assert out["image"]


def test_wait_for_hits_after_n_polls(jev_home, screen_reader, fake_desk, wait_clock):
    polls = {"n": 0}

    def windows():
        polls["n"] += 1
        if polls["n"] < 3:
            return []
        return [("1", "Dialog", "notepad.exe")]

    fake_desk.list_windows = windows
    out = call(new_service(), approving(), "wait_for", window_title="Dialog", timeout=10)
    assert out["data"]["matched"] is True
    assert polls["n"] == 3
    assert out["data"]["match"]["title"] == "Dialog"


def test_wait_for_a_control_uses_the_accessibility_tree(jev_home, screen_reader, fake_desk, wait_clock):
    fake_desk.ax_nodes = [button("Save")]
    out = call(new_service(), approving(), "wait_for", text="Save", role="button", timeout=10)
    assert out["data"]["matched"] is True
    assert out["data"]["match"] == {"kind": "text", "text": "Save", "role": "button", "source": "ax"}
    assert fake_desk.calls == []


def test_wait_for_timeout_returns_matched_false_and_a_fresh_state(jev_home, screen_reader, fake_desk, wait_clock):
    fake_desk.windows = []
    out = call(new_service(), approving(), "wait_for", window_title="Never", timeout=0.4)
    data = out["data"]
    assert data["matched"] is False
    assert data["match"] is None
    assert data["state_id"] and data["elements"]
    assert data["waited"] >= 0.4
    assert fake_desk.calls == []


def test_a_fixed_duration_wait_sleeps_then_inspects(jev_home, screen_reader, fake_desk, wait_clock):
    out = call(new_service(), approving(), "wait_for", timeout=1.5)
    data = out["data"]
    assert data["matched"] is True
    assert data["match"] == {"kind": "duration"}
    assert data["waited"] == pytest.approx(1.5)
    assert data["state_id"]
    assert fake_desk.calls == []


def test_wait_for_cancel_aborts_at_the_next_check(jev_home, screen_reader, fake_desk, wait_clock):
    service = new_service()
    polls = {"n": 0}

    def windows():
        polls["n"] += 1
        if polls["n"] == 2:
            service.cancel(1)
        return []

    fake_desk.list_windows = windows
    error = failure(service, approving(), "wait_for", window_title="Never", timeout=10)
    assert (error.kind, error.message) == ("aborted", "cancelled by the client")
    assert polls["n"] >= 2


def test_wait_for_fresh_state_can_be_clicked(jev_home, screen_reader, fake_desk, wait_clock):
    fake_desk.windows = [("1", "Untitled - Notepad", "notepad.exe")]
    service, caller = new_service(), approving()
    state = call(service, caller, "wait_for", window_title="Notepad")["data"]["state_id"]
    out = call(service, caller, "click", state_id=state, element=1)
    assert fake_desk.calls == [("ax_press", "save-ref")]
    assert "via accessibility" in out["data"]["done"]


def test_a_negative_timeout_is_invalid(jev_home, fake_desk, wait_clock):
    assert failure(new_service(), approving(), "wait_for", timeout=-1).kind == "invalid_arguments"


def test_wait_for_clamps_timeout_to_the_cap(jev_home, screen_reader, fake_desk, wait_clock, monkeypatch):
    monkeypatch.setenv("CLICKER_WAIT_FOR_TIMEOUT_CAP", "0.5")
    monkeypatch.setenv("CLICKER_WAIT_FOR_POLL", "0.1")
    out = call(new_service(), approving(), "wait_for", window_title="Never", timeout=30)
    assert out["data"]["matched"] is False
    assert out["data"]["waited"] == pytest.approx(0.5)


def test_ocr_runs_once_after_the_tree_misses(jev_home, screen_reader, fake_desk, wait_clock, monkeypatch):
    monkeypatch.setenv("CLICKER_WAIT_FOR_OCR", "true")
    ocr_calls = []

    def recognize(image):
        ocr_calls.append(image)
        return [("Ready", 0.9, (0, 0, 10, 10))]

    monkeypatch.setattr("yuanji_computer_use.parse.ocr.Ocr.recognize_text", staticmethod(recognize))
    fake_desk.screenshot = lambda: Image.new("RGB", (20, 20))
    fake_desk.ax_nodes = []
    out = call(new_service(), approving(), "wait_for", text="Ready", timeout=10)
    assert out["data"]["matched"] is True
    assert out["data"]["match"]["source"] == "ocr"
    assert len(ocr_calls) == 1


def test_run_wait_duration_checks_abort(fake_desk, wait_clock):
    hit, waited = run_wait("", "", "", "", timeout=0.8, poll=0.2, allow_ocr=False, min_ocr_confidence=0.3)
    assert hit == Hit(kind="duration")
    assert waited == pytest.approx(0.8)


def test_wait_for_does_not_activate_or_type(jev_home, screen_reader, fake_desk, wait_clock):
    fake_desk.windows = [("1", "Notes", "notepad.exe")]
    call(new_service(), approving(), "wait_for", app="notepad.exe", text="missing", timeout=0)
    assert fake_desk.calls == []
