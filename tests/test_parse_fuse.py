import pytest

from yuanji_computer_use.parse.fuse import Fuser, Icon


def line(text, x1, y1, x2, y2, conf=0.9):
    return (text, conf, (float(x1), float(y1), float(x2), float(y2)))


def icon(x1, y1, x2, y2, score=0.5):
    return ((float(x1), float(y1), float(x2), float(y2)), score)


def test_text_inside_a_button_becomes_the_button():
    texts, icons = Fuser.fuse([line("保存", 110, 105, 150, 125, conf=0.8)], [icon(100, 100, 160, 130)])
    assert texts == []
    assert icons == [Icon((100.0, 100.0, 160.0, 130.0), 0.5, "保存", 0.8)]


def test_an_icon_inside_a_text_line_goes():
    texts, icons = Fuser.fuse([line("Open the settings page", 0, 0, 300, 30)], [icon(100, 5, 120, 25)])
    assert [t for t, _, _ in texts] == ["Open the settings page"]
    assert icons == []


def test_of_two_nested_icons_the_smaller_stays():
    assert Fuser.distinct_icons([icon(0, 0, 100, 100, 0.9), icon(10, 10, 40, 40, 0.3)]) == [icon(10, 10, 40, 40, 0.3)]


def test_icons_side_by_side_both_stay():
    assert len(Fuser.distinct_icons([icon(0, 0, 30, 30), icon(40, 0, 70, 30)])) == 2


def test_an_icon_beside_a_paragraph_stays_because_fusion_runs_on_lines():
    lines = [line("first line of the paragraph", 40, 0, 400, 20), line("second line", 40, 24, 200, 44)]
    texts, icons = Fuser.fuse(lines, [icon(5, 2, 35, 32)])
    assert len(texts) == 2
    assert icons == [Icon((5.0, 2.0, 35.0, 32.0), 0.5)]


def test_an_icon_without_text_is_left_to_caption():
    _, icons = Fuser.fuse([], [icon(0, 0, 32, 32)])
    assert icons[0].text is None and icons[0].text_confidence is None


def test_a_glyph_above_its_label_names_the_icon_and_the_misread_goes():
    """AliWorkbench's 通讯录: the person glyph OCR'd as 'O', the word sitting in the lower half."""
    lines = [line("O", 329, 388, 345, 404), line("通讯录", 322, 410, 352, 420, conf=1.0)]
    texts, icons = Fuser.fuse(lines, [icon(312, 377, 361, 426, score=0.69)])
    assert texts == []
    assert icons == [Icon((312.0, 377.0, 361.0, 426.0), 0.69, "通讯录", 1.0)]


def test_two_short_misreads_above_a_label_both_go():
    lines = [line("曰", 320, 210, 336, 226), line("全", 322, 228, 340, 244), line("全部", 318, 248, 352, 262)]
    texts, icons = Fuser.fuse(lines, [icon(311, 205, 361, 270)])
    assert texts == []
    assert icons[0].text == "全部"


def test_one_chinese_character_inside_an_icon_is_kept_as_a_fallback_not_a_name():
    """The seller's plus button: OCR reads the glyph as 田, which is not the button's name."""
    texts, icons = Fuser.fuse([line("田", 325, 115, 345, 135, conf=0.65)], [icon(317, 107, 354, 143, score=0.23)])
    assert texts == []
    assert icons[0].text is None and icons[0].glyph == "田"


def test_a_latin_letter_or_a_control_mark_still_names_the_icon():
    _, letter = Fuser.fuse([line("W", 36, 114, 52, 136)], [icon(30, 108, 64, 142)])
    _, mark = Fuser.fuse([line("+", 1290, 54, 1310, 76)], [icon(1288, 52, 1313, 80)])
    assert letter[0].text == "W" and letter[0].glyph is None
    assert mark[0].text == "+"


def test_a_short_word_against_the_bottom_names_the_icon():
    """工作台: the word overlaps the icon's bottom edge, so it is not mostly inside the box."""
    lines = [line("工作台", 32, 875, 62, 885, conf=0.99)]
    texts, icons = Fuser.fuse(lines, [icon(35, 850, 61, 878, score=0.06)])
    assert texts == []
    assert icons == [Icon((35.0, 850.0, 61.0, 878.0), 0.06, "工作台", 0.99)]


def test_a_line_far_below_an_icon_stays_text():
    texts, icons = Fuser.fuse([line("工作台", 32, 920, 62, 930)], [icon(35, 850, 61, 878)])
    assert [t for t, _, _ in texts] == ["工作台"]
    assert icons[0].text is None


def test_a_label_that_is_not_in_the_lower_half_does_not_claim_the_icon():
    lines = [line("O", 10, 10, 20, 24), line("通讯录", 8, 28, 40, 40)]
    texts, icons = Fuser.fuse(lines, [icon(0, 0, 50, 100)])
    assert [t for t, _, _ in texts] == ["O", "通讯录"]
    assert icons[0].text is None


def test_menu_rows_inside_one_tall_icon_stay_separate_lines():
    # The VLC Tools menu: one icon box covered "Customize Interface..." and "Preferences Ctrl+P".
    lines = [
        line("Customize Interface...", 640, 375, 800, 392),
        line("Preferences Ctrl+P", 640, 400, 820, 416),
    ]
    texts, icons = Fuser.fuse(lines, [icon(631, 370, 865, 421)])
    assert [t for t, _, _ in texts] == ["Customize Interface...", "Preferences Ctrl+P"]
    assert icons == [Icon((631.0, 370.0, 865.0, 421.0), 0.5)]


def test_one_row_is_false_when_the_boxes_stack():
    assert Fuser.one_row([(0, 0, 10, 10), (20, 0, 40, 10)])
    assert not Fuser.one_row([(0, 0, 10, 10), (0, 12, 10, 22)])
    assert Fuser.one_row([])


def test_lines_inside_one_icon_join_in_order_with_the_least_confidence():
    lines = [line("Sign", 10, 10, 40, 30, 0.9), line("in", 45, 10, 60, 30, 0.6)]
    _, (fused,) = Fuser.fuse(lines, [icon(0, 0, 70, 40)])
    assert (fused.text, fused.text_confidence) == ("Sign in", 0.6)


def test_a_line_joins_only_the_first_icon_that_holds_it():
    # Two overlapping boxes that both hold the word, but neither is nested enough to be dropped.
    lines = [line("OK", 20, 10, 40, 30)]
    _, icons = Fuser.fuse(lines, [icon(0, 0, 50, 40), icon(15, 5, 80, 45)])
    assert [i.text for i in icons] == ["OK", None]


def test_a_zero_area_icon_is_ignored():
    assert Fuser.distinct_icons([icon(10, 10, 10, 40)]) == []


@pytest.mark.parametrize(
    "a, b, expected",
    [
        ((0, 0, 10, 10), (0, 0, 10, 10), 1.0),
        ((0, 0, 10, 10), (2, 2, 4, 4), 1.0),  # nested: all of the small box is shared
        ((0, 0, 10, 10), (20, 20, 30, 30), 0.0),
    ],
)
def test_overlap_is_the_most_of_iou_and_either_share(a, b, expected):
    assert Fuser.overlap(a, b) == pytest.approx(expected)


def test_inside_needs_more_than_the_share():
    assert Fuser.inside((0, 0, 10, 10), (0, 0, 9, 10))  # 90%
    assert not Fuser.inside((0, 0, 10, 10), (0, 0, 8, 10))  # exactly 80%
