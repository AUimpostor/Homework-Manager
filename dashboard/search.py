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

from functools import lru_cache

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QCursor, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QGraphicsOpacityEffect,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from dashboard.constants import ACCENT
from dashboard.theme import DARK_MODE, theme_color, theme_stylesheet
from dashboard.widgets.painting import _paint_pixel_border, make_icon
from dashboard.widgets.text import MarkdownItemDelegate, MarkdownLineEdit
from inline_markdown import inline_tooltip
from pypinyin import Style, lazy_pinyin


@lru_cache(maxsize=8192)
def search_variants(text):
    text = str(text).casefold()
    characters = lazy_pinyin(text, style=Style.NORMAL, errors=lambda value: list(value))
    initials = lazy_pinyin(text, style=Style.FIRST_LETTER, errors=lambda value: list(value))
    return text, "".join(characters).casefold(), "".join(initials).casefold()


def matches_query(query, *texts):
    terms = str(query).casefold().split()
    variants = tuple(variant for text in texts for variant in search_variants(text))
    return all(any(term in variant for variant in variants) for term in terms)


class SearchLineEdit(MarkdownLineEdit):
    BORDER_WIDTH = 2
    MAX_WIDTH = 520

    def configure_responsive(self, scale=1.0):
        self.setMinimumWidth(0)
        limit = round(self.MAX_WIDTH * scale)
        self.setMaximumWidth(limit)
        self.setFixedHeight(self.fontMetrics().height() + round(12 * scale))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.set_border_width(self.BORDER_WIDTH * scale)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._border_width = self.BORDER_WIDTH
        self._search_icon_opacity = 1.0
        self._indicator_animation = QVariantAnimation(self)
        self._indicator_animation.setDuration(150)
        self._indicator_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._indicator_animation.valueChanged.connect(self._set_indicator_progress)
        self.textChanged.connect(self._animate_indicators)
        self._clear_opacity = None

    def setClearButtonEnabled(self, enabled):
        super().setClearButtonEnabled(enabled)
        button = self.findChild(QToolButton)
        if button is None or self._clear_opacity is not None:
            return
        effect = QGraphicsOpacityEffect(button)
        effect.setOpacity(0.0 if not self.text() else 1.0)
        button.setGraphicsEffect(effect)
        self._clear_opacity = effect
        self._animate_indicators(self.text())

    def _animate_indicators(self, text):
        self._indicator_animation.stop()
        self._indicator_animation.setStartValue(self._search_icon_opacity)
        self._indicator_animation.setEndValue(0.0 if text else 1.0)
        self._indicator_animation.start()

    def _set_indicator_progress(self, value):
        self._search_icon_opacity = float(value)
        if self._clear_opacity is not None:
            self._clear_opacity.setOpacity(1.0 - self._search_icon_opacity)
        self.update()

    def set_border_width(self, width):
        width = max(1, round(width))
        if width != self._border_width:
            self._border_width = width
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        # Paint the outline as one surface. The left extension is only used
        # for the animated reveal; the editor always owns its right edge.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        color = QColor(ACCENT if self.hasFocus() else ("#697781" if DARK_MODE else "#303030"))
        if not self.hasFocus() and not DARK_MODE:
            color.setAlpha(150)
        border = _paint_pixel_border(self, painter, color, self._border_width)
        if border is None:
            painter.end()
            return
        self._draw_search_icon(painter, border)
        painter.end()

    def _draw_search_icon(self, painter, border):
        height = self.height()
        size = max(12, round(height * 0.48))
        margin = max(4.0, height * 0.19)
        rect = QRect(round(self.width() - border - margin - size),
                     round((height - size) / 2), size, size)
        icon = make_icon("\uE721", "#b5c2c9" if DARK_MODE else "#6e6a72", size)
        painter.save()
        painter.setOpacity(self._search_icon_opacity)
        if not self.hasFocus():
            painter.setOpacity(self._search_icon_opacity * 150 / 255)
        icon.paint(painter, rect)
        painter.restore()


class GlobalSearchPopup(QListWidget):
    activated = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setObjectName("globalSearchResults")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setItemDelegate(MarkdownItemDelegate(self))
        self.itemClicked.connect(self._activate_item)
        self.itemActivated.connect(self._activate_item)
        self._source = None
        self._row_height = 40
        self._icon_size = 20
        self._scale = None
        self._entries = ()
        self._source_width = None

    def _apply_result_scale(self, scale):
        self._scale = scale
        self._row_height = max(32, round(42 * scale))
        self._icon_size = max(16, round(20 * scale))
        self.setIconSize(QSize(self._icon_size, self._icon_size))
        self.setStyleSheet(theme_stylesheet(
            f"""
            QListWidget#globalSearchResults {{
                background: #f2f2f2;
                color: #242328;
                border: 1px solid #7a7a7a;
                border-radius: 0px;
                padding: 0px;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {max(10, round(14 * scale))}px;
            }}
            QListWidget#globalSearchResults::item {{
                padding: 0px {max(6, round(10 * scale))}px;
                border: none;
            }}
            QListWidget#globalSearchResults::item:hover {{
                background: #e4e4e4;
            }}
            QListWidget#globalSearchResults::item:selected {{
                background: #d8d8d8;
                color: #242328;
            }}
            QListWidget#globalSearchResults::item:disabled {{
                color: #777777;
            }}
            """
        ))

    def show_for(self, source, entries, scale):
        self._source = source
        same_size = self._scale == scale and self._source_width == source.width()
        if self._scale != scale:
            self._apply_result_scale(scale)
        self._source_width = source.width()
        # 连续输入时相同的前缀不需要重建图标、提示和分隔线
        keep = 0
        if same_size:
            for old, new in zip(self._entries, entries):
                if old != new:
                    break
                keep += 1
        self._entries = tuple(entries)
        if keep:
            self.setCurrentRow(-1)
            self.verticalScrollBar().setValue(0)
            while self.count() > keep:
                self.takeItem(self.count() - 1)
        else:
            self.clear()
        icons = {}
        for entry in entries[keep:]:
            if entry is None:
                separator = QListWidgetItem()
                separator.setFlags(Qt.ItemFlag.NoItemFlags)
                separator.setSizeHint(
                    QSize(source.width(), max(7, round(9 * scale)))
                )
                self.addItem(separator)
                line_host = QWidget(self)
                line_host.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                )
                line_layout = QHBoxLayout(line_host)
                margin_x = max(6, round(10 * scale))
                margin_y = max(3, round(4 * scale))
                line_layout.setContentsMargins(
                    margin_x, margin_y, margin_x, margin_y
                )
                line_layout.setSpacing(0)
                line = QFrame(line_host)
                line.setFixedHeight(max(1, round(scale)))
                line.setStyleSheet("background: {}; border: none;".format(theme_color("#cdcdcd")))
                line_layout.addWidget(line)
                self.setItemWidget(separator, line_host)
                continue
            glyph = entry["glyph"]
            key = glyph if isinstance(glyph, (str, tuple)) else repr(glyph)
            if key not in icons:
                icons[key] = make_icon(glyph, theme_color(ACCENT), self._icon_size)
            item = QListWidgetItem(icons[key], entry["title"])
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(inline_tooltip(entry["description"]))
            item.setSizeHint(QSize(source.width(), self._row_height))
            self.addItem(item)
        if not entries:
            item = QListWidgetItem("未找到匹配的结果")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setSizeHint(QSize(source.width(), self._row_height))
            self.addItem(item)

        visible_rows = max(1, min(7, self.count()))
        width = max(160, source.width())
        height = sum(
            self.item(row).sizeHint().height() for row in range(visible_rows)
        ) + 2
        self.setFixedSize(width, height)
        position = source.mapToGlobal(QPoint(0, source.height()))
        screen = QApplication.screenAt(position) or source.window().screen()
        if screen is not None:
            available = screen.availableGeometry()
            source_top = source.mapToGlobal(QPoint(0, 0)).y()
            if position.y() + height > available.bottom() + 1:
                above = source_top - height
                if above >= available.top():
                    position.setY(above)
            position.setX(
                max(
                    available.left(),
                    min(position.x(), available.right() - width + 1),
                )
            )
        self.move(position)
        self.show()
        self.raise_()

    def _activate_item(self, item):
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if entry is not None:
            self.activated.emit(entry)


class GlobalSearchController(QObject):
    def __init__(self, dashboard, sources):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.sources = tuple(sources)
        self.popup = GlobalSearchPopup(dashboard)
        self.popup.activated.connect(self._activate)
        self._active_source = None
        self._ime_composing = False
        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.timeout.connect(self._focus_home_search)
        dashboard._stack.currentChanged.connect(self.restore_home_focus)
        for source in self.sources:
            source.installEventFilter(self)
            source.textChanged.connect(self._text_changed)

    def restore_home_focus(self):
        self._focus_timer.start(0)

    def _focus_home_search(self):
        window = self.dashboard
        search = getattr(window, "search", None)
        if (search is not None and search.isVisible() and not search.hasFocus()
                and window._stack.currentWidget() is window._home_scroll_area
                and QApplication.activeWindow() is window
                and QApplication.mouseButtons() == Qt.MouseButton.NoButton
                and QApplication.activePopupWidget() is None
                and window._popup_layer is None and not window._closing):
            search.setFocus(Qt.FocusReason.OtherFocusReason)

    def register_source(self, source):
        if source in self.sources:
            return
        self.sources = self.sources + (source,)
        source.installEventFilter(self)
        source.textChanged.connect(self._text_changed)

    def unregister_source(self, source):
        self.sources = tuple(item for item in self.sources if item is not source)
        source.removeEventFilter(self)
        source.textChanged.disconnect(self._text_changed)
        if self._active_source is source:
            self._active_source = None
            self._ime_composing = False
            self.popup.hide()

    def _text_changed(self, _text):
        self._update(self.sender())

    def _search_index(self):
        dashboard = self.dashboard
        # Pages are loaded lazily and can acquire new rows after registration.
        key = (id(dashboard._feature_search_entries), tuple(
            (name, id(registration), id(page), len(getattr(page, "_search_items", ())))
            for name, registration in dashboard._page_registry.items()
            for page in (dashboard._page_instances.get(name),)
        ))
        if key != getattr(self, "_index_key", None):
            self._index = [
                (entry, entry["title"].casefold(),
                 search_variants(" ".join((entry["title"], entry["description"]))))
                for entry in dashboard._global_search_entries()
            ]
            self._index_key = key
        return self._index

    def _update(self, source):
        if source not in self.sources:
            return
        self._active_source = source
        for other in self.sources:
            if other is source:
                continue
            blocked = other.blockSignals(True)
            other.setText(source.text())
            other.blockSignals(blocked)

        query = source.text().strip().casefold()
        if not query:
            self.popup.hide()
            return
        ranked = []
        for order, (entry, title, variants) in enumerate(self._search_index()):
            if not all(any(term in variant for variant in variants) for term in query.split()):
                continue
            target = entry["target"]
            if target[0] in ("home", "component"):
                group = 0
            elif target[2] is None:
                group = 1
            else:
                group = 2
            if title == query:
                rank = 0
            elif title.startswith(query):
                rank = 1
            elif query in title:
                rank = 2
            else:
                rank = 3
            ranked.append((group, rank, order, entry))
        ranked.sort(key=lambda item: (item[0], item[1], item[2]))
        results = []
        previous_group = None
        for group, _rank, _order, entry in ranked:
            if previous_group is not None and group != previous_group:
                results.append(None)
            results.append(entry)
            previous_group = group
        self.popup.show_for(source, results, self.dashboard._scale)

    def refresh(self):
        if self.popup.isVisible() and self._active_source is not None:
            self._update(self._active_source)

    def eventFilter(self, watched, event):
        if ((watched is self.dashboard and event.type() == QEvent.Type.WindowActivate)
                # Restoring focus during a press cancels the button's click.
                or (event.type() == QEvent.Type.MouseButtonRelease
                    and isinstance(watched, QWidget) and watched.window() is self.dashboard)
                or (watched is getattr(self.dashboard, "search", None)
                    and event.type() in (QEvent.Type.Show, QEvent.Type.FocusOut))
                or (event.type() == QEvent.Type.Hide and isinstance(watched, QWidget)
                    and watched.windowType() == Qt.WindowType.Popup)):
            self.restore_home_focus()
        if watched in self.sources:
            if event.type() == QEvent.Type.InputMethod:
                self._ime_composing = bool(event.preeditString())
        if self.popup.isVisible():
            if event.type() == QEvent.Type.ApplicationDeactivate:
                self.popup.hide()
            elif event.type() == QEvent.Type.WindowActivate and isinstance(
                watched, QWidget
            ):
                if watched.window() not in (self.dashboard, self.popup):
                    self.popup.hide()
            elif (
                watched is self.dashboard
                and event.type() == QEvent.Type.WindowDeactivate
            ):
                active_window = QApplication.activeWindow()
                if active_window is not None and active_window is not self.popup:
                    self.popup.hide()
            elif event.type() == QEvent.Type.MouseButtonPress:
                widget = watched if isinstance(watched, QWidget) else None
                inside_popup = (
                    widget is not None
                    and (widget is self.popup or self.popup.isAncestorOf(widget))
                ) or self.popup.frameGeometry().contains(QCursor.pos())
                if not inside_popup:
                    self.popup.hide()
            elif watched is self.dashboard and event.type() in (
                QEvent.Type.Move,
                QEvent.Type.Resize,
                QEvent.Type.Hide,
            ):
                self.popup.hide()
        if watched in self.sources:
            if event.type() == QEvent.Type.MouseButtonPress:
                if watched.text().strip() and not self.popup.isVisible():
                    self._update(watched)
        return super().eventFilter(watched, event)

    def _activate(self, entry):
        self.popup.hide()
        self.dashboard._activate_search_entry(entry)
