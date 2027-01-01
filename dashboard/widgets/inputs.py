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

import re
import calendar
from datetime import datetime

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    Property,
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRect,
    QRectF,
    QVariantAnimation,
    QSignalBlocker,
    QSize,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QAbstractTextDocumentLayout, QColor, QFont, QIcon, QPainter, QPalette, QPen,
    QPixmap, QRegion, QSyntaxHighlighter, QTextDocument, QTextLayout,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QListView,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QStyleOptionViewItem,
    QWidget,
)

from dashboard.widgets.text import MarkdownItemDelegate, MarkdownLabel, MarkdownLineEdit
from inline_markdown import draw_inline_text, inline_html
from dashboard.constants import ACCENT
from dashboard.theme import theme_color, theme_stylesheet
from dashboard.search import SearchLineEdit
from dashboard.window_effects import InputGuard, PressScaleController
from dashboard.widgets.painting import _interpolate_color, _paint_pixel_border, make_icon


class TouchComboBoxItemDelegate(MarkdownItemDelegate):
    """Paint combo-box items without the keyboard focus rectangle."""

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, option, index)


class ComboPopupView(QListView):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(
            self.viewport(), painter, QColor(theme_color("#9a9a9a")), 1,
            force_single_pixel=True,
        )
        painter.end()


class _YearListModel(QAbstractListModel):
    """Provide the years available in the date picker."""

    def __init__(self, minimum, maximum, parent=None):
        super().__init__(parent)
        self.minimum = minimum
        self.maximum = maximum

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.maximum - self.minimum + 1

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < self.rowCount():
            return None
        year = index.row() + self.minimum
        if role == Qt.ItemDataRole.DisplayRole:
            return str(year)
        if role == Qt.ItemDataRole.UserRole:
            return year
        return None


class SettingsTimeEdit(QWidget):
    """A compact text field with an in-window time picker."""

    textChanged = Signal(str)

    def __init__(self, dashboard, precision="minute", parent=None, *, include_date=False, ranges=None, output=None):
        super().__init__(parent)
        self.dashboard = dashboard
        self.precision = precision
        self.include_date = include_date
        self.output = output or (("YYYY-MM-DD " if include_date else "") + {"hour": "hh", "minute": "hh:mm", "second": "hh:mm:ss"}[precision])
        self.ranges = {
            "year": (2020, 2050), "month": (1, 12), "day": (1, 31),
            "hour": (0, 23), "minute": (0, 59), "second": (0, 59),
        }
        for key, bounds in (ranges or {}).items():
            default_min, default_max = self.ranges[key]
            self.ranges[key] = (bounds.get("minimum", default_min), bounds.get("maximum", default_max))
        self._scale = 1.0
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.editor = SettingsLineEdit()
        self.editor.textChanged.connect(self.textChanged)
        self.button = DashboardColorButton("选择时间")
        self.button.clicked.connect(self._open_picker)
        layout.addWidget(self.editor)
        layout.addWidget(self.button)
        layout.addStretch(1)

    def text(self):
        return self.editor.text()

    def setText(self, value):
        self.editor.setText(value)

    def apply_scale(self, scale):
        self._scale = scale
        self.layout().setSpacing(round(8 * scale))
        self.editor.apply_scale(scale)
        self.button.apply_scale(scale)
        self.button.setFixedWidth(max(round(100 * scale), self.button.minimumWidth()))
        self.editor.setFixedWidth(max(1, round(NumberSlider.SLIDER_WIDTH * scale) - self.button.width() - self.layout().spacing()))

    def _open_picker(self):
        from PySide6.QtWidgets import QVBoxLayout
        from dashboard.widgets.layouts import FlowLayout

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(round(16 * self._scale))

        def add_field(row, label, selector):
            group = QWidget()
            group_layout = QHBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(round(8 * self._scale))
            title = MarkdownLabel(label)
            title.setFixedWidth(round(20 * self._scale))
            group_layout.addWidget(title)
            selector.apply_scale(self._scale)
            selector.setFixedWidth(round(100 * self._scale))
            group_layout.addWidget(selector)
            row.addWidget(group)

        tokens = {"YYYY": ("年", "year"), "MM": ("月", "month"), "DD": ("日", "day"),
                  "hh": ("时", "hour"), "mm": ("分", "minute"), "ss": ("秒", "second")}
        pattern = re.compile("YYYY|MM|DD|hh|mm|ss")
        present = pattern.findall(self.output)
        parse_pattern = ""
        offset = 0
        for match in pattern.finditer(self.output):
            parse_pattern += re.escape(self.output[offset:match.start()]) + rf"(?P<{tokens[match.group()][1]}>\d{{{4 if match.group() == 'YYYY' else 2}}})"
            offset = match.end()
        parse_pattern += re.escape(self.output[offset:])
        match = re.fullmatch(parse_pattern, self.text().strip())
        now = datetime.now()
        selected = {key: int(value) for key, value in match.groupdict().items()} if match else {}
        controls = {}
        if any(token in present for token in ("YYYY", "MM", "DD")):
            date_row = FlowLayout(spacing=round(12 * self._scale), alignment=Qt.AlignmentFlag.AlignLeft)
            for token, label, key in (
                ("YYYY", "年", "year"), ("MM", "月", "month"), ("DD", "日", "day"),
            ):
                if token not in present:
                    continue
                current = selected.get(key, getattr(now, key))
                selector = SettingsComboBox()
                minimum, maximum = self.ranges[key]
                if key == "year":
                    selector.setModel(_YearListModel(minimum, maximum, selector))
                    selector.view().setUniformItemSizes(True)
                else:
                    for value in range(minimum, maximum + 1):
                        selector.addItem(str(value), value)
                selector.setCurrentIndex(max(minimum, min(maximum, current)) - minimum)
                add_field(date_row, label, selector)
                controls[key] = selector
            def update_days():
                day = controls.get("day")
                if day is None:
                    return
                year = controls["year"].currentData() if "year" in controls else 2024
                month = controls["month"].currentData() if "month" in controls else None
                minimum, maximum = self.ranges["day"]
                last = min(maximum, calendar.monthrange(year, month)[1] if month else 31)
                previous = day.currentData()
                with QSignalBlocker(day):
                    day.clear()
                    for value in range(minimum, last + 1):
                        day.addItem(str(value), value)
                    day.setCurrentIndex(day.findData(max(minimum, min(previous, last))))
            for key in ("year", "month"):
                if key in controls:
                    controls[key].currentIndexChanged.connect(update_days)
            update_days()
            layout.addLayout(date_row)
        row = FlowLayout(spacing=round(12 * self._scale), alignment=Qt.AlignmentFlag.AlignLeft)
        for token, label, key in (("hh", "时", "hour"), ("mm", "分", "minute"), ("ss", "秒", "second")):
            if token not in present:
                continue
            selector = SettingsComboBox()
            minimum, maximum = self.ranges[key]
            for value in range(minimum, maximum + 1):
                selector.addItem(f"{value:02d}", value)
            value = selected.get(key, getattr(now, key))
            selector.setCurrentIndex(max(minimum, min(maximum, value)) - minimum)
            add_field(row, label, selector)
            controls[key] = selector
        layout.addLayout(row)
        def commit():
            value = pattern.sub(lambda m: f"{controls[tokens[m.group()][1]].currentData():0{4 if m.group() == 'YYYY' else 2}d}", self.output)
            self.setText(value)
            self.dashboard.close_popup_page()

        from dashboard.page_layout import build_standard_popup_footer
        content.popup_footer = build_standard_popup_footer(content, [{
            "type": "actions", "buttons": [
                {"label": "取消", "callback": self.dashboard.close_popup_page},
                {"label": "确定", "color": ACCENT, "callback": commit},
            ],
        }], self.dashboard)
        self.dashboard.show_top_level_popup("选择时间", custom_content=content)


def _file_type_filter(file_types):
    if file_types is None:
        return "所有文件 (*)"
    entries = (
        [part.strip() for part in file_types.split(";;")]
        if isinstance(file_types, str)
        else [str(part).strip() for part in file_types]
    )
    filters = []
    patterns = []
    for entry in entries:
        if not entry:
            continue
        if "(" in entry and ")" in entry:
            filters.append(entry)
            continue
        pattern = entry
        if not pattern.startswith("*"):
            pattern = "*" + (pattern if pattern.startswith(".") else "." + pattern)
        if pattern not in patterns:
            patterns.append(pattern)
    if patterns:
        filters.insert(0, "支持的文件 ({})".format(" ".join(patterns)))
    return ";;".join(filters) if filters else "所有文件 (*)"


class SettingsBrowseEdit(QWidget):
    """A compact path field with a Browse button that selects a file or folder."""

    textChanged = Signal(str)

    def __init__(self, file_types=None, parent=None, *, title="选择文件", button_text="浏览", directory=False):
        super().__init__(parent)
        self._file_types = file_types
        self._title = title
        self._directory = directory
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.editor = SettingsLineEdit()
        self.editor.textChanged.connect(self.textChanged)
        self.button = DashboardColorButton(button_text)
        self.button.clicked.connect(self._browse)
        layout.addWidget(self.editor)
        layout.addWidget(self.button)
        layout.addStretch(1)
        self.apply_scale(1.0)

    def text(self):
        return self.editor.text()

    def setText(self, value):
        self.editor.setText(value)

    def apply_scale(self, scale):
        self.layout().setSpacing(round(8 * scale))
        self.editor.apply_scale(scale)
        self.button.apply_scale(scale)
        self.button.setFixedWidth(max(round(100 * scale), self.button.minimumWidth()))
        self.editor.setFixedWidth(max(
            1,
            round(NumberSlider.SLIDER_WIDTH * scale)
            - self.button.width()
            - self.layout().spacing(),
        ))

    def _browse(self):
        initial = self.editor.text().strip()
        if self._directory:
            path = QFileDialog.getExistingDirectory(
                self.window(), self._title, initial
            )
        else:
            path, _selected = QFileDialog.getOpenFileName(
                self.window(), self._title, initial,
                _file_type_filter(self._file_types),
            )
        if path:
            self.editor.setText(path)


class _HoverAnimation:
    _hover_when_disabled = False

    def _init_hover(self):
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_animation.setDuration(180)

    def _animate_hover(self, hovered):
        if hovered and not self._hover_when_disabled and not self.isEnabled():
            return
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0 if hovered else 0.0)
        self._hover_animation.start()


class _HoverEvents(_HoverAnimation):
    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    def enterEvent(self, event):
        self._animate_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(False)
        super().leaveEvent(event)


class _StandardFieldSize:
    STANDARD_WIDTH = 310
    STANDARD_HEIGHT = 36
    _field_scale = 1.0

    def sizeHint(self):
        size = super().sizeHint()
        size.setWidth(round(self.STANDARD_WIDTH * self._field_scale))
        return size

    def _apply_field_size(self, scale):
        self._field_scale = scale
        self.setFixedHeight(max(28, round(self.STANDARD_HEIGHT * scale)))
        self.updateGeometry()


class PopupExpansion(QVariantAnimation):
    """Reveal the final layout without moving or resizing any rows."""

    def __init__(self, parent):
        super().__init__(parent)
        self._popup = None
        self.setStartValue(0.)
        self.setEndValue(1.)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(self._reveal)
        self.finished.connect(self.finish)

    def expand(self, popup, anchor_y):
        self.finish()
        self._popup = popup
        self._upward = popup.geometry().center().y() < anchor_y
        self._mask = popup.mask()
        self.setDuration(105 if popup.height() <= 160 else 205)
        self._reveal(0.)
        self.start()

    def _reveal(self, progress):
        if self._popup is None:
            return
        rect = self._popup.rect()
        rect.setHeight(max(1, round(rect.height() * progress)))
        if self._upward:
            rect.moveBottom(self._popup.rect().bottom())
        region = QRegion(rect)
        self._popup.setMask(region if self._mask.isEmpty() else region & self._mask)

    def finish(self):
        self.stop()
        if self._popup is not None:
            self._popup.setMask(self._mask)
            self._popup = None


class SettingsComboBox(_StandardFieldSize, _HoverEvents, QComboBox):
    BORDER_WIDTH = 2
    BACKGROUND = QColor(theme_color("#ffffff"))
    NORMAL_BORDER_COLOR = QColor(theme_color("#c8c8c8"))
    HOVER_BORDER_COLOR = QColor(theme_color("#9a9a9a"))

    def minimumSizeHint(self):
        # Long option labels must not widen the entire settings page.
        size = super().minimumSizeHint()
        size.setWidth(min(size.width(), self.sizeHint().width()))
        return size

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setView(ComboPopupView(self))
        self.view().setFrameShape(QFrame.Shape.NoFrame)
        self._border_width = self.BORDER_WIDTH
        self._init_hover()
        self._popup_open = False
        self._popup_animation = PopupExpansion(self)
        self.view().window().installEventFilter(self)
        self._text_padding = 10
        self._arrow_width = 26
        self._arrow_font = QFont("Segoe MDL2 Assets")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setStyleSheet(
            """
            QComboBox {
                background: transparent;
                border: none;
            }
            QComboBox::drop-down {
                border: none;
                width: 0px;
            }
            QComboBox::down-arrow {
                image: none;
                width: 0px;
                height: 0px;
            }
            """
        )
        self.view().setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.apply_scale(1.0)

    def apply_scale(self, scale):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        self._text_padding = max(6, round(10 * scale))
        self._arrow_width = max(20, round(26 * scale))
        self._arrow_font.setPixelSize(max(8, round(12 * scale)))
        font = QFont(self.font())
        font.setPixelSize(max(10, round(16 * scale)))
        self.setFont(font)
        self._apply_field_size(scale)
        self.view().setFont(font)
        if not isinstance(self.view().itemDelegate(), TouchComboBoxItemDelegate):
            self.view().setItemDelegate(TouchComboBoxItemDelegate(self.view()))
        self.view().setStyleSheet(theme_stylesheet(
            f"""
            QAbstractItemView {{
                background: #e8e8e8;
                color: #242328;
                border: none;
                padding: 0px;
                selection-background-color: #315E7D;
                selection-color: #ffffff;
            }}
            QAbstractItemView::item {{
                min-height: {max(24, round(34 * scale))}px;
                padding: 0px {max(6, round(10 * scale))}px;
                border: none;
            }}
            QAbstractItemView::item:selected {{
                background: #315E7D;
                color: #ffffff;
                border: none;
            }}
            QAbstractItemView::item:focus {{
                border: none;
                outline: none;
            }}
            """
        ))
        self.update()

    def _animate_hover(self, hovered):
        hovered = hovered or self._popup_open
        if (self._hover_animation.state() == QPropertyAnimation.State.Running
                and self._hover_animation.endValue() == (1.0 if hovered else 0.0)):
            return
        super()._animate_hover(hovered)

    def showPopup(self):
        self._popup_open = True
        self._animate_hover(True)
        popup = self.view().window()
        if popup is not self.window() and isinstance(popup, QFrame):
            popup.setFrameShape(QFrame.Shape.NoFrame)
        if popup is not self.window() and not popup.windowFlags() & Qt.WindowType.NoDropShadowWindowHint:
            popup.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        super().showPopup()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide) and watched is self.view().window():
            if event.type() == QEvent.Type.Show:
                self._popup_animation.expand(watched, self.mapToGlobal(self.rect().center()).y())
            else:
                self._popup_animation.finish()
        return super().eventFilter(watched, event)

    def hidePopup(self):
        super().hidePopup()
        self._popup_open = False
        self._animate_hover(self.underMouse())

    def paintEvent(self, event):
        border_color = _interpolate_color(
            self.NORMAL_BORDER_COLOR, self.HOVER_BORDER_COLOR,
            self._hover_progress if self.isEnabled() else 0.0,
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(self.rect(), self.BACKGROUND if self.isEnabled() else QColor(theme_color("#f0f0f0")))
        border = _paint_pixel_border(self, painter, border_color, self._border_width)
        if border is None:
            border = 0.0

        text_left = border + self._text_padding
        text_right = self.width() - border - self._arrow_width
        text_rect = QRectF(
            text_left, 0, max(0.0, text_right - text_left), self.height()
        )
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setFont(self.font())
        painter.setPen(QColor(theme_color("#242328" if self.isEnabled() else "#8a8a8a")))
        draw_inline_text(
            painter,
            text_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.currentText(),
            elide=True,
        )

        arrow_rect = QRectF(text_right, 0, self._arrow_width, self.height())
        painter.setFont(self._arrow_font)
        painter.setPen(QColor(theme_color("#5f5f5f" if self.isEnabled() else "#a0a0a0")))
        painter.drawText(arrow_rect, Qt.AlignmentFlag.AlignCenter, "\uE70D")
        painter.end()


def _token_formats(text, matcher):
    # Qt 文本位置使用 UTF-16 码元
    previous = offset = 0
    for match in matcher(text):
        offset += len(text[previous:match.start()].encode("utf-16-le", "surrogatepass")) // 2
        span = QTextLayout.FormatRange()
        span.start = offset
        span.length = len(match[0].encode("utf-16-le", "surrogatepass")) // 2
        fmt = span.format
        fmt.setForeground(QColor(ACCENT))
        span.format = fmt
        yield span
        previous = match.end()
        offset += span.length


class _TemplateHighlighter(QSyntaxHighlighter):
    def __init__(self, document, matcher):
        super().__init__(document)
        self.matcher = matcher

    def highlightBlock(self, text):
        for span in _token_formats(text, self.matcher):
            editor = self.document().parent()
            if isinstance(editor, QWidget) and not editor.isEnabled():
                fmt = span.format
                fmt.setForeground(QColor("#8a8a8a"))
                span.format = fmt
            self.setFormat(span.start, span.length, span.format)


class _TextEditStyle:
    _token_matcher = None

    def _animate_hover(self, hovered):
        super()._animate_hover(hovered or self.hasFocus())

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if hasattr(self, "_hover_animation"):
            self._animate_hover(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if hasattr(self, "_hover_animation"):
            self._animate_hover(self.underMouse())

    def set_template_tokens(self, *tokens):
        self.set_token_matcher(re.compile("|".join(map(re.escape, tokens))).finditer)

    FONT_SIZE = 15
    TEXT_PADDING = 8
    BORDER_WIDTH = SettingsComboBox.BORDER_WIDTH
    NORMAL_BORDER_COLOR = SettingsComboBox.NORMAL_BORDER_COLOR
    HOVER_BORDER_COLOR = SettingsComboBox.HOVER_BORDER_COLOR

    def _apply_text_style(self, scale, *, multiline=False, compact=False):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(max(10, round(self.FONT_SIZE * scale)))
        self.setFont(font)
        padding = max(5, round(self.TEXT_PADDING * scale))
        if compact:
            padding = max(1, round(4 * scale))
        if multiline:
            self.document().setDocumentMargin(padding)
        selector = "QPlainTextEdit" if multiline else "QLineEdit"
        self.setStyleSheet(theme_stylesheet(
            f"{selector} {{ background: #ffffff; border: none; color: #242328; "
            f"padding: 0px {0 if multiline else padding}px; }} "
            f"{selector}:disabled {{ color: #8a8a8a; }}"
        ))
        self.update()

    def _paint_text_border(self, painter):
        color = _interpolate_color(
            self.NORMAL_BORDER_COLOR,
            self.HOVER_BORDER_COLOR,
            self._hover_progress,
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(self, painter, color, self._border_width)


class _SettingsLineEditStyle(_StandardFieldSize, _TextEditStyle, _HoverEvents):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._init_hover()
        self.apply_scale(1.0)

    def set_border_width(self, width):
        # `width` is already scaled by the caller. Preserve it here; subtracting
        # a pixel made every settings line edit thinner than its configured size.
        self._border_width = max(1, round(width))
        self.update()

    def apply_scale(self, scale, *, compact=False):
        self._apply_text_style(scale, compact=compact)
        self._apply_field_size(scale)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        self._paint_text_border(painter)
        painter.end()


class SettingsLineEdit(_SettingsLineEditStyle, MarkdownLineEdit):
    def set_token_matcher(self, matcher):
        self._token_matcher = matcher
        self.update()

    def _token_ranges(self, text):
        return list(_token_formats(text, self._token_matcher))


class SensitiveLineEdit(_SettingsLineEditStyle, QLineEdit):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self.setInputMethodHints(
            Qt.InputMethodHint.ImhHiddenText | Qt.InputMethodHint.ImhSensitiveData
            | Qt.InputMethodHint.ImhNoPredictiveText
        )
        self._reveal_action = self.addAction(
            make_icon("\uE052", "#242328", 16), QLineEdit.ActionPosition.TrailingPosition
        )
        self._reveal_action.setText("显示密码")
        self._reveal_action.triggered.connect(self._toggle_reveal)

    def _toggle_reveal(self):
        self.setFocus()
        self._set_revealed(self.echoMode() == QLineEdit.EchoMode.Password)

    def _set_revealed(self, revealed):
        self.setEchoMode(QLineEdit.EchoMode.Normal if revealed else QLineEdit.EchoMode.Password)
        self._reveal_action.setText("隐藏密码" if revealed else "显示密码")

    def focusOutEvent(self, event):
        self._set_revealed(False)
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self._set_revealed(False)
        super().hideEvent(event)


class LongTextEdit(_TextEditStyle, _HoverAnimation, QPlainTextEdit):
    """A full-width, wrapping text editor that grows to fit its document."""

    MINIMUM_LINES = 3

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self._preview_key = None
            if hasattr(self, "_highlighter"):
                self._highlighter.rehighlight()
            self.viewport().update()

    def set_token_matcher(self, matcher):
        self._token_matcher = matcher
        # 首次着色只改变显示，避免触发页面的自动保存
        with QSignalBlocker(self):
            if hasattr(self, "_highlighter"):
                self._highlighter.setDocument(None)
                self._highlighter.deleteLater()
            self._highlighter = _TemplateHighlighter(self.document(), matcher)
            self._highlighter.rehighlight()
        self._preview_key = None
        self.viewport().update()

    def __init__(self, text="", parent=None, *, disable_rich_text=False):
        super().__init__(parent)
        self._init_hover()
        self.disable_rich_text = disable_rich_text
        self._height_update_pending = False
        self._preview_key = None
        self._preview_document = None
        self.setObjectName("longTextEdit")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.document().documentLayout().documentSizeChanged.connect(
            self._queue_height_update
        )
        self.textChanged.connect(self._queue_height_update)
        self.apply_scale(1.0)
        if text:
            self.setPlainText(str(text))
        self._queue_height_update()

    def apply_scale(self, scale):
        self._apply_text_style(scale, multiline=True)
        self.setViewportMargins(0, 0, 0, 0)
        self._queue_height_update()

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.viewport().update()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Enter:
            self._animate_hover(True)
        elif event.type() == QEvent.Type.Leave:
            self._animate_hover(False)
        return super().viewportEvent(event)

    def _formatted_preview(self):
        if self.disable_rich_text or not self.isEnabled():
            return None
        if self.hasFocus() and not self.isReadOnly():
            return None
        source = self.toPlainText()
        key = (source, self.font(), self.viewport().width(), self.document().documentMargin())
        if key != self._preview_key:
            self._preview_key = key
            self._preview_document = None
            rich = inline_html(source)
            if rich is not None:
                preview = QTextDocument()
                preview.setDefaultFont(self.font())
                preview.setDefaultTextOption(self.document().defaultTextOption())
                preview.setDocumentMargin(self.document().documentMargin())
                preview.setHtml(rich)
                if self._token_matcher:
                    preview.highlighter = _TemplateHighlighter(preview, self._token_matcher)
                    preview.highlighter.rehighlight()
                preview.setTextWidth(self.viewport().width())
                self._preview_document = preview
        return self._preview_document

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.viewport().update()
        self._queue_height_update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.viewport().update()
        self._queue_height_update()

    def paintEvent(self, event):
        preview = self._formatted_preview()
        if preview is None:
            super().paintEvent(event)
        painter = QPainter(self.viewport())
        if preview is not None:
            painter.fillRect(event.rect(), self.palette().brush(QPalette.ColorRole.Base))
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette = self.palette()
            context.clip = QRectF(event.rect())
            preview.documentLayout().draw(painter, context)
        self._paint_text_border(painter)
        painter.end()

    def _minimum_document_height(self):
        margins = self.contentsMargins()
        return (
            self.fontMetrics().lineSpacing() * self.MINIMUM_LINES
            + self.document().documentMargin() * 2
            + self._border_width * 2
            + margins.top()
            + margins.bottom()
        )

    def _document_content_height(self):
        preview = self._formatted_preview()
        if preview is not None:
            return preview.size().height() - 2 * preview.documentMargin()
        height = 0.0
        block = self.document().begin()
        while block.isValid():
            layout = block.layout()
            block_height = sum(
                layout.lineAt(index).height()
                for index in range(layout.lineCount())
            )
            height += max(block_height, self.fontMetrics().lineSpacing())
            block = block.next()
        return height

    def _queue_height_update(self, *_args):
        if self._height_update_pending:
            return
        self._height_update_pending = True
        QTimer.singleShot(0, self._update_height)

    def _update_height(self):
        self._height_update_pending = False
        self.fit_document_height()

    def fit_document_height(self):
        height = self._minimum_document_height()
        if self.isVisible():
            margins = self.contentsMargins()
            height = max(
                height,
                round(self._document_content_height())
                + self._border_width * 2
                + self.document().documentMargin() * 2
                + margins.top()
                + margins.bottom(),
            )
        height = round(height)
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._queue_height_update()

    def showEvent(self, event):
        super().showEvent(event)
        self._queue_height_update()


class SettingsColorButton(_HoverEvents, QPushButton):
    colorChanged = Signal(str)
    BORDER_WIDTH = SettingsComboBox.BORDER_WIDTH

    def __init__(self, color="#000000", parent=None):
        super().__init__(parent)
        parsed = QColor(color)
        self._color = parsed if parsed.isValid() else QColor("#000000")
        self._scale = 1.0
        self._border_width = self.BORDER_WIDTH
        self._init_hover()
        self.clicked.connect(self._choose_color)
        self._refresh()

    def color(self):
        return self._color.name().upper()

    def setColor(self, color):
        # QColor 的 str() 在 PySide6 中是 "QColor.fromRgbF(...)"，无法被
        # QColor(str) 解析，因此对象需直接复制，只有字符串才走文本解析
        parsed = QColor(color) if isinstance(color, QColor) else QColor(str(color))
        if parsed.isValid() and parsed != self._color:
            self._color = parsed
            self._refresh()
            self.colorChanged.emit(self.color())

    def _refresh(self):
        size = max(14, round(18 * self._scale))
        swatch = QPixmap(size, size)
        swatch.fill(self._color)
        painter = QPainter(swatch)
        painter.setPen(QColor("#b8b8b8"))
        painter.drawRect(0, 0, size - 1, size - 1)
        painter.end()
        self.setIcon(QIcon(swatch))
        self.setIconSize(QSize(size, size))
        self.setText(self.color())
        self.setFixedSize(
            round(SettingsComboBox.STANDARD_WIDTH * self._scale),
            max(28, round(SettingsComboBox.STANDARD_HEIGHT * self._scale)),
        )
        self.setStyleSheet(theme_stylesheet("""
            QPushButton { background: #ffffff; color: #242328;
                border: none; border-radius: 0px;
                text-align: left; padding: 0px 9px; }
            QPushButton:hover { background: #f7f7f7; }
            QPushButton:pressed { background: #eeeeee; }
            QPushButton:disabled { background: #f0f0f0; color: #8a8a8a; }
        """))

    def _choose_color(self):
        dashboard = self.window()
        if not hasattr(dashboard, "show_color_picker"):
            raise RuntimeError("颜色选择器需要由仪表盘弹窗承载")
        dashboard.show_color_picker(self._color, self.setColor)

    def apply_scale(self, scale):
        self._scale = scale
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        self._refresh()

    def paintEvent(self, event):
        super().paintEvent(event)
        border_color = _interpolate_color(
            SettingsComboBox.NORMAL_BORDER_COLOR,
            SettingsComboBox.HOVER_BORDER_COLOR,
            self._hover_progress if self.isEnabled() else 0.0,
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(self, painter, border_color, self._border_width)
        painter.end()


class DashboardColorButton(_HoverEvents, QPushButton):
    """Flat color action button with search-style hover border and press feedback."""

    _hover_when_disabled = True

    DEFAULT_COLOR = QColor("#C8C8C8")
    BORDER_WIDTH = SearchLineEdit.BORDER_WIDTH

    def __init__(
        self, text="", color=theme_color("#C8C8C8"), parent=None, *,
        disabled_color=None, disabled_text_color=None, customizable_color=True, primary=False
    ):
        super().__init__(text, parent)
        self._color = QColor(color)
        if not self._color.isValid():
            self._color = QColor(self.DEFAULT_COLOR)
        self._disabled_color = (
            QColor(disabled_color) if disabled_color is not None else None
        )
        self._disabled_text_color = disabled_text_color
        self._customizable_color = customizable_color
        self._primary = primary
        self._init_hover()
        self._press_progress = 0.0
        self._border_width = self.BORDER_WIDTH
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_scale(1.0)
        self._press_animation = QPropertyAnimation(self, b"pressProgress", self)
        self._press_animation.setDuration(20)
        self._press_scale = PressScaleController(
            self, pressed_scale=0.95, pressed_callback=self._set_pressed_feedback, hold_ms=65
        )
        self.released.connect(self._ensure_press_color_visible)

    def color(self):
        return self._color.name().upper()

    def setColor(self, color):
        parsed = QColor(color) if isinstance(color, QColor) else QColor(str(color))
        if parsed.isValid() and parsed != self._color:
            self._color = parsed
            self.update()

    def apply_scale(self, scale):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        self.setMinimumHeight(
            max(round(28 * scale), self.fontMetrics().height() + round(12 * scale))
        )
        self.setMinimumWidth(
            max(1, self.fontMetrics().horizontalAdvance(self.text()) + round(20 * scale))
        )

    @Property(float)
    def pressProgress(self):
        return self._press_progress

    @pressProgress.setter
    def pressProgress(self, value):
        self._press_progress = value
        self.update()

    def _ensure_press_color_visible(self):
        if self._press_animation.endValue() == 1.0:
            self._press_scale.ensure_press_visible(self._press_animation)

    def _set_pressed_feedback(self, pressed):
        self._press_animation.stop()
        self._press_animation.setDuration(20 if pressed else 80)
        self._press_animation.setStartValue(self._press_progress)
        self._press_animation.setEndValue(1.0 if pressed else 0.0)
        self._press_animation.start()

    def contextMenuEvent(self, event):
        event.ignore()

    def paintEvent(self, _event):
        pressed_color = QColor(self._color)
        hue, saturation, value, alpha = pressed_color.getHsv()
        pressed_color = QColor.fromHsv(
            hue, saturation, max(0, value - 18), alpha
        )
        background = _interpolate_color(
            self._color, pressed_color, self._press_progress
        )
        if not self.isEnabled():
            if self._primary:
                background = _interpolate_color(self._color, QColor("#ffffff"), 0.48)
            elif self._disabled_color is not None:
                background = QColor(self._disabled_color)
            else:
                background = _interpolate_color(
                    self._color, QColor(theme_color("#ffffff")), 0.48
                )
        border_color = _interpolate_color(
            self._color.darker(115),
            self._color.darker(130),
            self._hover_progress * (1.0 - self._press_progress),
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(self.rect(), background)
        if self.isEnabled() and self._hover_progress > 0 and self._press_progress < 1:
            _paint_pixel_border(self, painter, border_color, self._border_width)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setFont(self.font())
        text_background = self._color if self._primary else background
        text_color = "#242328" if text_background.lightness() >= 128 else "#ffffff"
        if not self.isEnabled() and not self._primary and self._disabled_text_color is not None:
            text_color = self._disabled_text_color
        elif not self.isEnabled() and not self._primary:
            text_color = "#777777"
        painter.setPen(QColor(text_color))
        icon = self.icon()
        if not icon.isNull():
            icon_size = self.iconSize()
            if icon_size.width() <= 0 or icon_size.height() <= 0:
                icon_size = QSize(16, 16)
            if self.text():
                icon_rect = QRect(
                    8,
                    (self.height() - icon_size.height()) // 2,
                    icon_size.width(),
                    icon_size.height(),
                )
                text_rect = self.rect().adjusted(
                    icon_rect.right() + 6, 0, -8, 0
                )
                alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            else:
                icon_rect = QRect(
                    (self.width() - icon_size.width()) // 2,
                    (self.height() - icon_size.height()) // 2,
                    icon_size.width(),
                    icon_size.height(),
                )
                text_rect = QRect()
                alignment = Qt.AlignmentFlag.AlignCenter
            icon.paint(
                painter,
                icon_rect,
                Qt.AlignmentFlag.AlignCenter,
                QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled,
                QIcon.State.Off,
            )
        else:
            text_rect = self.rect().adjusted(8, 0, -8, 0)
            alignment = Qt.AlignmentFlag.AlignCenter
        draw_inline_text(painter, text_rect, alignment, self.text())
        painter.end()


class SettingsSwitch(QCheckBox):
    def __init__(
        self, text="", parent=None, show_state_text=True, compact=False
    ):
        super().__init__(text, parent)
        self._show_state_text = show_state_text
        self._compact = compact
        self._scale = 1.0
        self._track_width = 46
        self._track_height = 24
        self._text_gap = 10
        self._thumb_progress = 1.0 if self.isChecked() else 0.0
        self._thumb_animation = QPropertyAnimation(
            self, b"thumbProgress", self
        )
        self._thumb_animation.setDuration(180)
        self._thumb_target = self.isChecked()
        self._thumb_pending = False
        self.apply_scale(1.0)

    def apply_scale(self, scale):
        self._scale = scale
        self._track_width = max(
            28, round((36 if self._compact else 46) * scale)
        )
        self._track_height = max(
            18, round((20 if self._compact else 24) * scale)
        )
        self._text_gap = max(
            4, round((6 if self._compact else 10) * scale)
        )
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(
            max(9, round((12 if self._compact else 14) * scale))
        )
        self.setFont(font)
        text = (
            ("开" if self.isChecked() else "关")
            if self._show_state_text else self.text()
        )
        text_width = self.fontMetrics().horizontalAdvance(text)
        self.setFixedSize(
            (
                max(68, round(82 * scale))
                if self._show_state_text
                else self._track_width + self._text_gap + text_width
            ),
            max(24, round(30 * scale)),
        )
        self.update()

    @Property(float)
    def thumbProgress(self):
        return self._thumb_progress

    @thumbProgress.setter
    def thumbProgress(self, value):
        self._thumb_progress = value
        self.update()

    def _animate_thumb(self):
        self._thumb_pending = False
        checked = self.isChecked()
        if checked == self._thumb_target or not self.isVisible() or self.visibleRegion().isEmpty():
            return
        transition = InputGuard.pending_transition(self)
        if transition is not None:
            self._thumb_pending = True
            transition.connect(self._animate_thumb, Qt.ConnectionType.SingleShotConnection)
            return
        self._thumb_target = checked
        # 开启时小球由慢到快平移，关闭时按相反曲线回退
        self._thumb_animation.stop()
        self._thumb_animation.setEasingCurve(
            QEasingCurve.Type.InQuad if checked else QEasingCurve.Type.OutQuad
        )
        self._thumb_animation.setStartValue(self._thumb_progress)
        self._thumb_animation.setEndValue(1.0 if checked else 0.0)
        self._thumb_animation.start()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        checked = self.isChecked()
        # 快照也会触发绘制，等本轮布局和转场启动后再判断真实可见性
        # 从实际状态读取目标，阻断业务信号时也能正常播放
        if checked != self._thumb_target and not self._thumb_pending:
            self._thumb_pending = True
            QTimer.singleShot(0, self, self._animate_thumb)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        disabled = not self.isEnabled()
        track_rect = QRectF(
            0,
            (self.height() - self._track_height) / 2,
            self._track_width,
            self._track_height,
        )
        if disabled:
            off_fill, on_fill = QColor(theme_color("#f6f6f6")), QColor(theme_color("#b9c3c9"))
            off_border = QColor(theme_color("#c3c3c3"))
            off_thumb, on_thumb = QColor(theme_color("#c3c3c3")), QColor(theme_color("#f2f2f2"))
        else:
            off_fill, on_fill = QColor(theme_color("#ffffff")), QColor(ACCENT)
            off_border = QColor(theme_color("#5c5c5c"))
            off_thumb, on_thumb = QColor(theme_color("#4d4d4d")), QColor("#ffffff")
        # 轨道与滑块颜色随小球位移插值，避免瞬间变色
        progress = self._thumb_progress
        border_width = max(1.0, 1.4 * self._scale)
        track_rect.adjust(
            border_width / 2,
            border_width / 2,
            -border_width / 2,
            -border_width / 2,
        )
        border = QPen(_interpolate_color(off_border, on_fill, progress))
        border.setWidthF(border_width)
        painter.setPen(border)
        painter.setBrush(_interpolate_color(off_fill, on_fill, progress))
        radius = track_rect.height() / 2
        painter.drawRoundedRect(track_rect, radius, radius)

        thumb_diameter = max(8.0, self._track_height - 8 * self._scale)
        thumb_margin = (self._track_height - thumb_diameter) / 2
        off_x = track_rect.left() + thumb_margin
        on_x = track_rect.right() - thumb_margin - thumb_diameter
        thumb_x = off_x + (on_x - off_x) * progress
        thumb_rect = QRectF(
            thumb_x,
            track_rect.center().y() - thumb_diameter / 2,
            thumb_diameter,
            thumb_diameter,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_interpolate_color(off_thumb, on_thumb, progress))
        painter.drawEllipse(thumb_rect)

        painter.setPen(QColor(theme_color("#a6a6a6" if disabled else "#242328")))
        painter.setFont(self.font())
        text_left = self._track_width + self._text_gap
        draw_inline_text(
            painter,
            QRectF(text_left, 0, max(0, self.width() - text_left), self.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            (
                ("开" if checked else "关")
                if self._show_state_text else self.text()
            ),
        )
        painter.end()


class SliderValueLabel(MarkdownLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class _NumberSliderTrack(QSlider):
    def paintEvent(self, event):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self)
        dpr = self.devicePixelRatioF()
        y = round((groove.center().y() + 0.5) * dpr - 1.5) / dpr
        height = 3 / dpr
        left = float(groove.left())
        right = float(groove.right() + 1)
        center = handle.center().x() + 0.5
        painter = QPainter(self)
        enabled = self.isEnabled()
        painter.fillRect(QRectF(left, y, right - left, height), QColor(theme_color("#999999" if enabled else "#cccccc")))
        active_color = QColor(ACCENT) if enabled else QColor(theme_color("#aaaaaa"))
        if option.upsideDown:
            painter.fillRect(QRectF(center, y, right - center, height), active_color)
        else:
            painter.fillRect(QRectF(left, y, center - left, height), active_color)
        option.subControls = QStyle.SubControl.SC_SliderHandle
        style.drawComplexControl(QStyle.ComplexControl.CC_Slider, option, painter, self)
        painter.end()


class NumberSlider(QWidget):
    valueChanged = Signal(int)

    SLIDER_WIDTH = 310
    VALUE_WIDTH = 58

    def __init__(self, minimum, maximum, suffix="", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._minimum = minimum
        self._maximum = maximum
        self._suffix = suffix
        self._value = minimum

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._slider = _NumberSliderTrack(Qt.Orientation.Horizontal, self)
        self._slider.setRange(minimum, maximum)
        self._slider.setPageStep(max(1, (maximum - minimum) // 10))
        self._slider.valueChanged.connect(self._on_slider_value)
        layout.addWidget(self._slider)

        self._value_label = SliderValueLabel(self)
        self._value_label.setObjectName("settingsValue")
        self._value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._value_label.clicked.connect(self._begin_edit)
        layout.addWidget(self._value_label)

        self._editor = SettingsLineEdit(parent=self)
        self._editor.setObjectName("settingsValueEditor")
        self._editor.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._editor.hide()
        self._editor.editingFinished.connect(self._commit_edit)
        layout.addWidget(self._editor)

        self._refresh()
        self.apply_scale(1.0)

    def value(self):
        return self._value

    def setValue(self, value):
        value = max(self._minimum, min(self._maximum, int(value)))
        changed = value != self._value
        self._value = value
        self._slider.blockSignals(True)
        self._slider.setValue(value)
        self._slider.blockSignals(False)
        self._refresh()
        if changed:
            self.valueChanged.emit(value)

    def _on_slider_value(self, value):
        if value == self._value:
            return
        self._value = value
        self._refresh()
        self.valueChanged.emit(value)

    def _refresh(self):
        self._value_label.setText("{}{}".format(self._value, self._suffix))

    def _begin_edit(self):
        self._value_label.hide()
        self._editor.setText(str(self._value))
        self._editor.show()
        self._editor.setFocus()
        self._editor.selectAll()

    def _commit_edit(self):
        if not self._editor.isVisible():
            return
        text = self._editor.text().strip()
        try:
            value = int(round(float(text)))
        except ValueError:
            value = self._value
        self._editor.hide()
        self._value_label.show()
        self.setValue(value)

    def apply_scale(self, scale):
        value_width = round(self.VALUE_WIDTH * scale)
        self._slider.setFixedWidth(round(self.SLIDER_WIDTH * scale))
        self._slider.setMinimumHeight(max(24, round(32 * scale)))
        groove_height = max(2, round(2.5 * scale))
        handle_width = max(6, round(9 * scale))
        handle_height = max(18, round(27 * scale))
        handle_margin = max(1, round((handle_height - groove_height) / 2))
        handle_hover_color = QColor(ACCENT).darker(120).name()
        self._slider.setStyleSheet(theme_stylesheet(
            f"""
            QSlider::groove:horizontal {{
                height: {groove_height}px;
                background: #999999;
                border: none;
            }}
            QSlider::sub-page:horizontal {{
                background: #315E7D;
            }}
            QSlider::add-page:horizontal {{
                background: #999999;
            }}
            QSlider::handle:horizontal {{
                width: {handle_width}px;
                margin: -{handle_margin}px 0px;
                background: #315E7D;
                border: none;
                border-radius: {(handle_width + 1) // 2}px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {handle_hover_color};
            }}
            QSlider::handle:horizontal:pressed {{
                background: rgb(211, 211, 211);
            }}
            QSlider::handle:horizontal:disabled {{
                background: #aaaaaa;
            }}
            """
        ))
        self._value_label.setFixedWidth(value_width)
        self._editor.setFixedWidth(value_width)
        self._editor.apply_scale(scale, compact=True)
