# SPDX-FileCopyrightText: 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# Homework Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Homework Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Homework Manager. If not, see <https://www.gnu.org/licenses/>.

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from dashboard.window_effects import PageRevealOverlay


class PageTransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.button = QPushButton()
        self.addCleanup(self.button.close)
        self.button.resize(1920, 120)
        self.overlay = PageRevealOverlay(self.button)
        self.overlay.setGeometry(self.button.rect())
        self.addCleanup(self.overlay.clear_images)
        self.button.show()
        self.old = QPixmap(self.button.size())
        self.old.fill(Qt.GlobalColor.red)
        self.new = QPixmap(self.button.size())
        self.new.fill(QColor(0, 0, 255, 128))

    def frame(self, ms):
        self.overlay.animation.setCurrentTime(ms)
        image = self.overlay.grab().toImage()
        return image.scaled(self.button.size())

    def test_entry_matches_recording_and_preserves_sidebar_alpha(self):
        self.overlay.play(self.old, self.new, entering=True)
        self.assertEqual(self.overlay.animation.duration(), 500)
        self.assertEqual(self.frame(0).pixelColor(960, 60), QColor("red"))
        for ms, expected in [(17, 32), (67, 16), (117, 11), (200, 6), (383, 1)]:
            frame = self.frame(ms)
            edge = next(x for x in range(60) if frame.pixelColor(x, 60).red() < 250)
            self.assertAlmostEqual(edge, expected, delta=2)
            if ms >= 200:
                self.assertEqual(frame.pixelColor(960, 60), QColor(0, 0, 255, 128))

    def test_back_shrinks_both_pages_toward_center(self):
        self.new.fill(Qt.GlobalColor.blue)
        painter = QPainter(self.new)
        painter.fillRect(0, 0, 100, 120, Qt.GlobalColor.white)
        painter.end()
        self.overlay.play(self.old, self.new, entering=False)
        self.assertEqual(self.overlay.animation.duration(), 450)
        # 旧页红色区域向内收缩，露出白色底边
        frame = self.frame(33)
        self.assertEqual(frame.pixelColor(20, 60), QColor("white"))
        self.assertLess(frame.pixelColor(60, 60).green(), 240)
        # 上一页的蓝色边界从 x < 100 回到原位
        self.assertLess(frame.pixelColor(95, 60).red(), 240)
        self.assertEqual(self.frame(450).pixelColor(95, 60), QColor("white"))

    def test_back_can_be_replaced_by_fade(self):
        self.overlay.play(self.old, self.new, entering=False)
        self.frame(100)
        self.overlay.play(self.old, self.new, entering=True, fade_only=True)
        self.assertEqual(self.overlay.animation.duration(), 200)
        frame = self.frame(50)
        self.assertEqual(frame.pixelColor(0, 60), frame.pixelColor(960, 60))

    def test_click_finishes_tail_and_reaches_control(self):
        events = []
        self.overlay.animation.finished.connect(lambda: events.append("finished"))
        self.button.clicked.connect(lambda: events.append("clicked"))
        self.overlay.play(self.old, self.new, entering=True, loading=True)
        self.assertEqual(self.overlay.animation.duration(), 200)
        self.overlay.play(self.old, self.new, entering=True)
        self.overlay.animation.setCurrentTime(180)
        self.overlay.allow_interruption()
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.assertEqual(events, ["finished", "clicked"])
