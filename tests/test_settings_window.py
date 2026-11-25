"""Tests for SettingsWindow and cookie cleaning utilities."""

import unittest
from src.ui.settings_window import clean_cookie_val


class SettingsWindowCookieTests(unittest.TestCase):
    def test_clean_cookie_val_raw_token(self):
        token = "sk-ant-sid01-abcdef123456"
        self.assertEqual(clean_cookie_val(token), token)

    def test_clean_cookie_val_with_quotes_and_whitespace(self):
        token = "  \"sk-ant-sid01-abcdef123456\"  \n"
        self.assertEqual(clean_cookie_val(token), "sk-ant-sid01-abcdef123456")

    def test_clean_cookie_val_header_format(self):
        raw = "sessionKey=sk-ant-sid01-abcdef123456; other_cookie=value"
        self.assertEqual(clean_cookie_val(raw), "sk-ant-sid01-abcdef123456")

    def test_clean_cookie_val_colon_format(self):
        raw = "sessionKey: sk-ant-sid01-abcdef123456"
        self.assertEqual(clean_cookie_val(raw), "sk-ant-sid01-abcdef123456")

    def test_clean_cookie_val_tab_separated_devtools_row(self):
        raw = "sessionKey\tsk-ant-sid01-abcdef123456\tclaude.ai\t/"
        self.assertEqual(clean_cookie_val(raw), "sk-ant-sid01-abcdef123456")

    def test_clean_cookie_val_custom_key_name(self):
        raw = "myKey=custom_val_123; foo=bar"
        self.assertEqual(clean_cookie_val(raw, "myKey"), "custom_val_123")

    def test_apply_ignores_org_tested_with_another_key(self):
        from unittest.mock import MagicMock
        from src.ui.settings_window import SettingsWindow

        # No window: every Tk variable _apply() reads is a stand-in.
        win = MagicMock()
        win._metric_order, win._flyout_only_keys = [], set()
        win._last_tested = ("fake_key_a", "org_a")
        cfg = win.cfg_mgr.config
        cfg.session_key, cfg.org_id = "fake_old_key", "org_old"

        win.key_var.get.return_value = "fake_key_b"
        SettingsWindow._apply(win)
        self.assertEqual((cfg.session_key, cfg.org_id), ("fake_key_b", ""))

        win.key_var.get.return_value = "fake_key_a"
        SettingsWindow._apply(win)
        self.assertEqual((cfg.session_key, cfg.org_id), ("fake_key_a", "org_a"))

    def test_settings_window_renders(self):
        import tkinter as tk
        from src.core.config import ConfigManager
        from src.ui.settings_window import SettingsWindow

        root = tk.Tk()
        root.withdraw()
        try:
            cfg_mgr = ConfigManager()
            win = SettingsWindow(root, cfg_mgr, lambda cfg: None)
            win.window.update()
            self.assertIsNotNone(win.window)
            self.assertTrue(win.window.winfo_exists())
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
