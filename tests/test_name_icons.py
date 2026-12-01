"""The Qwen namer: JSON in, a name or nothing out, and a second step that does not call the model."""

from PIL import Image

from yuanji_computer_use.parse.caption import CaptionCache
from yuanji_computer_use.parse.name_icons import collage, marked_window, name_icons, parse_names


def test_a_reply_names_only_the_numbers_it_got_right():
    text = '说明如下 {"1": "关闭", "2": "未知", "4": "搜索"} 结束'
    assert parse_names(text, 4) == ["关闭", "", "", "搜索"]


def test_a_broken_reply_names_nothing():
    assert parse_names("不是 json", 2) == ["", ""]
    assert parse_names("[1, 2]", 2) == ["", ""]


def test_the_two_layouts_are_different_pictures():
    image = Image.new("RGB", (400, 200), "white")
    boxes = [(10.0, 10.0, 40.0, 40.0), (80.0, 20.0, 120.0, 60.0)]
    tiles = collage(image, boxes)
    window = marked_window(image, boxes)
    assert tiles.size == (192, 96)
    assert max(window.size) <= 900
    assert tiles.tobytes() != window.resize(tiles.size).tobytes()


def test_a_cached_icon_is_not_sent_again():
    image = Image.new("RGB", (80, 80), "white")
    box = [(10.0, 10.0, 40.0, 40.0)]
    cache = CaptionCache()
    calls = []

    def generate(picture, count):
        calls.append(count)
        return '{"1": "关闭"}'

    assert name_icons(image, box, cache, generate=generate) == ["关闭"]
    assert name_icons(image, box, cache, generate=generate) == ["关闭"]
    assert calls == [1]


def test_an_unknown_name_is_cached_as_unnamed():
    image = Image.new("RGB", (80, 80), "white")
    box = [(10.0, 10.0, 40.0, 40.0)]
    cache = CaptionCache()

    def generate(picture, count):
        return '{"1": "未知"}'

    assert name_icons(image, box, cache, generate=generate) == [""]
    assert name_icons(image, box, cache, generate=lambda picture, count: '{"1": "关闭"}') == [""]
