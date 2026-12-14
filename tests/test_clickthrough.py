from ultimate_overlay import config
from ultimate_overlay.screen import (WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
                                     WS_EX_TRANSPARENT, click_through_style, is_game_window, restore_style)

MON = (0, 0, 3440, 1440)


def g(rect=MON, cls="UnrealWindow", pid=10, own=99, mon=MON):
    return is_game_window(rect, mon, cls, pid, own)


def test_fullscreen_is_game():
    assert g()


def test_windowed_or_partial_is_not_game():
    assert not g(rect=(0, 0, 1920, 1080))
    assert not g(rect=(0, 0, 3440, 1400))  # maximized: work area only, taskbar visible


def test_shell_and_desktop_are_not_games():
    for cls in ("Progman", "WorkerW", "Shell_TrayWnd"):
        assert not g(cls=cls)


def test_own_process_and_missing_info():
    assert not g(pid=99)
    assert not is_game_window(None, MON, "x", 1, 2)
    assert not is_game_window(MON, None, "x", 1, 2)


def test_click_through_style_plain_window():
    orig = WS_EX_APPWINDOW
    new, layered = click_through_style(orig)
    assert not layered
    assert new & WS_EX_LAYERED and new & WS_EX_TRANSPARENT and new & WS_EX_NOACTIVATE and new & WS_EX_TOOLWINDOW
    assert not new & WS_EX_APPWINDOW


def test_click_through_style_already_layered():
    new, layered = click_through_style(WS_EX_LAYERED | WS_EX_TOOLWINDOW)
    assert layered and new & WS_EX_TRANSPARENT


def test_restore_keeps_toolwindow_and_rest():
    orig = 0x100 | WS_EX_APPWINDOW
    back = restore_style(orig)
    assert back & WS_EX_TOOLWINDOW and not back & WS_EX_APPWINDOW and back & 0x100
    assert not back & WS_EX_TRANSPARENT and not back & WS_EX_LAYERED


def test_config_default():
    assert config.Config().window.click_through_in_game is True
