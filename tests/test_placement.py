import json

from ultimate_overlay.placement import choose_position, is_visible_enough, load_state, save_state

DEFAULT = (2968, 12, 460, 1416)  # docked right on a 3440x1440 screen
VIRTUAL = (0, 0, 3440, 1440)
AREA = (0, 0, 3440, 1400)


def test_no_saved_position_uses_default():
    assert choose_position(None, DEFAULT, VIRTUAL, AREA) == DEFAULT


def test_saved_position_inside_screen_is_used_with_default_size():
    assert choose_position((1000, 100), DEFAULT, VIRTUAL, AREA) == (1000, 100, 460, 1300)


def test_height_never_passes_the_work_area_bottom():
    x, y, w, h = choose_position((500, 900), DEFAULT, VIRTUAL, AREA)
    assert (x, w) == (500, 460) and y + h <= AREA[3] and h >= 300


def test_saved_position_off_screen_falls_back_to_default():
    assert choose_position((5000, 100), DEFAULT, VIRTUAL, AREA) == DEFAULT  # monitor unplugged
    assert choose_position((-2000, 100), DEFAULT, VIRTUAL, AREA) == DEFAULT
    assert choose_position((100, 1430), DEFAULT, VIRTUAL, AREA) == DEFAULT  # header would be cut off
    assert choose_position((100, -20), DEFAULT, VIRTUAL, AREA) == DEFAULT


def test_partly_off_screen_is_ok_when_enough_is_visible():
    assert is_visible_enough(3440 - 120, 0, 460, VIRTUAL)
    assert not is_visible_enough(3440 - 60, 0, 460, VIRTUAL)
    assert is_visible_enough(-360, 0, 460, VIRTUAL)  # 100 px still visible on the left


def test_negative_virtual_origin_secondary_monitor_on_the_left():
    virtual = (-1920, 0, 3440, 1440)
    assert choose_position((-1500, 50), DEFAULT, virtual, AREA)[:2] == (-1500, 50)


def test_state_roundtrip_and_delete(tmp_path):
    p = tmp_path / "state.json"
    assert load_state(p) is None
    assert save_state((120, -5), p)
    assert load_state(p) == (120, -5)
    assert save_state(None, p)
    assert not p.exists() and load_state(p) is None
    assert save_state(None, p)  # deleting a missing file is fine


def test_state_survives_garbage(tmp_path):
    p = tmp_path / "state.json"
    for text in ("", "{", "[]", "null", '{"x": 1}', '{"x": "a", "y": 2}', '{"x": true, "y": 1}',
                 '{"x": 1.5, "y": 2}', json.dumps({"x": 10**9, "y": 0})):
        p.write_text(text, encoding="utf-8")
        assert load_state(p) is None, text


def test_save_state_failure_does_not_raise(tmp_path):
    assert save_state((1, 2), tmp_path / "missing_dir" / "state.json") is False
