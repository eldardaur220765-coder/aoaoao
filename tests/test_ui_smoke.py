from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app import CutStudioWindow


class ApplicationSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_main_window_initializes(self):
        window = CutStudioWindow()
        window.show()
        self.app.processEvents()

        self.assertEqual(len(window.tracks), 5)
        self.assertEqual(window.tracks[0]["type"], "title")
        self.assertIsNotNone(window.timeline)
        self.assertEqual(len(window.timeline.tracks), 5)
        profiles = [window.profile_box.itemData(i) for i in range(window.profile_box.count())]
        self.assertIn((1080, 1920), profiles)
        self.assertIn((1080, 1080), profiles)
        self.assertEqual(len(window.timeline.clip_items), 0)

        window.close()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
