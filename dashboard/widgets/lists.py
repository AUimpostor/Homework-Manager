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

from bisect import bisect_left, bisect_right
import time

from shiboken6 import isValid
from PySide6.QtCore import QEasingCurve, QEvent, QLineF, QPropertyAnimation, QRect, QSize, QTimer, QVariantAnimation, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QScrollArea,
    QScroller,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from dashboard.widgets.text import MarkdownLabel, MarkdownMenu
from inline_markdown import inline_html, inline_tooltip
from dashboard.widgets.inputs import DashboardColorButton
from dashboard.widgets.painting import IconLabel, _icon_source, make_icon
from dashboard.widgets.layouts import _ActionFlowHost, anchor_dynamic_content
from dashboard.theme import DARK_MODE, theme_color
from dashboard.constants import ACCENT


class _TapOnlyActivation:
    def __init__(self, *args, **kwargs):
        # Qt can dispatch events while the label applies its initial text
        self._tap_only = False
        self._tap_origin = None
        self._tap_started_at = 0.0
        super().__init__(*args, **kwargs)

    def _set_tap_only(self, enabled):
        self._tap_only = bool(enabled)
        self._touch_active = False
        self._touch_valid = False
        self._touch_origin = None
        self._touch_started_at = 0.0
        if self._tap_only:
            self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)

    def _record_tap_press(self, event):
        if self._tap_only and event.button() == Qt.MouseButton.LeftButton:
            self._tap_origin = event.position().toPoint()
            self._tap_started_at = time.monotonic()

    def _is_valid_tap(self, event):
        if not self._tap_only:
            return True
        origin = self._tap_origin
        self._tap_origin = None
        if origin is None:
            return False
        moved = (event.position().toPoint() - origin).manhattanLength()
        held_ms = (time.monotonic() - self._tap_started_at) * 1000
        return (
            moved < QApplication.startDragDistance()
            and held_ms < QApplication.startDragTime()
        )

    def _handle_tap_touch(self, event):
        if not self._tap_only:
            return False
        event_type = event.type()
        if event_type == QEvent.Type.TouchBegin:
            points = event.points()
            if points:
                self._touch_active = True
                self._touch_valid = True
                self._touch_origin = points[0].position().toPoint()
                self._touch_started_at = time.monotonic()
            event.accept()
            return True
        if event_type in (QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            points = event.points()
            if self._touch_active and points and self._touch_origin is not None:
                moved = (points[0].position().toPoint() - self._touch_origin).manhattanLength()
                held_ms = (time.monotonic() - self._touch_started_at) * 1000
                self._touch_valid = self._touch_valid and (
                    moved < QApplication.startDragDistance()
                    and held_ms < QApplication.startDragTime()
                )
                if event_type == QEvent.Type.TouchEnd:
                    valid = self._touch_valid
                    self._touch_active = False
                    self._touch_origin = None
                    if valid:
                        self.clicked.emit()
            elif event_type == QEvent.Type.TouchEnd:
                self._touch_active = False
                self._touch_origin = None
            event.accept()
            return True
        if event_type == QEvent.Type.TouchCancel:
            self._touch_active = False
            self._touch_valid = False
            self._touch_origin = None
            event.accept()
            return True
        return False


class DashboardListTitle(_TapOnlyActivation, MarkdownLabel):
    clicked = Signal()

    def __init__(self, text="", parent=None, *, tap_only=False):
        super().__init__(text, parent)
        self._set_tap_only(tap_only)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
    def mousePressEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        self._record_tap_press(event)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_valid_tap(event):
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def event(self, event):
        if self._handle_tap_touch(event):
            return True
        return super().event(event)


class _ListLayout(QVBoxLayout):
    """父容器异步跟进高度时，保持行高，超出部分由列表裁剪"""

    def setGeometry(self, rect):
        bounds = QRect(rect)
        bounds.setHeight(self.sizeHint().height())
        super().setGeometry(bounds)


class _CardLayout(QVBoxLayout):
    """Keep the header fixed while the action area is clipped during expansion."""

    def _row_heights(self):
        header = self.itemAt(0)
        action = self.itemAt(1)
        return (
            max(header.sizeHint().height(), header.minimumSize().height()) if header else 0,
            action.widget().maximumHeight() if action and not action.isEmpty() else 0,
        )

    def _content_height(self):
        margins = self.contentsMargins()
        return sum(self._row_heights()) + margins.top() + margins.bottom()

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self._content_height())

    def minimumSize(self):
        return QSize(super().minimumSize().width(), self._content_height())

    def heightForWidth(self, _width):
        return self._content_height()

    def minimumHeightForWidth(self, _width):
        return self._content_height()

    def setGeometry(self, rect):
        QLayout.setGeometry(self, rect)
        if not self.count():
            return
        margins = self.contentsMargins()
        x = rect.x() + margins.left()
        y = rect.y() + margins.top()
        width = max(0, rect.width() - margins.left() - margins.right())
        header_height, action_height = self._row_heights()
        self.itemAt(0).setGeometry(QRect(x, y, width, header_height))
        action = self.itemAt(1)
        if action and not action.isEmpty():
            action.widget().setGeometry(x, y + header_height, width, action_height)


class DashboardListCard(_TapOnlyActivation, QWidget):
    """整张名片可点击；内部按钮会自行接收鼠标事件，不会触发名片点击"""

    clicked = Signal()

    def __init__(self, parent=None, *, tap_only=False):
        super().__init__(parent)
        self._set_tap_only(tap_only)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._deselect_progress = 0.0
        self._deselect_animation = QVariantAnimation(self)
        self._deselect_animation.setDuration(300)
        self._deselect_animation.setStartValue(1.0)
        self._deselect_animation.setEndValue(0.0)
        self._deselect_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._deselect_animation.valueChanged.connect(self._set_deselect_progress)
        self._tap_feedback = QVariantAnimation(self)
        self._tap_feedback.setDuration(160)
        self._tap_feedback.setStartValue(1.0)
        self._tap_feedback.setKeyValueAt(0.35, 1.0)
        self._tap_feedback.setEndValue(0.0)
        self._tap_feedback.valueChanged.connect(self.update)
        self.clicked.connect(self.show_tap_feedback)

    def show_tap_feedback(self):
        self._tap_feedback.stop()
        self._tap_feedback.start()
        self.update()

    def _set_deselect_progress(self, value):
        self._deselect_progress = value
        self.update()

    def set_selected(self, selected):
        was_selected = bool(self.property("selected"))
        self._deselect_animation.stop()
        self.setProperty("selected", selected)
        if was_selected and not selected:
            self._set_deselect_progress(1.0)
            self._deselect_animation.start()
        else:
            self._set_deselect_progress(0.0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._tap_feedback.state() == QVariantAnimation.State.Running:
            painter = QPainter(self)
            color = QColor(theme_color(ACCENT))
            color.setAlpha(round((58 if DARK_MODE else 36) * self._tap_feedback.currentValue()))
            painter.fillRect(self.rect(), color)
            painter.end()
        if self._deselect_progress > 0:
            painter = QPainter(self)
            color = QColor(theme_color(ACCENT))
            color.setAlpha(30 if DARK_MODE else 20)
            painter.fillRect(0, 0, round(self.width() * self._deselect_progress), self.height(), color)
            painter.end()
        parent = self.parentWidget()
        index = self.property("rowIndex")
        if self.property("selected") or (
            isinstance(index, int) and index >= 0
            and isinstance(parent, DashboardSchemaList)
            and parent.selected_index() == index + 1
        ):
            return
        painter = QPainter(self)
        pen = QPen(QColor(theme_color("#e5e5e5")))
        pen.setCosmetic(True)
        pen.setWidth(0)
        painter.setPen(pen)
        y = self.height() - 0.5 / self.devicePixelRatioF()
        painter.drawLine(QLineF(0, y, self.width(), y))

    def mousePressEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._record_tap_press(event)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
            and self._is_valid_tap(event)
        ):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def event(self, event):
        if self._handle_tap_touch(event):
            return True
        return super().event(event)


class DashboardSchemaList(QWidget):
    """声明式卡片列表：卡片直接平铺在自身垂直布局中，不自带滚动区

    高度随内容自然增长，由外层页面滚动区统一滚动，避免出现嵌套滚动
    和被人为截断的列表长度
    """

    selectionChanged = Signal(object)
    VIRTUAL_THRESHOLD = 64
    INITIAL_ROWS = 20

    @staticmethod
    def add_item(records, item):
        """将新卡片插入源列表首位，返回索引供保存失败时回滚

        页面完成校验和保存后再调用 set_data，支持同一份数据对应多个视图
        """
        index = 0
        records.insert(index, item)
        return index

    @staticmethod
    def remove_item(records, index):
        """从源列表移除指定卡片，返回原记录供移动或按原索引回滚"""
        if not 0 <= index < len(records):
            raise IndexError("卡片索引超出范围")
        return records.pop(index)

    def __init__(self, schema, data=(), parent=None):
        super().__init__(parent)
        self.schema = schema
        self._data = list(data or [])
        self._selected_key = None
        self._selected_index = None
        self._expanded_index = None
        self._row_widgets = {}
        self._virtual = False
        self._viewport = None
        self._syncing_rows = False
        self._visible_rows_timer = QTimer(self)
        self._visible_rows_timer.setSingleShot(True)
        self._visible_rows_timer.timeout.connect(self._sync_visible_rows)
        self._spacer_height = None
        self._live_indices = set()
        self._add_widget = None
        self._placeholder = None
        self._refreshing_height = False
        self._height_notify_pending = False
        self._last_flow_width = -1
        self._row_animation = QVariantAnimation(self)
        self._row_animation.setDuration(200)
        self._row_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._row_animation.setStartValue(0.0)
        self._row_animation.setEndValue(1.0)
        self._row_animation.valueChanged.connect(self._advance_rows)
        self._row_animation.finished.connect(self._finish_rows)
        self._transitions = []
        self._expand_animation = QVariantAnimation(self)
        self._expand_animation.setDuration(200)
        self._expand_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._expand_animation.valueChanged.connect(self._advance_expansion)
        self._expand_animation.finished.connect(self._finish_expansion)
        self._expansion_starts = {}
        self._drag_source = None
        self._drag_target = None
        self._drag_start_position = None
        self._drag_global_position = None
        self._drag_active = False
        self._drag_preview = None
        self._drag_offset = None
        self._drag_original_effect = None
        self._drop_animation = None
        self._drop_card = None
        self._drop_preview = None
        self._drop_clear_effect = False
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.setInterval(45)
        self._drag_scroll_timer.timeout.connect(self._auto_scroll_drag)
        self._touch_scroll_locked = False
        self._locked_scroll_viewport = None
        self._action_refresh_timer = QTimer(self)
        self._action_refresh_timer.setSingleShot(True)
        self._action_refresh_timer.setInterval(0)
        self._action_refresh_timer.timeout.connect(self._refresh_action_heights)
        self._layout = _ListLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self.apply_scale(getattr(self.window(), "_scale", 1.0))
        self.set_data(self._data)

    def apply_scale(self, scale):
        self.setMaximumWidth(max(1, round(500 * scale)))

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(self.maximumWidth(), hint.height())

    def _key(self, data, index):
        field = self.schema.get("key")
        return data.get(field, index) if field else index

    def _value(self, data, field):
        if not field:
            return ""
        if isinstance(field, (list, tuple)):
            return " ".join(str(data.get(f, "") or "") for f in field if data.get(f))
        return str(data.get(field, "") or "")

    def eventFilter(self, watched, event):
        if watched is self._viewport:
            if event.type() == QEvent.Type.Resize:
                self._visible_rows_timer.start(0)
            return False
        if self._drag_active and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._clear_drag_state()
                return True
        if self._drag_active and event.type() == QEvent.Type.WindowDeactivate:
            self._clear_drag_state()

        if event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton and self.schema.get("draggable", True):
                index = self._row_index_for_widget(watched)
                if index is not None:
                    self._drag_source = index
                    self._drag_target = index
                    self._drag_start_position = event.globalPosition().toPoint()
                    self._drag_global_position = self._drag_start_position
                    self._drag_active = False
                    if event.source() != Qt.MouseEventSource.MouseEventNotSynthesized:
                        self._lock_touch_scrolling()
            return super().eventFilter(watched, event)

        if event.type() == QEvent.Type.MouseMove and self._drag_source is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self._drag_global_position = event.globalPosition().toPoint()
                if (
                    not self._drag_active
                    and self._drag_start_position is not None
                    and (
                        self._drag_global_position
                        - self._drag_start_position
                    ).manhattanLength() >= QApplication.startDragDistance()
                ):
                    self._drag_active = True
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                    self._start_drag_preview()
                    self._drag_scroll_timer.start()
                if self._drag_active:
                    self._update_drop_target(self._drag_global_position)
                    return True

        if event.type() == QEvent.Type.MouseButtonRelease:
            if (
                self._drag_source is not None
                and event.button() == Qt.MouseButton.LeftButton
            ):
                dragging = self._drag_active
                if dragging:
                    self._drag_global_position = event.globalPosition().toPoint()
                    self._update_drop_target(self._drag_global_position)
                source = self._drag_source
                target = self._drag_target
                self._clear_drag_state(keep_order=dragging and target is not None)
                if dragging and target is not None:
                    self._reorder_data(source, target)
                    return True
                return super().eventFilter(watched, event)
        return super().eventFilter(watched, event)

    def _row_index_for_widget(self, widget):
        while widget is not None and widget is not self:
            if isinstance(widget, DashboardListCard):
                index = widget.property("rowIndex")
                if self._row_widgets.get(index, (None,))[0] is widget:
                    return index
            widget = widget.parentWidget()
        return None

    def _find_scroll_area(self):
        widget = self.parentWidget()
        while widget is not None:
            if isinstance(widget, QScrollArea):
                return widget
            widget = widget.parentWidget()
        return None

    def _lock_touch_scrolling(self):
        """触屏按住卡片时暂停外层滚动区的手势，避免拖卡片同时滚动容器"""
        if self._touch_scroll_locked:
            return
        area = self._find_scroll_area()
        if area is None:
            return
        viewport = area.viewport()
        scroller = QScroller.scroller(viewport)
        if scroller is not None:
            scroller.stop()
        QScroller.ungrabGesture(viewport)
        self._touch_scroll_locked = True
        self._locked_scroll_viewport = viewport

    def _unlock_touch_scrolling(self):
        if not self._touch_scroll_locked:
            return
        self._touch_scroll_locked = False
        viewport = self._locked_scroll_viewport
        self._locked_scroll_viewport = None
        if viewport is not None and isValid(viewport):
            QScroller.grabGesture(
                viewport, QScroller.ScrollerGestureType.TouchGesture
            )

    def _update_drop_target(self, global_position):
        if not self._data:
            self._drag_target = None
            return
        position = self.mapFromGlobal(global_position)
        source = self._drag_source
        card = self._row_widgets[source][0]
        others = sorted(
            (info[0] for index, info in self._row_widgets.items() if index != source),
            key=lambda widget: widget.y(),
        )
        target = sum(position.y() >= other.y() + other.height() / 2 for other in others)
        # _reorder_data 接收移除源卡片之前的插入位置
        self._drag_target = target + (target > source)
        layout_index = target + (1 if self._add_widget is not None else 0)
        if self._layout.indexOf(card) != layout_index:
            self._layout.removeWidget(card)
            self._layout.insertWidget(layout_index, card)
            self._layout.activate()
        if self._drag_preview is not None:
            self._drag_preview.move(card.x(), position.y() - self._drag_offset.y())
            self._drag_preview.raise_()

    def _start_drag_preview(self):
        self._finish_rows()
        self._finish_drop_animation()
        card = self._row_widgets[self._drag_source][0]
        self._drag_offset = card.mapFromGlobal(self._drag_start_position)
        preview = QLabel(self)
        preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        preview.setPixmap(card.grab())
        preview.resize(card.size())
        preview.move(card.pos())
        preview.show()
        preview.raise_()
        self._drag_preview = preview
        self._drag_original_effect = card.graphicsEffect()
        # 不替换调用方可能设置的图形效果
        if self._drag_original_effect is None:
            effect = QGraphicsOpacityEffect(card)
            effect.setOpacity(0.3)
            card.setGraphicsEffect(effect)
        QApplication.instance().installEventFilter(self)

    def _auto_scroll_drag(self):
        if self._drag_global_position is None:
            return
        scale = getattr(self.window(), "_scale", 1.0)
        step = max(1, round(8 * scale))
        margin = max(18, round(24 * scale))
        area = self._find_scroll_area()
        if area is not None:
            viewport = area.viewport()
            y = viewport.mapFromGlobal(self._drag_global_position).y()
            bar = area.verticalScrollBar()
            if y < margin:
                bar.setValue(bar.value() - step)
            elif y > viewport.height() - margin:
                bar.setValue(bar.value() + step)
        self._update_drop_target(self._drag_global_position)

    def _clear_drag_state(self, keep_order=False):
        self._drag_scroll_timer.stop()
        self._unlock_touch_scrolling()
        if self._drag_active:
            QApplication.instance().removeEventFilter(self)
        if self._drag_source in self._row_widgets:
            card = self._row_widgets[self._drag_source][0]
            animate_drop = keep_order and self._drag_preview is not None
            if animate_drop:
                self._drop_card = card
                self._drop_preview = self._drag_preview
                self._drop_clear_effect = self._drag_original_effect is None
                animation = QPropertyAnimation(self._drop_preview, b"pos", self)
                animation.setDuration(120)
                animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                animation.setStartValue(self._drop_preview.pos())
                animation.setEndValue(card.pos())
                animation.finished.connect(self._finish_drop_animation)
                self._drop_animation = animation
                self._drag_preview = None
                animation.start()
            elif self._drag_original_effect is None and self._drag_preview is not None:
                card.setGraphicsEffect(None)
            if not keep_order:
                original_index = self._drag_source + (1 if self._add_widget is not None else 0)
                self._layout.removeWidget(card)
                self._layout.insertWidget(original_index, card)
                self._layout.activate()
        if self._drag_preview is not None:
            self._drag_preview.hide()
            self._drag_preview.deleteLater()
        self._drag_preview = None
        self._drag_offset = None
        self._drag_original_effect = None
        self.unsetCursor()
        self._drag_source = None
        self._drag_target = None
        self._drag_start_position = None
        self._drag_global_position = None
        self._drag_active = False

    def _finish_drop_animation(self):
        animation = self._drop_animation
        self._drop_animation = None
        if animation is not None:
            animation.stop()
            animation.deleteLater()
        card, preview = self._drop_card, self._drop_preview
        if card is not None and isValid(card) and self._drop_clear_effect:
            card.setGraphicsEffect(None)
        if preview is not None and isValid(preview):
            preview.hide()
            preview.deleteLater()
        self._drop_card = None
        self._drop_preview = None
        self._drop_clear_effect = False

    def _reorder_data(self, source, target):
        count = len(self._data)
        if not (0 <= source < count):
            return
        order = list(range(count))
        moved_index = order.pop(source)
        if target > source:
            target -= 1
        target = max(0, min(target, len(order)))
        order.insert(target, moved_index)
        if order == list(range(count)):
            return

        old_data = list(self._data)
        expanded_index = self._expanded_index
        self._expanded_index = (
            order.index(expanded_index)
            if expanded_index is not None and expanded_index in order
            else None
        )
        self._expansion_starts = {
            order.index(index): height
            for index, height in self._expansion_starts.items()
            if index in order
        }
        reordered = [old_data[index] for index in order]
        self._data = reordered
        self._row_widgets = {
            new_index: self._row_widgets[old_index]
            for new_index, old_index in enumerate(order)
        }
        if self._virtual:
            self._live_indices = {i for i, old in enumerate(order) if old in self._live_indices}
        for index, (card, _action_host) in self._row_widgets.items():
            card.setProperty("rowIndex", index)
        if self._selected_index is not None:
            self._selected_index = order.index(self._selected_index)
            self._selected_key = self._key(self._data[self._selected_index], self._selected_index)

        callback = self.schema.get("reorder_callback")
        if callable(callback):
            callback(reordered, order)

    def _make_menu_action(self, menu, action, record, index, scale):
        label = action.get("label", "操作")
        if callable(label):
            label = label(record)
        menu_action = menu.addAction(str(label))
        icon = action.get("icon")
        if icon:
            menu_action.setIcon(
                make_icon(icon, "#25252a", max(15, round(16 * scale)))
            )
        callback = action.get("callback")
        enabled = action.get("enabled")
        if callable(enabled):
            enabled = enabled(record)
        if enabled is not None:
            menu_action.setEnabled(bool(enabled))
        tool_tip = action.get("tool_tip", "")
        if callable(tool_tip):
            tool_tip = tool_tip(record)
        if tool_tip:
            menu_action.setToolTip(inline_tooltip(str(tool_tip)))
        menu_action.triggered.connect(
            lambda _checked=False, cb=callback, rec=record, idx=index:
            cb(rec, idx) if callable(cb) else None
        )
        return menu_action

    def _show_options(self, index, global_position):
        if not (0 <= index < len(self._data)):
            return
        expandable = self.schema.get("expandable") or {}
        actions = expandable.get("actions", [])
        if callable(actions):
            actions = actions(self._data[index])
        if not actions:
            return
        record = self._data[index]
        # 与首页“退出”选单共用同一形式的菜单
        dashboard = self.window()
        build_menu = getattr(dashboard, "_new_action_menu", None)
        menu = build_menu() if callable(build_menu) else MarkdownMenu(self)
        scale = getattr(dashboard, "_scale", 1.0)
        previous = getattr(self, "_options_menu", None)
        if previous is not None:
            previous.close()
        self._options_menu = menu
        menu.aboutToHide.connect(
            lambda current=menu:
            setattr(self, "_options_menu", None)
            if getattr(self, "_options_menu", None) is current else None
        )
        for action in actions:
            visible = action.get("visible")
            if callable(visible):
                visible = visible(record)
            if visible is not None and not visible:
                continue
            choices = action.get("menu")
            if callable(choices):
                choices = choices(record)
            if choices is None:
                self._make_menu_action(menu, action, record, index, scale)
                continue
            if not isinstance(choices, (list, tuple)) or not choices:
                continue
            label = action.get("label", "操作")
            if callable(label):
                label = label(record)
            # 子菜单沿用父菜单的样式与弹出动画，父项显示右箭头
            builder = getattr(type(menu), "for_dashboard", None)
            submenu = (builder(menu, scale) if callable(builder)
                       else MarkdownMenu(str(label), menu))
            submenu.setTitle(str(label))
            parent_action = menu.addMenu(submenu)
            icon = action.get("icon")
            if icon:
                parent_action.setIcon(
                    make_icon(icon, "#25252a", max(15, round(16 * scale)))
                )
            enabled = action.get("enabled")
            if callable(enabled):
                enabled = enabled(record)
            if enabled is not None:
                parent_action.setEnabled(bool(enabled))
            for choice in choices:
                self._make_menu_action(submenu, choice, record, index, scale)
        menu.popup(global_position)

    def _title_clicked(self, index):
        self.select(index)
        self.toggle_expanded(index)

    def selected_data(self):
        index = self._selected_index
        return self._data[index] if index is not None and 0 <= index < len(self._data) else None

    def selected_index(self):
        return self._selected_index if self._selected_index is not None else -1

    def view_state(self):
        return self._selected_index, self._expanded_index

    def restore_view_state(self, state):
        selected, expanded = state
        if selected is not None:
            self.select(selected)
        if expanded is not None and 0 <= expanded < len(self._data):
            card = self._materialize(expanded)
            self._expanded_index = expanded
            self._row_widgets[expanded] = (card, self._make_actions(card, expanded))

    def select(self, index):
        if not (0 <= index < len(self._data)):
            self.clear_selection()
            return
        changed = index != self._selected_index
        self._selected_index = index
        self._selected_key = self._key(self._data[index], index)
        self._refresh_selection_styles()
        if changed:
            self.selectionChanged.emit(self.selected_data())

    def clear_selection(self):
        if self._selected_index is None and self._selected_key is None:
            return
        self._selected_index = None
        self._selected_key = None
        self._refresh_selection_styles()
        self.selectionChanged.emit(None)

    def _refresh_selection_styles(self):
        for index in self._live_indices if self._virtual else self._row_widgets:
            card = self._row_widgets[index][0]
            selected = index == self._selected_index
            if card.property("selected") == selected:
                continue
            card.set_selected(selected)
            style = card.style()
            style.unpolish(card)
            style.polish(card)
            card.update()

    def _make_icon(self, icon_spec, record, size):
        if callable(icon_spec):
            icon_spec = icon_spec(record)
        if isinstance(icon_spec, dict) and not any(key in icon_spec for key in ("svg", "ico", "glyph")):
            field = icon_spec.get("field", "enabled")
            icon_spec = icon_spec.get("enabled" if (record or {}).get(field, True) is not False else "disabled", "")
        if not icon_spec:
            return None
        overlay = None
        if isinstance(icon_spec, dict):
            overlay = icon_spec.get("overlay")
            base_spec = icon_spec.get("glyph") or icon_spec
        else:
            base_spec = icon_spec
        if _icon_source(base_spec) is None:
            return None
        size = max(1, round(size))
        icon_host = QWidget()
        icon_host.setObjectName("dashboardSchemaListIconHost")
        icon_host.setFixedSize(size, size)
        if overlay:
            base = IconLabel(base_spec, icon_host)
            base.setObjectName("dashboardSchemaListIcon")
            base.icon_pixels = size * 0.55
            base.setGeometry(0, 0, size, size)
            overlay_label = IconLabel(overlay, icon_host)
            overlay_label.setObjectName("dashboardSchemaListIconOverlay")
            overlay_label.icon_pixels = size * 0.32
            overlay_offset = size // 2
            overlay_size = size - overlay_offset
            overlay_label.setGeometry(overlay_offset, overlay_offset, overlay_size, overlay_size)
        else:
            label = IconLabel(base_spec, icon_host)
            label.setObjectName("dashboardSchemaListIcon")
            label.icon_pixels = size * 0.55
            label.setGeometry(0, 0, size, size)
        return icon_host

    def _make_actions(self, host, index):
        record = host._record
        expandable = self.schema.get("expandable") or {}
        actions = expandable.get("actions", [])
        if callable(actions):
            actions = actions(record)
        if not actions:
            return None
        action_host = _ActionFlowHost(host, host._action_spacing)
        action_layout = action_host.flow
        action_layout.setContentsMargins(0, host._action_margin, 0, 0)
        action_layout.setSpacing(host._action_spacing)
        for action in actions:
            if action.get("menu_only"):
                continue
            visible = action.get("visible")
            if callable(visible):
                visible = visible(record)
            if visible is not None and not visible:
                continue
            action_label = action.get("label", "操作")
            if callable(action_label):
                action_label = action_label(record)
            btn = DashboardColorButton(str(action_label), parent=action_host)
            if action.get("color"):
                btn.setColor(action["color"])
            btn.setObjectName("dashboardActionButton")
            btn.apply_scale(getattr(self.window(), "_scale", 1.0))
            callback = action.get("callback")
            enabled = action.get("enabled")
            if callable(enabled):
                enabled = enabled(record)
            if enabled is not None:
                btn.setEnabled(bool(enabled))
            tool_tip = action.get("tool_tip", "")
            if callable(tool_tip):
                tool_tip = tool_tip(record)
            if tool_tip:
                btn.setToolTip(inline_tooltip(str(tool_tip)))
            if action.get("pass_button"):
                btn.clicked.connect(
                    lambda checked=False, cb=callback,
                    card=host, button=btn:
                    cb(card._record, card.property("rowIndex"), button) if callable(cb) else None
                )
            else:
                btn.clicked.connect(
                    lambda checked=False, cb=callback, card=host:
                    cb(card._record, card.property("rowIndex")) if callable(cb) else None
                )
            action_layout.addWidget(btn)
        host.layout().addWidget(action_host)
        # 展开/收起动画：动作区高度在 0（收起）与自然高度（展开）之间过渡
        action_host.setMinimumHeight(0)
        # 必须按列表当前可用宽度测量换行后的真实高度；宽度未知时
        # 先按自然 sizeHint 记录，随后由尺寸变化重新测量
        action_host._expanded_height = self._measure_action_height(
            host, action_host
        )
        action_host.setFixedHeight(
            action_host._expanded_height if self._expanded_index == index else 0
        )
        action_host.setVisible(self._expanded_index == index)
        action_host.setHeightRefreshCallback(
            lambda card=host: self._refresh_card_action_height(card)
        )
        action_host.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        action_host.customContextMenuRequested.connect(
            lambda position: self._show_options(host.property("rowIndex"), action_host.mapToGlobal(position))
        )
        return action_host

    def _make_row(self, record, index, add_entry=False):
        spec = self.schema
        item_spec = spec.get("item", {})
        host = DashboardListCard(tap_only=add_entry)
        host.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        host.setProperty("rowIndex", index)
        host.setObjectName("dashboardSchemaListCard")
        host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        host.setProperty("selected", False)
        host_layout = _CardLayout(host)
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        icon_spec = spec.get("add_icon") if add_entry else spec.get("icon")
        text_host = QWidget()
        text_layout = QVBoxLayout(text_host)
        text_layout.setContentsMargins(0, 0, 0, 0)
        title = DashboardListTitle(
            str(spec.get("add_title", "添加账户") if add_entry else self._value(record, item_spec.get("title"))),
            tap_only=add_entry,
        )
        title.setObjectName("settingsRowLabel")
        title.clicked.connect(host.show_tap_feedback)
        if add_entry:
            text_layout.addStretch(1)
        text_layout.addWidget(title)
        if add_entry:
            text_layout.addStretch(1)
        if not add_entry:
            # The standardized list permits exactly one subtitle line; cards
            # without a subtitle keep an empty line so all cards share a height.
            val = self._value(record, item_spec.get("subtitle"))
            lbl = MarkdownLabel(val or " ")
            lbl.setObjectName("settingsRowDescription")
            text_layout.addWidget(lbl)

        # 所有名片内部尺寸均由最终字体的行高推导，不用固定像素限制文字
        line_height = title.fontMetrics().height()
        text_gap = max(1, round(line_height * 0.2))
        card_margin = max(1, round(line_height * 0.5))
        text_layout.setSpacing(text_gap)
        host_layout.setContentsMargins(card_margin, card_margin, card_margin, card_margin)
        # 头部与动作区之间不留布局间距，间隔完全由动作区的上边距承担，这样
        # 动作区显隐时整张名片的高度只由可动画的 maximumHeight 决定，不会瞬跳
        host_layout.setSpacing(0)
        header_layout.setSpacing(max(1, round(line_height * 0.6)))
        if add_entry:
            text_host.setMinimumHeight(line_height * 2 + text_gap)

        # 右侧文字区域的总高度同时决定正方形图标区域和名片的自然高度
        text_height = text_host.sizeHint().height()
        icon = self._make_icon(icon_spec, record, text_height)
        if icon:
            header_layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        header_layout.addWidget(text_host, 1, Qt.AlignmentFlag.AlignVCenter)
        host_layout.addLayout(header_layout)

        host._record = record
        host._snapshot = dict(record)
        host._action_spacing = header_layout.spacing()
        host._action_margin = text_gap * 3
        if add_entry:
            callback = self.schema.get("add_callback")
            if callable(callback):
                title.clicked.connect(callback)
                host.clicked.connect(callback)
        else:
            title.clicked.connect(lambda card=host: self._title_clicked(card.property("rowIndex")))
            host.clicked.connect(lambda card=host: self._title_clicked(card.property("rowIndex")))
            for watched in (host, *host.findChildren(QWidget)):
                if isinstance(watched, DashboardColorButton):
                    continue
                watched.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                watched.customContextMenuRequested.connect(
                    lambda position, widget=watched, card=host:
                    self._show_options(card.property("rowIndex"), widget.mapToGlobal(position))
                )
                watched.installEventFilter(self)

        self._layout.addWidget(host)
        if self.isVisible():
            host.show()
        if add_entry:
            self._add_widget = host
        else:
            actions = self._make_actions(host, index) if self._expanded_index == index else None
            self._row_widgets[index] = (host, actions)
        return host

    def _refresh_card_action_height(self, card):
        if not isValid(self) or not isValid(card):
            return
        index = card.property("rowIndex")
        if self._row_widgets.get(index, (None,))[0] is card:
            self._refresh_action_height(index)

    def _can_defer(self, record):
        # Multi-line and formatted labels can have different natural heights.
        item = self.schema.get("item", {})
        for field in ("title", "subtitle"):
            text = self._value(record, item.get(field))
            if "\n" in text or "\r" in text or inline_html(text) is not None:
                return False
        return True

    def _make_spacer(self, record, index, height):
        spacer = QWidget()
        spacer.setFixedHeight(height)
        spacer.setProperty("rowIndex", index)
        spacer._snapshot = dict(record)
        self._layout.addWidget(spacer)
        if self.isVisible():
            spacer.show()
        self._row_widgets[index] = (spacer, None)
        return spacer

    def _replace_card(self, old, new):
        position = self._layout.indexOf(old)
        self._layout.removeWidget(old)
        old.hide()
        old.deleteLater()
        self._layout.insertWidget(position, new)
        new.show()

    def _materialize(self, index):
        card, _ = self._row_widgets[index]
        if isinstance(card, DashboardListCard):
            return card
        new = self._make_row(self._data[index], index)
        self._live_indices.add(index)
        self._replace_card(card, new)
        return new

    def _sync_visible_rows(self):
        self._visible_rows_timer.stop()
        if not self._virtual or self._syncing_rows or not self.isVisible() or not self._row_widgets:
            return
        if self._viewport is None:
            area = self._find_scroll_area()
            if area is None:
                for index in self._row_widgets:
                    self._materialize(index)
                self._virtual = False
                return
            self._viewport = area.viewport()
            self._viewport.installEventFilter(self)
            area.verticalScrollBar().valueChanged.connect(self._sync_visible_rows)
        self._syncing_rows = True
        try:
            # Styles can change the header font when the list is first shown.
            sample = self._materialize(0)
            header = sample.layout()
            margins = header.contentsMargins()
            row_height = header._row_heights()[0] + margins.top() + margins.bottom()
            if row_height != self._spacer_height:
                self._spacer_height = row_height
                for card, _ in self._row_widgets.values():
                    if not isinstance(card, DashboardListCard):
                        card.setFixedHeight(row_height)
            self._layout.activate()
            top = self.mapFrom(self._viewport, self._viewport.rect().topLeft()).y()
            height = self._viewport.height()
            changed = False
            # During drag the layout order temporarily differs from record order.
            indices = range(len(self._row_widgets))
            if not self._drag_active:
                def row_y(index):
                    return self._row_widgets[index][0].y()

                first = bisect_left(indices, top - height, key=row_y)
                last = bisect_right(indices, top + 2 * height, key=row_y)
                indices = self._live_indices.union(range(first, last))
            transitioning = {new for _, new, _ in self._transitions}
            for index in indices:
                card, actions = self._row_widgets[index]
                if top - height <= card.y() <= top + 2 * height:
                    if not isinstance(card, DashboardListCard):
                        self._materialize(index)
                        changed = True
                elif (isinstance(card, DashboardListCard) and index != 0
                      and index not in self._expansion_starts
                      and index not in (self._expanded_index, self._drag_source)
                      and card not in transitioning
                      and card is not self._drop_card):
                    if actions is not None:
                        actions.setHeightRefreshCallback(None)
                    spacer = self._make_spacer(self._data[index], index, row_height)
                    self._live_indices.discard(index)
                    self._replace_card(card, spacer)
                    changed = True
            if changed:
                self._refresh_selection_styles()
                self._layout.activate()
        finally:
            self._syncing_rows = False

    def showEvent(self, event):
        super().showEvent(event)
        scroll = self._find_scroll_area()
        if scroll is not None:
            anchor_dynamic_content(self, scroll.widget())
            bars = getattr(scroll, "_auto_hide_scrollbars", None)
            if bars is not None:
                bars.reserve_vertical_space()
        self._sync_visible_rows()

    def moveEvent(self, event):
        super().moveEvent(event)
        if self._virtual:
            self._visible_rows_timer.start(0)

    def _update_rows(self):
        # Keep unchanged cards, including their current focus and signal bindings.
        # Compare snapshots because subscriber records can be edited in place.
        previous = self._row_widgets
        by_key = {}
        for old_index, (card, actions) in previous.items():
            key = self._key(card._snapshot, old_index)
            if isinstance(key, (str, int)):
                by_key[key] = old_index
        self._row_widgets = {}
        offset = int(self._add_widget is not None)
        for index, record in enumerate(self._data):
            key = self._key(record, index)
            old_index = by_key.get(key) if isinstance(key, (str, int)) else index
            card, actions = previous.get(old_index, (None, None))
            if (card is not None and (index != 0 or isinstance(card, DashboardListCard))
                    and card._snapshot == record
                    and (actions is not None and not actions.isHidden()) == (index == self._expanded_index)):
                self._row_widgets[index] = previous.pop(old_index)
                if isinstance(card, DashboardListCard):
                    card._record = record
                if old_index != index:
                    card.setProperty("rowIndex", index)
            elif self._virtual and index >= self.INITIAL_ROWS and index != self._expanded_index:
                height = self._spacer_height or self._row_widgets[0][0].sizeHint().height()
                card = self._make_spacer(record, index, height)
            else:
                card = self._make_row(record, index)
        for card, actions in previous.values():
            if actions is not None:
                actions.setHeightRefreshCallback(None)
            self._layout.removeWidget(card)
            card.hide()
            card.deleteLater()
        # 先移除失效行，避免删除一项时逐个重新插入后面的所有控件
        for index, (card, _) in self._row_widgets.items():
            if self._layout.itemAt(index + offset).widget() is not card:
                self._layout.insertWidget(index + offset, card)

    def _update_in_place(self):
        """同一批记录局部编辑时复用布局，屏外占位行只更新快照"""
        changed = []
        for index, record in enumerate(self._data):
            card, actions = self._row_widgets[index]
            if card._snapshot == record:
                continue
            if (not self._virtual or self._expansion_starts
                    or actions is not None or index == self._expanded_index
                    or self._key(card._snapshot, index) != self._key(record, index)
                    or not self._can_defer(record)):
                return False
            changed.append(index)
        for index in self._live_indices if self._virtual else self._row_widgets:
            self._row_widgets[index][0]._record = self._data[index]
        replaced = False
        for index in changed:
            old = self._row_widgets[index][0]
            record = self._data[index]
            if index not in self._live_indices:
                old._snapshot = dict(record)
                continue
            self._replace_card(old, self._make_row(record, index))
            replaced = True
        if replaced:
            self._refresh_selection_styles()
            self._layout.activate()
            self._sync_visible_rows()
            self._notify_height_changed()
        return True

    def _display_rows(self):
        if self._placeholder is not None:
            return {0: self._placeholder}
        indices = self._live_indices if self._virtual else self._row_widgets
        return {i: self._row_widgets[i][0] for i in indices}

    def _previous_rows(self):
        previous = self._display_rows()
        if not self._transitions:
            return previous, {}

        # 连续增删时从当前画面接续，保留正在收起的行和已展开的部分高度
        frames = {}
        offset = int(self._add_widget is not None)
        previous = {self._layout.indexOf(row) - offset: row for row in previous.values()}
        for snapshot, new, _ in self._transitions:
            row = new if new is not None else snapshot
            index = self._layout.indexOf(row) - offset
            previous[index] = row
            bounds = row.geometry()
            frames[row] = (bounds, self.grab(bounds) if not bounds.isEmpty() else None)
        self._finish_rows()
        return previous, frames

    def _animate_rows(self, previous, frames, visible):
        current = self._display_rows()
        retained = (set(previous.values()) & set(current.values())) - frames.keys()
        # 旧控件已退出布局，但 deleteLater 尚未执行，只为可见的旧行生成快照
        removed = {i: row for i, row in previous.items()
                   if row not in retained and (row in frames or visible.intersects(row.geometry()))}
        added = {i: row for i, row in current.items()
                 if row not in retained and (i in removed or visible.intersects(row.geometry()))}
        for index in sorted(removed.keys() | added.keys()):
            old, new = removed.get(index), added.get(index)
            if (old not in frames and isinstance(old, DashboardListCard) and isinstance(new, DashboardListCard)
                    and old._snapshot == new._snapshot and old.height() == new.sizeHint().height()):
                # 强制刷新会重建整张列表，避免未改动的行跟着闪动
                continue
            snapshot = None
            start = 0
            if old is not None:
                bounds, pixmap = frames[old] if old in frames else (old.geometry(), old.grab())
                start = bounds.height()
                if pixmap is None and new is None:
                    continue
                if pixmap is not None:
                    snapshot = self._row_snapshot(pixmap, index if new is None else None)
            if new is not None:
                new.setGraphicsEffect(QGraphicsOpacityEffect(new))
            self._transitions.append((snapshot, new, start))
        if self._transitions:
            self._advance_rows(0.0)
            self._row_animation.start()

    def _row_snapshot(self, pixmap, index):
        snapshot = QLabel(self)
        snapshot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        snapshot.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        snapshot.setPixmap(pixmap)
        snapshot.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        # 删除时占据原行，替换时覆盖在新行上，不额外占用布局高度
        if index is not None:
            self._layout.insertWidget(index + int(self._add_widget is not None), snapshot)
        snapshot.setGraphicsEffect(QGraphicsOpacityEffect(snapshot))
        snapshot.show()
        return snapshot

    def _advance_rows(self, progress):
        resized = False
        for snapshot, new, start in self._transitions:
            if snapshot is not None:
                snapshot.graphicsEffect().setOpacity(1 - progress)
            if new is not None:
                new.graphicsEffect().setOpacity(progress)
            row = new if new is not None else snapshot
            target = new.sizeHint().height() if new is not None else 0
            height = round(start + (target - start) * progress)
            if height != row.height() or (new is None and row.maximumHeight() != height):
                row.setFixedHeight(height)
                resized = True
        if resized:
            self._layout.activate()
            self._notify_height_changed()
        self._position_snapshots()

    def _position_snapshots(self):
        for snapshot, new, _ in self._transitions:
            if snapshot is not None and new is not None:
                snapshot.setGeometry(new.geometry())

    def _finish_rows(self):
        if not self._transitions:
            return
        self._row_animation.stop()
        for snapshot, new, _ in self._transitions:
            if snapshot is not None:
                self._layout.removeWidget(snapshot)
                snapshot.hide()
                snapshot.deleteLater()
            if new is not None:
                new.setGraphicsEffect(None)
                if new.minimumHeight() == new.maximumHeight():
                    new.setMinimumHeight(0)
                    new.setMaximumHeight(16777215)
        self._transitions.clear()
        self._layout.activate()
        self._notify_height_changed()
        if self._virtual:
            self._visible_rows_timer.start(0)

    def set_data(self, data, *, force=False):
        self._finish_drop_animation()
        if self._drag_source is not None:
            self._clear_drag_state()
        data = list(data or [])
        if not self.isVisible():
            self._finish_rows()
            self._set_data(data, force)
            return
        if (self._transitions and not force and len(data) == len(self._row_widgets)
                and all(self._row_widgets[i][0]._snapshot == row for i, row in enumerate(data))):
            self._set_data(data, force)
            return
        area = self._find_scroll_area()
        viewport = area.viewport() if area is not None else self.window()
        visible = QRect(self.mapFrom(viewport, viewport.rect().topLeft()), viewport.size())
        previous, frames = self._previous_rows()
        self._set_data(data, force)
        self._animate_rows(previous, frames, visible)

    def _set_data(self, data, force):
        previous_key = self._selected_key
        previous_expanded = self._expanded_index
        expanded_key = (
            self._key(self._data[previous_expanded], previous_expanded)
            if previous_expanded is not None and previous_expanded < len(self._data)
            else None
        )
        self._data = data
        self._expanded_index = None if expanded_key is None else next(
            (index for index, record in enumerate(self._data)
             if self._key(record, index) == expanded_key),
            None,
        )
        if not force and len(self._data) == len(self._row_widgets) and (
            self._placeholder is not None or self._data
        ) and self._update_in_place():
            return
        # 隐藏持有焦点的按钮会触发 Qt 的 Tab 导航，滚动区随即定位到
        # 尚未完成布局的下一控件，重建期间由列表临时持有焦点
        focused_action = None
        focus = QApplication.focusWidget()
        if previous_expanded is not None and isinstance(focus, DashboardColorButton):
            _, actions = self._row_widgets[previous_expanded]
            if actions is not None and actions.isAncestorOf(focus):
                focused_action = actions.findChildren(DashboardColorButton).index(focus)
                self.setFocus(Qt.FocusReason.OtherFocusReason)
        virtual = len(self._data) >= self.VIRTUAL_THRESHOLD and all(map(self._can_defer, self._data))
        if force or virtual != self._virtual or not self._data or self._placeholder is not None or self._expansion_starts:
            self._clear_rows()
        self._virtual = virtual
        if self.schema.get("add_entry") and self._add_widget is None:
            self._make_row({}, -1, add_entry=True)
        self._selected_index = None
        if not self._data:
            self._make_placeholder()
            self._selected_key = None
        else:
            self._update_rows()
            if self._virtual:
                self._live_indices = {
                    i for i, (card, _) in self._row_widgets.items()
                    if isinstance(card, DashboardListCard)
                }
            if previous_key is not None:
                for index, record in enumerate(self._data):
                    if self._key(record, index) == previous_key:
                        self._selected_index = index
                        break
            if self._selected_index is None and self.schema.get("selection") == "first":
                self._selected_index = 0
            if self._selected_index is not None:
                self._selected_key = self._key(
                    self._data[self._selected_index], self._selected_index
                )
            else:
                self._selected_key = None
            self._refresh_selection_styles()
            self._sync_visible_rows()
        self._layout.activate()
        if focused_action is not None and self.hasFocus() and self._expanded_index is not None:
            _, actions = self._row_widgets[self._expanded_index]
            buttons = actions.findChildren(DashboardColorButton) if actions is not None else []
            if focused_action < len(buttons) and buttons[focused_action].isEnabled():
                buttons[focused_action].setFocus(Qt.FocusReason.OtherFocusReason)
        self._notify_height_changed()
        # 列表构建时宽度可能还未知，等布局落定后再按真实宽度校正一次
        self._action_refresh_timer.start()

    def _clear_rows(self):
        self._live_indices.clear()
        self._spacer_height = None
        self._expand_animation.stop()
        self._expansion_starts.clear()
        for _card, action_host in self._row_widgets.values():
            if action_host is not None and isValid(action_host):
                action_host.setHeightRefreshCallback(None)
        self._row_widgets = {}
        self._add_widget = None
        self._placeholder = None
        while self._layout.count():
            entry = self._layout.takeAt(0)
            widget = entry.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _make_placeholder(self):
        placeholder = MarkdownLabel(str(self.schema.get("empty_text", "暂无项目")))
        placeholder.setObjectName("dashboardSchemaListEmpty")
        placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(placeholder)
        if self.isVisible():
            placeholder.show()
        self._placeholder = placeholder

    def refresh(self):
        self.set_data(self._data, force=True)

    def toggle_expanded(self, index):
        if not (0 <= index < len(self._data)):
            return
        card = self._materialize(index)
        _, actions = self._row_widgets[index]
        if actions is None:
            actions = self._make_actions(card, index)
            if actions is None:
                return
            self._row_widgets[index] = (card, actions)
        self._expand_animation.stop()
        self._expanded_index = None if self._expanded_index == index else index
        self._expansion_starts = {}
        for row, (card, action_host) in self._row_widgets.items():
            if action_host is None:
                continue
            action_host._expanded_height = self._measure_action_height(card, action_host)
            target = action_host._expanded_height if row == self._expanded_index else 0
            current = action_host.maximumHeight() if not action_host.isHidden() else 0
            if current != target:
                self._expansion_starts[row] = current
                action_host.show()
        if not self._expansion_starts:
            return
        self._expand_animation.setStartValue(0.0)
        self._expand_animation.setEndValue(1.0)
        self._expand_animation.start()

    def _advance_expansion(self, value):
        for row, start in self._expansion_starts.items():
            info = self._row_widgets.get(row)
            if info is None:
                continue
            action_host = info[1]
            target = action_host._expanded_height if row == self._expanded_index else 0
            action_host.setFixedHeight(max(0, round(start + (target - start) * value)))
        self._layout.invalidate()
        self._notify_height_changed()

    def _finish_expansion(self):
        for row in self._expansion_starts:
            info = self._row_widgets.get(row)
            if info is None:
                continue
            action_host = info[1]
            target = action_host._expanded_height if row == self._expanded_index else 0
            action_host.setFixedHeight(target)
            action_host.setVisible(target > 0)
        self._expansion_starts.clear()
        self._layout.invalidate()
        self._notify_height_changed()

    def _action_layout_width(self, card):
        """名片内动作区可用的宽度"""
        width = self.width()
        layout = card.layout() if card is not None else None
        if layout is not None:
            margins = layout.contentsMargins()
            width -= margins.left() + margins.right()
        return width

    def _measure_action_height(self, card, action_host):
        """按当前可用宽度测量动作区换行后的高度；宽度未知时退回自然高度"""
        width = self._action_layout_width(card)
        if width <= 0:
            return action_host.sizeHint().height()
        return action_host.flow.heightForWidth(width)

    def _refresh_action_height(self, index, activate=True):
        """按列表可视宽度重算换行后的展开高度与卡片高度"""
        if self._refreshing_height:
            return
        row_info = self._row_widgets.get(index)
        if row_info is None:
            return
        card, action_host = row_info
        if action_host is None:
            return
        width = self._action_layout_width(card)
        if width <= 0:
            return
        self._refreshing_height = True
        try:
            action_host._expanded_height = action_host.flow.heightForWidth(width)
            if self._expanded_index == index and index not in self._expansion_starts:
                action_host.setFixedHeight(action_host._expanded_height)
        finally:
            self._refreshing_height = False
        if activate:
            layout = card.layout()
            if layout is not None:
                layout.activate()
            card.updateGeometry()
            self._layout.activate()
            self.updateGeometry()

    def _refresh_action_heights(self):
        """统一重算全部行的高度，最后只做一次布局激活"""
        for index in list(self._row_widgets):
            self._refresh_action_height(index, activate=False)
        self._layout.activate()
        self._notify_height_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_snapshots()
        if self._virtual and not self._syncing_rows:
            self._visible_rows_timer.start(0)
        width = event.size().width()
        if width == self._last_flow_width:
            return
        self._last_flow_width = width
        self._refresh_action_heights()

    def _height_host(self):
        """向上查找持有 category_stack 的分类页面"""
        widget = self.parentWidget()
        while widget is not None:
            if callable(getattr(widget, "_queue_category_height_refresh", None)):
                return widget
            widget = widget.parentWidget()
        return None

    def _notify_height_changed(self):
        """立即更新列表尺寸，合并同一轮事件中的分类容器高度刷新"""
        self.updateGeometry()
        if self._height_notify_pending:
            return
        self._height_notify_pending = True
        QTimer.singleShot(0, self, self._apply_height_notify)

    def _apply_height_notify(self):
        self._height_notify_pending = False
        host = self._height_host()
        if host is not None:
            host._queue_category_height_refresh()

