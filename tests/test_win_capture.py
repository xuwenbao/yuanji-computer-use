"""Pure rules for per-window screenshots."""

from PIL import Image

from yuanji_computer_use.platforms.win_capture import (
    compose_on_canvas,
    crop_box,
    effective_mode,
    is_black_frame,
    pick_capture_path,
    printwindow_accepted,
    rect_unchanged,
)


def test_naming_an_app_upgrades_screen_mode_to_auto():
    assert effective_mode("screen", None, False) == "screen"
    assert effective_mode("screen", "chrome", False) == "auto"
    assert effective_mode("screen", None, True) == "auto"
    assert effective_mode("window", None, False) == "window"


def test_auto_crops_when_the_window_is_front_and_clear():
    assert pick_capture_path("auto", True, True) == "crop"
    assert pick_capture_path("auto", True, False) == "printwindow"
    assert pick_capture_path("auto", False, True) == "printwindow"
    assert pick_capture_path("screen", True, True) == "screen"
    assert pick_capture_path("window", True, True) == "printwindow"


def test_printwindow_rejects_a_black_frame_or_a_moved_window():
    assert printwindow_accepted(True, False, False) is True
    assert printwindow_accepted(True, True, False) is False
    assert printwindow_accepted(True, False, True) is False
    assert printwindow_accepted(False, False, False) is False


def test_a_black_fill_is_a_black_frame_and_a_red_pixel_is_not():
    assert is_black_frame(Image.new("RGB", (8, 8), (0, 0, 0)))
    assert is_black_frame(Image.new("RGB", (8, 8), (8, 8, 8)))
    assert not is_black_frame(Image.new("RGB", (8, 8), (40, 0, 0)))


def test_rect_unchanged_allows_a_pixel_of_slop():
    assert rect_unchanged((1.0, 2.0, 3.0, 4.0), (1.4, 2.0, 3.0, 4.0))
    assert not rect_unchanged((1.0, 2.0, 3.0, 4.0), (3.0, 2.0, 3.0, 4.0))
    assert not rect_unchanged(None, (1.0, 2.0, 3.0, 4.0))


def test_crop_box_clips_to_the_screen():
    assert crop_box((-10.0, 10.0, 40.0, 20.0), (100, 80)) == (0, 10, 30, 30)
    assert crop_box((90.0, 0.0, 40.0, 10.0), (100, 80)) == (90, 0, 100, 10)
    assert crop_box((200.0, 0.0, 10.0, 10.0), (100, 80)) is None


def test_compose_pastes_the_window_at_its_screen_origin():
    window = Image.new("RGB", (4, 2), (255, 0, 0))
    canvas = compose_on_canvas((10, 8), [(window, (3, 4))])
    assert canvas.size == (10, 8)
    assert canvas.getpixel((3, 4)) == (255, 0, 0)
    assert canvas.getpixel((0, 0)) == (0, 0, 0)
