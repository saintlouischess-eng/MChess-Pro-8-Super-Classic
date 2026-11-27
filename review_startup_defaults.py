"""Exercise normal first launch and persisted title-screen settings in isolated profiles."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from classic import Classic
from runtime_components import component_dir


class StartupDefaultsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="mcp8-first-launch-")
        self.addCleanup(directory.cleanup)
        self.local_app_data = Path(directory.name)
        self.profile = self.local_app_data / "MChess Pro 8 Super Classic"
        self.settings = self.profile / "settings.json"

    def open_app(self):
        root = Mock()
        root.winfo_screenwidth.return_value = 1280
        root.winfo_screenheight.return_value = 960
        isolated = {"LOCALAPPDATA": str(self.local_app_data), "MCHESS_CLASSIC_COMPONENTS": str(component_dir())}
        with patch.dict(os.environ, isolated), patch("classic.tk.Canvas"):
            app = Classic(root, bridge=Mock())
        self.addCleanup(app.close)
        self.assertEqual(app.folder, self.profile)
        return app

    def test_fresh_title_waits_and_dismissal_does_not_disable_it(self):
        self.assertFalse(self.profile.exists())
        app = self.open_app()
        self.assertTrue(app.showing_splash)
        self.assertIsNone(app.clock_mark)
        self.assertEqual(app.moves, [])
        self.assertEqual(app.screen.render(app).tobytes(), app.screen.splash().tobytes())

        # F5 normally reverses the board. The first key must only dismiss the title.
        app.keyboard(SimpleNamespace(widget=app.root, keysym="F5", state=0, char=""))
        self.assertFalse(app.showing_splash)
        self.assertFalse(app.flipped)
        app.close()
        self.assertIs(json.loads(self.settings.read_text(encoding="utf-8"))["splash"], True)
        self.assertTrue(self.open_app().showing_splash)

    def test_display_menu_opt_out_survives_restart(self):
        app = self.open_app()
        app.dismiss_splash()
        toggle, checked = next(
            (action, checked) for menu in app.menus for label, action, checked in menu
            if label == "Startup title screen"
        )
        self.assertTrue(checked())
        toggle()
        self.assertFalse(checked())
        app.close()
        self.assertIs(json.loads(self.settings.read_text(encoding="utf-8"))["splash"], False)
        self.assertFalse(self.open_app().showing_splash)

    def test_old_settings_without_splash_get_default_and_keep_player(self):
        self.profile.mkdir()
        self.settings.write_text(json.dumps({"player": "Legacy player"}), encoding="utf-8")
        app = self.open_app()
        self.assertTrue(app.showing_splash)
        self.assertEqual(app.prefs["player"], "Legacy player")
        app.close()
        saved = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertIs(saved["splash"], True)
        self.assertEqual(saved["player"], "Legacy player")


if __name__ == "__main__":
    unittest.main()
