import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import guild_settings as gs


class GuildSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sub" / "guild_settings.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_get_and_reload(self):
        settings = gs.GuildSettings(self.path)
        self.assertIsNone(settings.get(1, "b50_layout"))
        self.assertIsNone(settings.get(None, "b50_layout"))
        asyncio.run(settings.set(1, "b50_layout", "band"))
        asyncio.run(settings.set(2, "b50_layout", "focus"))
        self.assertEqual(settings.get(1, "b50_layout"), "band")
        reloaded = gs.GuildSettings(self.path)
        self.assertEqual(reloaded.get(1, "b50_layout"), "band")
        self.assertEqual(reloaded.get(2, "b50_layout"), "focus")
        self.assertEqual(json.loads(self.path.read_text())["1"], {"b50_layout": "band"})

    def test_broken_file_starts_empty(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json")
        with self.assertLogs("alpaca_bot.guild_settings", "WARNING"):
            settings = gs.GuildSettings(self.path)
        self.assertIsNone(settings.get(1, "b50_layout"))
        asyncio.run(settings.set(1, "b50_layout", "band"))
        self.assertEqual(gs.GuildSettings(self.path).get(1, "b50_layout"), "band")


class LayoutResolutionTests(unittest.TestCase):
    def test_unknown_saved_layout_falls_back(self):
        import main
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = gs.GuildSettings(Path(tmp.name) / "s.json")
        asyncio.run(settings.set(1, main.LAYOUT_SETTING, "removed-layout"))
        asyncio.run(settings.set(2, main.LAYOUT_SETTING, "band"))
        original = main.settings
        main.settings = settings
        try:
            self.assertEqual(main.guild_layout(1), main.default_layout())
            self.assertEqual(main.guild_layout(2), "band")
            self.assertEqual(main.guild_layout(None), main.default_layout())
        finally:
            main.settings = original


if __name__ == "__main__":
    unittest.main()
