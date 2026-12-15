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

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSequentialAnimationGroup,
    QSize,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QAbstractTextDocumentLayout, QColor, QFont, QIcon, QPainter, QPalette, QPen,
    QPixmap, QTextDocument,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionViewItem,
    QWidget,
)

from dashboard.widgets.text import MarkdownItemDelegate, MarkdownLabel, MarkdownLineEdit
from inline_markdown import draw_inline_text, inline_html
from dashboard.constants import ACCENT
from dashboard.theme import theme_color, theme_stylesheet
from dashboard.search import SearchLineEdit
from dashboard.widgets.painting import _interpolate_color, _paint_pixel_border


class TouchComboBoxItemDelegate(MarkdownItemDelegate):
    """Paint combo-box items without the keyboard focus rectangle."""

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, option, index)


class SettingsComboBox(QComboBox):
    BORDER_WIDTH = 2
    BACKGROUND = QColor(theme_color("#ffffff"))
    NORMAL_BORDER_COLOR = QColor(theme_color("#c8c8c8"))
    HOVER_BORDER_COLOR = QColor(theme_color("#9a9a9a"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
        self._popup_animation = None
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

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    def apply_scale(self, scale):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        self._text_padding = max(6, round(10 * scale))
        self._arrow_width = max(20, round(26 * scale))
        self._arrow_font.setPixelSize(max(8, round(12 * scale)))
        font = QFont(self.font())
        font.setPixelSize(max(10, round(16 * scale)))
        self.setFont(font)
        self.setFixedHeight(max(28, round(36 * scale)))
        self.view().setFont(font)
        if not isinstance(self.view().itemDelegate(), TouchComboBoxItemDelegate):
            self.view().setItemDelegate(TouchComboBoxItemDelegate(self.view()))
        self.view().setStyleSheet(theme_stylesheet(
            f"""
            QAbstractItemView {{
                background: #e8e8e8;
                color: #242328;
                border: 1px solid #9a9a9a;
                padding: 2px 0px;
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

    def enterEvent(self, event):
        if self.isEnabled():
            self._hover_animation.stop()
            self._hover_animation.setStartValue(self._hover_progress)
            self._hover_animation.setEndValue(1.0)
            self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def showPopup(self):
        super().showPopup()
        popup = self.view().window()
        final_geometry = popup.geometry()
        if final_geometry.height() <= 1:
            self._restore_popup_scrollbar()
            return

        combo_top = self.mapToGlobal(QPoint(0, 0)).y()
        start_geometry = QRect(final_geometry)
        start_geometry.setHeight(1)
        if final_geometry.bottom() <= combo_top:
            start_geometry.moveTop(final_geometry.bottom())

        if self._popup_animation is not None:
            self._popup_animation.stop()
        # 滑动展开期间隐藏滚动条，避免滚动条在动画中途闪现或挤压选项宽度
        self.view().setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        # Short popups are prone to geometry/layout feedback during a two-stage
        # animation (especially when the view's size hint or scrollbar changes).
        # Use one animation for them to avoid the visible micro-rebound.
        if final_geometry.height() <= 160:
            self._popup_animation = QPropertyAnimation(popup, b"geometry", self)
            self._popup_animation.setDuration(105)
            self._popup_animation.setStartValue(start_geometry)
            self._popup_animation.setEndValue(final_geometry)
            self._popup_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        else:
            intermediate_geometry = QRect(start_geometry)
            intermediate_geometry.setHeight(max(1, round(final_geometry.height() * 0.72)))
            self._popup_animation = QSequentialAnimationGroup(self)
            fast = QPropertyAnimation(popup, b"geometry", self._popup_animation)
            fast.setDuration(55)
            fast.setStartValue(start_geometry)
            fast.setEndValue(intermediate_geometry)
            fast.setEasingCurve(QEasingCurve.Type.OutCubic)
            slow = QPropertyAnimation(popup, b"geometry", self._popup_animation)
            slow.setDuration(150)
            slow.setStartValue(intermediate_geometry)
            slow.setEndValue(final_geometry)
            slow.setEasingCurve(QEasingCurve.Type.OutQuart)
            self._popup_animation.addAnimation(fast)
            self._popup_animation.addAnimation(slow)

        self._popup_animation.finished.connect(self._restore_popup_scrollbar)
        self._popup_animation.start()

    def _restore_popup_scrollbar(self):
        """展开动画结束后恢复按需显示的滚动条"""
        self.view().setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

    def hidePopup(self):
        super().hidePopup()
        self._restore_popup_scrollbar()

    def paintEvent(self, event):
        border_color = _interpolate_color(
            self.NORMAL_BORDER_COLOR, self.HOVER_BORDER_COLOR, self._hover_progress
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(self.rect(), self.BACKGROUND)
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


class SettingsLineEdit(MarkdownLineEdit):
    # 文本框边框与下拉选择框保持同一宽度
    BORDER_WIDTH = SettingsComboBox.BORDER_WIDTH
    NORMAL_BORDER_COLOR = SettingsComboBox.NORMAL_BORDER_COLOR
    HOVER_BORDER_COLOR = SettingsComboBox.HOVER_BORDER_COLOR

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
        self.setStyleSheet(theme_stylesheet("QLineEdit { background: #ffffff; border: none; }"))

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    def _border_color(self):
        return _interpolate_color(
            self.NORMAL_BORDER_COLOR,
            self.HOVER_BORDER_COLOR,
            self._hover_progress,
        )

    def set_border_width(self, width):
        # `width` is already scaled by the caller. Preserve it here; subtracting
        # a pixel made every settings line edit thinner than its configured size.
        self._border_width = max(1, round(width))
        self.update()

    def apply_scale(self, scale):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(max(10, round(14 * scale)))
        self.setFont(font)
        self.setFixedHeight(max(28, round(36 * scale)))
        self.setStyleSheet(theme_stylesheet(
            "QLineEdit {{ background: #ffffff; border: none; "
            "color: #242328; padding: 0px {}px; }}".format(max(5, round(8 * scale)))
        ))
        self.update()

    def enterEvent(self, event):
        if self.isEnabled():
            self._hover_animation.stop()
            self._hover_animation.setStartValue(self._hover_progress)
            self._hover_animation.setEndValue(1.0)
            self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(
            self,
            painter,
            self._border_color(),
            self._border_width,
            left_border=True,
            right_border=True,
        )
        painter.end()


class LongTextEdit(QPlainTextEdit):
    """A full-width, wrapping text editor that grows to fit its document."""

    BORDER_WIDTH = SettingsLineEdit.BORDER_WIDTH

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._scale = 1.0
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
        self._text_padding = max(6, round(8 * self._scale))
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
        self._scale = scale
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(max(10, round(14 * scale)))
        self.setFont(font)
        self._text_padding = max(6, round(8 * scale))
        self.document().setDocumentMargin(
            max(2, round(5 * scale)) + self._text_padding
        )
        self.setViewportMargins(0, 0, 0, 0)
        self.setStyleSheet(theme_stylesheet(
            "QPlainTextEdit#longTextEdit { background: #ffffff; "
            "color: #242328; border: none; }"
        ))
        self._queue_height_update()

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.viewport().update()

    def _border_color(self):
        return _interpolate_color(
            SettingsLineEdit.NORMAL_BORDER_COLOR,
            SettingsLineEdit.HOVER_BORDER_COLOR,
            self._hover_progress,
        )

    def _animate_hover(self, hovered):
        if hovered and not self.isEnabled():
            return
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0 if hovered else 0.0)
        self._hover_animation.start()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Enter:
            self._animate_hover(True)
        elif event.type() == QEvent.Type.Leave:
            self._animate_hover(False)
        return super().viewportEvent(event)

    def _formatted_preview(self):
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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(
            self,
            painter,
            self._border_color(),
            self._border_width,
            left_border=True,
            right_border=True,
        )
        painter.end()

    def _minimum_document_height(self):
        margins = self.contentsMargins()
        return (
            self.fontMetrics().lineSpacing() * 3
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


class SettingsColorButton(QPushButton):
    colorChanged = Signal(str)
    BORDER_WIDTH = SettingsComboBox.BORDER_WIDTH

    def __init__(self, color="#000000", parent=None):
        super().__init__(parent)
        parsed = QColor(color)
        self._color = parsed if parsed.isValid() else QColor("#000000")
        self._scale = 1.0
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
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
        self.setFixedSize(round(260 * self._scale), round(32 * self._scale))
        self.setStyleSheet(theme_stylesheet("""
            QPushButton { background: #ffffff; color: #242328;
                border: none; border-radius: 0px;
                text-align: left; padding: 0px 9px; }
            QPushButton:hover { background: #f7f7f7; }
            QPushButton:pressed { background: #eeeeee; }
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

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    def enterEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0)
        self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        border_color = _interpolate_color(
            SettingsComboBox.NORMAL_BORDER_COLOR,
            SettingsComboBox.HOVER_BORDER_COLOR,
            self._hover_progress,
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(self, painter, border_color, self._border_width)
        painter.end()


class DashboardColorButton(QPushButton):
    """Flat color action button with search-style hover border and press feedback."""

    DEFAULT_COLOR = QColor("#C8C8C8")
    BORDER_WIDTH = SearchLineEdit.BORDER_WIDTH

    def __init__(
        self, text="", color=theme_color("#C8C8C8"), parent=None, *,
        disabled_color=None, disabled_text_color=None, customizable_color=True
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
        self._hover_progress = 0.0
        self._press_progress = 0.0
        self._border_width = self.BORDER_WIDTH
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_scale(1.0)
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_animation.setDuration(180)
        self._press_animation = QPropertyAnimation(self, b"pressProgress", self)
        self._press_animation.setDuration(20)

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
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    @Property(float)
    def pressProgress(self):
        return self._press_progress

    @pressProgress.setter
    def pressProgress(self, value):
        self._press_progress = value
        self.update()

    def enterEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0)
        self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_animation.stop()
            self._press_animation.setDuration(20)
            self._press_animation.setStartValue(self._press_progress)
            self._press_animation.setEndValue(1.0)
            self._press_animation.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_animation.stop()
            self._press_animation.setDuration(80)
            self._press_animation.setStartValue(self._press_progress)
            self._press_animation.setEndValue(0.0)
            self._press_animation.start()
        super().mouseReleaseEvent(event)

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
        if not self.isEnabled() and self._disabled_color is not None:
            background = QColor(self._disabled_color)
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
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setFont(self.font())
        text_color = "#242328" if background.lightness() >= 128 else "#ffffff"
        if not self.isEnabled() and self._disabled_text_color is not None:
            text_color = self._disabled_text_color
        elif not self.isEnabled():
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
        self.toggled.connect(self._animate_thumb)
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

    def _animate_thumb(self, checked):
        # 开启时小球由慢到快平移，关闭时按相反曲线回退
        self._thumb_animation.stop()
        self._thumb_animation.setEasingCurve(
            QEasingCurve.Type.InQuad if checked else QEasingCurve.Type.OutQuad
        )
        self._thumb_animation.setStartValue(self._thumb_progress)
        self._thumb_animation.setEndValue(1.0 if checked else 0.0)
        self._thumb_animation.start()

    def sync_checked_visual(self):
        """Synchronize the visual state after signals were temporarily blocked."""
        self._thumb_animation.stop()
        self.thumbProgress = 1.0 if self.isChecked() else 0.0

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        checked = self.isChecked()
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


class NumberSlider(QWidget):
    valueChanged = Signal(int)

    SLIDER_WIDTH = 260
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

        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(minimum, maximum)
        self._slider.setPageStep(max(1, (maximum - minimum) // 10))
        self._slider.valueChanged.connect(self._on_slider_value)
        layout.addWidget(self._slider)

        self._value_label = SliderValueLabel(self)
        self._value_label.setObjectName("settingsValue")
        self._value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._value_label.setToolTip("单击以输入数值")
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
        self._slider.setMinimumHeight(max(24, round(28 * scale)))
        groove_height = max(2, round(4 * scale))
        handle_size = max(12, round(16 * scale))
        handle_margin = max(4, round((handle_size - groove_height) / 2))
        handle_hover_color = QColor(ACCENT).darker(120).name()
        self._slider.setStyleSheet(theme_stylesheet(
            f"""
            QSlider::groove:horizontal {{
                height: {groove_height}px;
                background: #d8d8d8;
                border: none;
            }}
            QSlider::sub-page:horizontal {{
                background: #315E7D;
            }}
            QSlider::add-page:horizontal {{
                background: #d8d8d8;
            }}
            QSlider::handle:horizontal {{
                width: {handle_size}px;
                margin: -{handle_margin}px 0px;
                background: #315E7D;
                border: none;
                border-radius: {handle_size // 2}px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {handle_hover_color};
            }}
            QSlider::handle:horizontal:pressed {{
                background: #69C8D0;
            }}
            """
        ))
        self._value_label.setFixedWidth(value_width)
        self._editor.setFixedWidth(value_width)
        self._editor.set_border_width(self._editor.BORDER_WIDTH * scale)
