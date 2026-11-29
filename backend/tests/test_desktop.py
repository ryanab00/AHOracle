"""Watcher desktop integration: startup entry, single instance, tray icon."""
import sys
import threading

import pytest

from ahoracle import desktop


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Run key")
def test_startup_entry_round_trip():
    name = "AHOracleWatcherTest"   # never the real entry
    try:
        assert not desktop.startup_enabled(name)
        desktop.set_startup(True, name, command='"C:\\x\\AHOracleWatcher.exe" --minimized')
        assert desktop.startup_enabled(name)
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, desktop.RUN_KEY) as key:
            assert winreg.QueryValueEx(key, name)[0].endswith("--minimized")
    finally:
        desktop.set_startup(False, name)
    assert not desktop.startup_enabled(name)
    desktop.set_startup(False, name)   # removing twice is fine


def test_launch_command_starts_hidden():
    cmd = desktop.launch_command()
    assert cmd.endswith("--minimized")
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        assert "pythonw.exe" in cmd or "python.exe" in cmd


def test_second_instance_asks_first_to_show():
    port = 47299
    shown = threading.Event()
    first = desktop.claim_single_instance(shown.set, port=port)
    try:
        assert first is not None
        assert desktop.claim_single_instance(lambda: None, port=port) is None
        assert shown.wait(3)
    finally:
        first.close()
    again = desktop.claim_single_instance(lambda: None, port=port)   # free once the first exits
    assert again is not None
    again.close()


def test_icon_image():
    img = desktop.icon_image(64)
    assert img.size == (64, 64) and img.mode == "RGBA"
    assert img.getpixel((32, 6))[3] > 0 and img.getpixel((0, 0))[3] == 0
