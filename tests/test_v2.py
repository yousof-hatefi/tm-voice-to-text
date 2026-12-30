# -*- coding: utf-8 -*-
"""Automated checks for TM Voice to Text v2 (hotkeys, config, themes)."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import voice_win  # noqa: E402
import voice_hotkey  # noqa: E402


REQUIRED_PALETTE_KEYS = {
    "bg", "surface", "surface_alt", "border", "text", "muted", "faint",
    "accent", "accent_2", "on_accent", "field", "field_border",
    "chip_bg", "chip_border", "chip_text", "live", "live_soft",
    "success", "success_soft", "info", "info_soft", "info_bg", "info_border",
    "error", "error_soft", "hl", "glow", "pattern", "pattern_soft", "shadow",
}


class ThemeTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "app" / "themes.json").read_text(encoding="utf-8"))

    def test_four_themes_with_both_bases(self):
        ids = [t["id"] for t in self.data["themes"]]
        self.assertEqual(ids, ["kashi", "kaghaz", "karbon", "christmas"])
        names = [t["name"] for t in self.data["themes"]]
        self.assertEqual(names, ["کاشی ایرانی", "کاغذ و مرکب", "کربن مات", "کریسمس"])
        self.assertEqual(self.data["default"], {"theme": "kashi", "base": "dark"})
        hex_re = re.compile(r"^#[0-9A-Fa-f]{6}$")
        for theme in self.data["themes"]:
            self.assertEqual(set(theme["bases"]), {"dark", "light"}, theme["id"])
            self.assertTrue(theme.get("motif"))
            self.assertTrue(theme.get("tagline"))
            for base, palette in theme["bases"].items():
                missing = REQUIRED_PALETTE_KEYS - set(palette)
                self.assertFalse(missing, f"{theme['id']}/{base}: {missing}")
                for key in REQUIRED_PALETTE_KEYS - {"shadow"}:
                    self.assertRegex(palette[key], hex_re, f"{theme['id']}/{base}/{key}")
                self.assertRegex(palette["shadow"], r"^rgba\(", f"{theme['id']}/{base}/shadow")

    def test_theme_lookup_and_fallback(self):
        themes = voice_hotkey.load_themes()
        self.assertEqual(voice_hotkey.normalize_theme("christmas", "light", themes), ("christmas", "light"))
        self.assertEqual(voice_hotkey.normalize_theme("nope", "weird", themes), ("kashi", "dark"))
        palette = voice_hotkey.theme_palette(themes, "karbon", "dark")
        self.assertEqual(palette["accent"], "#4CC9F0")


class ConfigTests(unittest.TestCase):
    def _load(self, payload):
        td = tempfile.mkdtemp(prefix="tmvoice-cfg-")
        path = Path(td) / "voice-config.json"
        if payload is not None:
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return voice_hotkey.load_config(path), path

    def test_old_default_hotkey_migrates_to_right_ctrl(self):
        cfg, path = self._load({"hotkey": "ctrl+alt+q", "auto_paste": False, "language": "fa"})
        self.assertEqual(cfg["hotkey"], "rctrl")
        self.assertFalse(cfg["auto_paste"])
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["hotkey"], "rctrl")
        self.assertEqual(saved["theme"], "kashi")
        self.assertEqual(saved["base"], "dark")

    def test_missing_config_uses_v2_defaults(self):
        cfg, _ = self._load(None)
        self.assertEqual(voice_hotkey.DEFAULT_HOTKEY, "rctrl")
        self.assertEqual(cfg["hotkey"], "rctrl")
        self.assertEqual(cfg["theme"], "kashi")
        self.assertEqual(cfg["base"], "dark")
        self.assertTrue(cfg["auto_paste"])

    def test_user_customized_hotkey_is_preserved(self):
        cfg, _ = self._load({"hotkey": "ctrl+shift+space", "theme": "christmas", "base": "light"})
        self.assertEqual(cfg["hotkey"], "ctrl+shift+space")
        self.assertEqual(cfg["theme"], "christmas")
        self.assertEqual(cfg["base"], "light")

    def test_invalid_theme_and_base_fall_back(self):
        cfg, _ = self._load({"hotkey": "rctrl", "theme": "neon", "base": "sepia"})
        self.assertEqual(cfg["theme"], "kashi")
        self.assertEqual(cfg["base"], "dark")


class HotkeyParsingTests(unittest.TestCase):
    def test_right_ctrl_is_tap_only_special_hotkey(self):
        spec = voice_win.parse_hotkey("rctrl")
        self.assertTrue(spec.tap_only)
        self.assertEqual(spec.canonical, "rctrl")
        self.assertEqual(spec.display, "Right Ctrl")
        self.assertEqual(spec.vk, voice_win.VK_RCONTROL)
        self.assertEqual(spec.mods, 0)
        self.assertEqual(voice_win.parse_hotkey("Right Ctrl").canonical, "rctrl")

    def test_classic_combos_still_parse(self):
        spec = voice_win.parse_hotkey("ctrl+alt+q")
        self.assertFalse(spec.tap_only)
        self.assertEqual(spec.canonical, "ctrl+alt+q")
        self.assertEqual(spec.display, "Ctrl+Alt+Q")
        self.assertFalse(voice_win.parse_hotkey("ctrl+shift+space").tap_only)

    def test_tap_detector_accepts_short_single_hold(self):
        det = voice_win.RightCtrlTapDetector(max_hold=0.45, min_hold=0.01)
        self.assertFalse(det.key_down(voice_win.VK_RCONTROL, 10.00))
        self.assertTrue(det.key_up(voice_win.VK_RCONTROL, 10.18))
        # a click far too long is a hold, not a tap
        det.key_down(voice_win.VK_RCONTROL, 20.00)
        self.assertFalse(det.key_up(voice_win.VK_RCONTROL, 20.70))
        # bouncing release without a new down is ignored
        self.assertFalse(det.key_up(voice_win.VK_RCONTROL, 20.75))

    def test_tap_detector_rejects_combos(self):
        det = voice_win.RightCtrlTapDetector()
        det.key_down(voice_win.VK_RCONTROL, 1.0)
        det.key_down(ord("C"), 1.05)
        self.assertFalse(det.key_up(voice_win.VK_RCONTROL, 1.12))
        # next clean tap works again
        det.key_down(voice_win.VK_RCONTROL, 2.0)
        self.assertTrue(det.key_up(voice_win.VK_RCONTROL, 2.10))
        # mouse button during the hold cancels it
        det.key_down(voice_win.VK_RCONTROL, 3.0)
        det.other_activity(3.03)
        self.assertFalse(det.key_up(voice_win.VK_RCONTROL, 3.10))
        # auto-repeat of Right Ctrl itself does not reset the timer
        det.key_down(voice_win.VK_RCONTROL, 4.00)
        det.key_down(voice_win.VK_RCONTROL, 4.15)
        self.assertTrue(det.key_up(voice_win.VK_RCONTROL, 4.30))

    def test_tap_detector_rejects_tap_started_with_other_key_held(self):
        det = voice_win.RightCtrlTapDetector()
        # e.g. Ctrl+C where Ctrl was pressed before Right Ctrl
        det.key_down(voice_win.VK_RCONTROL, 1.0, other_down=True)
        self.assertFalse(det.key_up(voice_win.VK_RCONTROL, 1.08))
        det.key_down(voice_win.VK_RCONTROL, 2.0, other_down=False)
        self.assertTrue(det.key_up(voice_win.VK_RCONTROL, 2.08))
        # a second key-down while already held does not clear the other_down flag
        det.key_down(voice_win.VK_RCONTROL, 3.0, other_down=True)
        det.key_down(voice_win.VK_RCONTROL, 3.05, other_down=False)
        self.assertFalse(det.key_up(voice_win.VK_RCONTROL, 3.10))

    def test_tap_detector_recovers_from_lost_key_up(self):
        det = voice_win.RightCtrlTapDetector(max_hold=0.45)
        det.key_down(voice_win.VK_RCONTROL, 10.0)
        # key-up was lost; much later a fresh press must start a new tap
        det.key_down(voice_win.VK_RCONTROL, 11.0)
        self.assertTrue(det.key_up(voice_win.VK_RCONTROL, 11.09))
        # very short glitches below min_hold are not taps
        det.key_down(voice_win.VK_RCONTROL, 12.0)
        self.assertFalse(det.key_up(voice_win.VK_RCONTROL, 12.005))


if __name__ == "__main__":
    unittest.main(verbosity=2)
