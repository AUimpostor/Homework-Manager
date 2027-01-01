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
    QRectF,
    QSize,
    QTimer,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QSizePolicy,
    QSpacerItem,
    QStackedWidget,
    QStyle,
    QStyleOptionToolButton,
    QStylePainter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from dashboard.widgets.text import MarkdownLabel
from dashboard.search import SearchLineEdit
from dashboard.theme import ACCENT, DARK_MODE
from dashboard.widgets.scrolling import parent_scroll_area
from dashboard.widgets.painting import make_icon
from dashboard.window_effects import restart_animation
from dashboard.window_effects import PressScaleController
from inline_markdown import draw_inline_text, inline_html


SIDEBAR_MIN_WIDTH = 210
SIDEBAR_MAX_WIDTH = 330
SIDEBAR_WIDTH_RATIO = 0.36
SIDEBAR_NARROW_MIN_WIDTH = 150


def expanded_sidebar_width(available, scale, reserved_width=0):
    """按可用宽度计算展开时的侧边栏宽度

    窗口过窄时优先给内容区留出最小宽度，避免布局挤不下后内容压到侧边栏上
    """
    available = max(1, int(available))
    width = max(
        SIDEBAR_MIN_WIDTH,
        min(
            round(SIDEBAR_MAX_WIDTH * scale),
            round(available * SIDEBAR_WIDTH_RATIO),
        ),
    )
    room = available - max(0, int(reserved_width))
    if room < width:
        width = max(round(SIDEBAR_NARROW_MIN_WIDTH * scale), room)
    return max(1, min(width, available))


class SidebarButton(QToolButton):
    SELECTION_FADE_MS = 160

    def __init__(self, parent=None, mouse_navigation_only=False):
        super().__init__(parent)
        self._mouse_navigation_only = mouse_navigation_only
        self._navigation_press_position = None
        self._navigation_scroll_value = None
        self._navigation_dragged = False
        self._press_scale = PressScaleController(self)
        self._selection_progress = 0.0
        self._selection_animation = QVariantAnimation(self)
        self._selection_animation.setDuration(self.SELECTION_FADE_MS)
        self._selection_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._selection_animation.valueChanged.connect(
            self._apply_selection_progress
        )
        self.toggled.connect(self._animate_selection)

    def mousePressEvent(self, event):
        if self._mouse_navigation_only:
            if event.button() != Qt.MouseButton.LeftButton:
                event.ignore()
                return
            self._navigation_press_position = event.globalPosition().toPoint()
            self._navigation_dragged = False
            scroll = parent_scroll_area(self)
            self._navigation_scroll_value = (
                scroll.verticalScrollBar().value() if scroll else None
            )
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._mouse_navigation_only and self._navigation_press_position is not None:
            if (event.globalPosition().toPoint() - self._navigation_press_position).manhattanLength() >= QApplication.startDragDistance():
                self._navigation_dragged = True
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._mouse_navigation_only:
            scroll = parent_scroll_area(self)
            moved = (
                self._navigation_press_position is not None
                and (event.globalPosition().toPoint() - self._navigation_press_position).manhattanLength() >= QApplication.startDragDistance()
            )
            scrolled = (
                scroll is not None
                and self._navigation_scroll_value is not None
                and scroll.verticalScrollBar().value() != self._navigation_scroll_value
            )
            self._navigation_press_position = None
            if event.button() != Qt.MouseButton.LeftButton or self._navigation_dragged or moved or scrolled:
                self.setDown(False)
                event.ignore()
                return
        super().mouseReleaseEvent(event)

    def _animate_selection(self, checked):
        target = 1.0 if checked else 0.0
        # 页面首次搭建时按钮还不可见，直接落到终态，避免转场时闪一下
        if not self.isVisible():
            self._selection_animation.stop()
            self._apply_selection_progress(target)
            return
        restart_animation(self._selection_animation, self._selection_progress, target)

    def _apply_selection_progress(self, value):
        self._selection_progress = float(value)
        self.update()

    def _paint_selection_background(self):
        if self._selection_progress <= 0.001:
            return
        painter = QPainter(self)
        painter.fillRect(
            self.rect(),
            QColor(255, 255, 255, round(64 * self._selection_progress)),
        )
        painter.end()

    def paintEvent(self, event):
        self._paint_selection_background()
        text = self.text()
        if self.toolButtonStyle() != Qt.ToolButtonStyle.ToolButtonTextBesideIcon or inline_html(text) is None:
            super().paintEvent(event)
            return

        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = " "
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)
        padding = round(self.height() * 18 / 48)
        icon_width = 0 if option.icon.isNull() else option.iconSize.width() + 4
        rect = self.rect().adjusted(padding + icon_width, 0, -padding, 0)
        painter.setFont(self.font())
        painter.setPen(option.palette.buttonText().color())
        draw_inline_text(painter, rect, Qt.AlignmentFlag.AlignLeft, text, elide=True)
        painter.end()


class SidebarSelectionBar(QWidget):
    """选中指示条：在导航行之间滑动，取代静态的左边框"""

    SLIDE_MS = 200
    BAR_WIDTH = 4
    RETRY_LIMIT = 3

    def __init__(self, sidebar):
        super().__init__(sidebar)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(sidebar.rect())
        self._target = None
        self._start = QRectF()
        self._end = QRectF()
        self._progress = 1.0
        self._slide_opacity = 1.0
        self._retries = 0
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.setInterval(0)
        self._retry_timer.timeout.connect(self._retry)
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(self.SLIDE_MS)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._apply_progress)
        self.hide()

    def _apply_progress(self, value):
        self._progress = float(value)
        self.update()

    def _ui_scale(self):
        sidebar = self.parentWidget()
        if sidebar is None:
            return 1.0
        return getattr(sidebar.window(), "_scale", 1.0)

    def _row_should_show(self, button):
        """目标行是否属于当前展示的导航列表"""
        sidebar = self.parentWidget()
        if sidebar is None or button is None:
            return False
        nav_stack = getattr(sidebar, "category_nav_stack", None)
        scroll = parent_scroll_area(button)
        return (
            nav_stack is not None
            and scroll is not None
            and nav_stack.currentWidget() is scroll
        )

    def _viewport_band(self, button):
        """按钮所在滚动区域视口在侧边栏坐标系中的矩形"""
        sidebar = self.parentWidget()
        scroll = parent_scroll_area(button)
        if sidebar is None or scroll is None:
            return None
        viewport = scroll.viewport()
        return QRectF(
            QPoint(viewport.mapTo(sidebar, QPoint(0, 0))),
            viewport.size(),
        )

    def _row_rect(self, button):
        """把按钮几何换算成侧边栏坐标系里可见的指示条矩形"""
        if not self._row_should_show(button):
            return None
        sidebar = self.parentWidget()
        scroll = parent_scroll_area(button)
        band = self._viewport_band(button)
        row = QRectF(QPoint(button.mapTo(sidebar, QPoint(0, 0))), button.size())
        bounds = QRectF(scroll.mapTo(sidebar, QPoint()), scroll.size())
        visible = row.intersected(band).intersected(bounds)
        if visible.height() < 1:
            return None
        width = max(2.0, round(self.BAR_WIDTH * self._ui_scale()))
        return QRectF(0.0, visible.y(), width, visible.height())

    def _current_rect(self):
        t = max(0.0, min(1.0, self._progress))
        return QRectF(
            0.0,
            self._start.y() + (self._end.y() - self._start.y()) * t,
            self._start.width() + (self._end.width() - self._start.width()) * t,
            self._start.height()
            + (self._end.height() - self._start.height()) * t,
        )

    def _present(self):
        self.show()
        self.raise_()
        self.update()

    def _schedule_retry(self):
        """布局可能在转场后才生效，等事件循环再定位一次"""
        if not self._retry_timer.isActive():
            self._retry_timer.start()

    def _retry(self):
        if self._retries >= self.RETRY_LIMIT:
            self.hide()
            return
        self._retries += 1
        self.refresh()

    def _entrance_rect(self, button, rect, previous):
        """指示条此前不在画面中时，从视口最近的边缘沿移动方向滑入"""
        width = rect.width()
        center = QRectF(0.0, rect.center().y(), width, 0.0)
        band = self._viewport_band(button)
        if band is None or previous is None:
            return center
        try:
            if parent_scroll_area(previous) is not parent_scroll_area(button):
                return center
            sidebar = self.parentWidget()
            old_row = QRectF(
                QPoint(previous.mapTo(sidebar, QPoint(0, 0))), previous.size()
            )
        except RuntimeError:
            return center
        if old_row.center().y() < rect.center().y():
            return QRectF(0.0, band.top(), width, 0.0)
        if old_row.center().y() > rect.center().y():
            return QRectF(0.0, band.bottom(), width, 0.0)
        return center

    def select(self, button, animate=False):
        previous = self._target
        self._target = button
        rect = self._row_rect(button)
        if rect is None:
            self._animation.stop()
            if self._row_should_show(button):
                self._schedule_retry()
            else:
                self.hide()
            return
        self._retries = 0
        self._animation.stop()
        if animate:
            if self.isVisible():
                start = self._current_rect()
            else:
                start = self._entrance_rect(button, rect, previous)
            self._start = start
            self._end = rect
            self._progress = 0.0
            self._animation.setStartValue(0.0)
            self._animation.setEndValue(1.0)
            self._animation.start()
        else:
            self._start = rect
            self._end = rect
            self._progress = 1.0
        self._present()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Move and self._row_should_show(self._target):
            if watched is parent_scroll_area(self._target).viewport():
                self.refresh()
        return super().eventFilter(watched, event)

    def refresh(self):
        """滚动、折叠或尺寸变化后按当前选中行重新定位"""
        rect = self._row_rect(self._target)
        if rect is None:
            self._animation.stop()
            self.hide()
            if self._row_should_show(self._target):
                self._schedule_retry()
            return
        self._retries = 0
        if self._animation.state() == QVariantAnimation.State.Running:
            self._end = rect
            self._present()
            return
        self._start = rect
        self._end = rect
        self._progress = 1.0
        self._present()

    def clear(self):
        self._retry_timer.stop()
        self._animation.stop()
        self._target = None
        self.hide()

    def set_slide_opacity(self, opacity):
        self._slide_opacity = opacity
        self.update()

    def paintEvent(self, event):
        rect = self._current_rect()
        if rect.width() < 0.5 or rect.height() < 0.5:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(self._slide_opacity)
        painter.fillRect(rect, QColor(ACCENT))
        painter.end()


class AnimatedSidebar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def set_sidebar_width(self, width):
        """固定宽度并立即刷新父布局，避免调整窗口时内容区滞后于侧边栏"""
        self.setFixedWidth(max(1, int(width)))
        parent = self.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().activate()

    @Property(float)
    def dragFallbackProgress(self):
        return getattr(self, "_drag_fallback_progress", 0.0)

    @dragFallbackProgress.setter
    def dragFallbackProgress(self, value):
        self._drag_fallback_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        bar = getattr(self, "_selection_bar", None)
        if bar is not None:
            bar.setGeometry(self.rect())

    def paintEvent(self, event):
        super().paintEvent(event)
        rect = self.rect()
        if rect.isEmpty():
            return
        painter = QPainter(self)
        dashboard = self.window()
        acrylic_requested = bool(
            getattr(dashboard, "_acrylic_enabled", False)
        )
        acrylic_enabled = acrylic_requested
        fallback_progress = self.dragFallbackProgress

        def blended_color(acrylic_color, normal_color):
            if DARK_MODE:
                acrylic_color = tuple(255 - part for part in reversed(acrylic_color[:3])) + (acrylic_color[3],)
                normal_color = tuple(255 - part for part in reversed(normal_color[:3])) + (normal_color[3],)
            if not acrylic_enabled:
                return QColor(*normal_color)
            return QColor(
                *(
                    round(start + (end - start) * fallback_progress)
                    for start, end in zip(
                        acrylic_color,
                        (48, 50, 52, 255) if DARK_MODE else (197, 199, 201, 255),
                    )
                )
            )

        gradient = QLinearGradient(0, 0, rect.width(), rect.height())
        gradient.setColorAt(
            0.0,
            blended_color((248, 251, 253, 76), (248, 251, 253, 210)),
        )
        gradient.setColorAt(
            0.52,
            blended_color((232, 240, 246, 68), (232, 240, 246, 198)),
        )
        gradient.setColorAt(
            1.0,
            blended_color((216, 231, 240, 76), (216, 231, 240, 208)),
        )
        painter.fillRect(rect, gradient)

        # 静态顶部柔光增强材质层次，不引入模糊或逐帧效果
        ui_scale = getattr(self.window(), "_scale", 1.0)
        highlight_height = min(rect.height(), max(1, round(168 * ui_scale)))
        highlight = QLinearGradient(0, 0, 0, highlight_height)
        highlight.setColorAt(0.0, QColor(255, 255, 255, 18))
        highlight.setColorAt(0.45, QColor(255, 255, 255, 7))
        highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(0, 0, rect.width(), highlight_height, highlight)

        painter.end()


class SidebarButtonSlideSlot(QWidget):
    def __init__(self, button, parent=None, *, keep_click_area=False):
        super().__init__(parent)
        self._button = button
        self._keep_click_area = keep_click_area
        self._slide_fraction = 0.0
        self._expanded_width = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setParent(self)
        button.setGeometry(self.rect())

    def set_slide(self, fraction, expanded_width):
        self._slide_fraction = fraction
        self._expanded_width = expanded_width
        self._position_button()

    def mousePressEvent(self, event):
        # 切换按钮离场后，原位置仍可点击反向播放
        if self._keep_click_area and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self._button.click()
            return
        super().mousePressEvent(event)

    def sizeHint(self):
        return self._button.sizeHint().expandedTo(self._button.minimumSize())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_button()

    def _position_button(self):
        # 图文按钮保持展开宽度，由槽位裁剪，避免文字在滑动中重新排版
        width = self._expanded_width if self._slide_fraction < 0 else self.width()
        self._button.setGeometry(round(self._slide_fraction * width), 0, width, self.height())


def build_shared_dashboard_sidebar(dashboard):
    from dashboard.builtin_pages import builtin_search_placeholder
    sidebar = AnimatedSidebar()
    sidebar.setObjectName("settingsSidebar")
    sidebar_layout = QVBoxLayout(sidebar)
    sidebar_layout.setContentsMargins(0, 0, 0, 0)
    sidebar_layout.setSpacing(0)
    sidebar._sidebar_top_gap = QSpacerItem(
        0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
    )
    sidebar_layout.addItem(sidebar._sidebar_top_gap)

    sidebar.sidebar_toggle = SidebarButton()
    sidebar.sidebar_toggle.setObjectName("settingsNav")
    sidebar.sidebar_toggle.setIcon(make_icon("\uE700", "#25252a", 22))
    sidebar.sidebar_toggle.setIconSize(QSize(22, 22))
    sidebar.sidebar_toggle.setAccessibleName("折叠或展开侧边栏")
    sidebar.sidebar_toggle.setToolButtonStyle(
        Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    )
    sidebar.sidebar_toggle.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
    )
    sidebar.sidebar_toggle.clicked.connect(dashboard._toggle_sidebar)
    sidebar.sidebar_toggle_slot = SidebarButtonSlideSlot(
        sidebar.sidebar_toggle, keep_click_area=True
    )
    sidebar._button_slide_slots = [sidebar.sidebar_toggle_slot]

    sidebar.home_button = SidebarButton(mouse_navigation_only=True)
    sidebar.home_button.setObjectName("settingsNav")
    sidebar.home_button.setText("\u00a0\u00a0主页")
    sidebar.home_button.setIcon(make_icon("\uE80F", "#25252a", 22))
    sidebar.home_button.setIconSize(QSize(22, 22))
    sidebar.home_button.setAccessibleName("主页")
    sidebar.home_button.setToolButtonStyle(
        Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    )
    sidebar.home_button.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
    )
    sidebar.home_button.clicked.connect(dashboard._show_home)
    sidebar.home_button_slot = SidebarButtonSlideSlot(sidebar.home_button)
    sidebar._button_slide_slots.append(sidebar.home_button_slot)

    sidebar.search = SearchLineEdit()
    sidebar.search.setObjectName("settingsSearch")
    sidebar.search.setPlaceholderText(builtin_search_placeholder())
    sidebar.search.setClearButtonEnabled(True)
    sidebar.search.configure_responsive()
    sidebar.search.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
    )
    sidebar.search_container = QWidget()
    search_layout = QHBoxLayout(sidebar.search_container)
    search_layout.setContentsMargins(0, 0, 0, 0)
    search_layout.addWidget(sidebar.search)

    sidebar.group_container = QWidget()
    group_layout = QHBoxLayout(sidebar.group_container)
    group_layout.setContentsMargins(0, 0, 0, 0)
    sidebar.group_label = MarkdownLabel("设置")
    sidebar.group_label.setObjectName("settingsGroupLabel")
    group_layout.addWidget(sidebar.group_label)

    for container in (sidebar.search_container, sidebar.group_container):
        effect = QGraphicsOpacityEffect(container)
        effect.setEnabled(False)
        container.setGraphicsEffect(effect)

    sidebar.category_nav_stack = QStackedWidget()
    sidebar.category_nav_stack.setObjectName("settingsSidebarNavStack")
    skeleton_nav = QWidget()
    skeleton_nav.setObjectName("settingsSidebarScrollContent")
    skeleton_layout = QVBoxLayout(skeleton_nav)
    skeleton_layout.setContentsMargins(0, 0, 0, 0)
    skeleton_layout.setSpacing(0)
    sidebar._skeleton_rows = []
    for _ in range(5):
        row = QFrame()
        row.setObjectName("dashboardSidebarSkeletonRow")
        row.setFixedHeight(40)
        skeleton_layout.addWidget(row)
        sidebar._skeleton_rows.append(row)
    skeleton_layout.addStretch(1)
    sidebar._skeleton_nav = skeleton_nav
    sidebar.category_nav_stack.addWidget(skeleton_nav)

    sidebar_schema = (
        ("fixed", sidebar.sidebar_toggle_slot),
        ("fixed", sidebar.home_button_slot),
        ("fixed", sidebar.search_container),
        ("group", sidebar.group_container),
        ("categories", sidebar.category_nav_stack),
    )
    for kind, widget in sidebar_schema:
        if kind == "categories":
            sidebar_layout.addWidget(widget, 1)
        else:
            sidebar_layout.addWidget(widget)
    sidebar._selection_bar = SidebarSelectionBar(sidebar)
    return sidebar
