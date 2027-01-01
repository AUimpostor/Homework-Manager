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

import weakref

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QScrollArea, QScroller, QScrollerProperties
from config import DESKTOP_RESTART_KEYS, load_config, touch_scroll_parameters
from dashboard.resources import CONFIG_FILE
from dashboard.theme import DARK_MODE, theme_color


def parent_scroll_area(widget):
    widget = widget.parentWidget()
    while widget is not None:
        if isinstance(widget, QScrollArea):
            return widget
        widget = widget.parentWidget()
    return None


_ACTIVE_SCROLLERS = weakref.WeakSet()


def _touch_scroll_config(config=None):
    return load_config(CONFIG_FILE) if config is None else config


def apply_touch_scroll_properties(scroller, config=None):
    """按配置写入 QScroller 惯性参数，返回惯性是否启用"""
    enabled, deceleration, minimum, maximum = touch_scroll_parameters(
        _touch_scroll_config(config)
    )
    properties = scroller.scrollerProperties()
    metric = QScrollerProperties.ScrollMetric
    properties.setScrollMetric(metric.DecelerationFactor, deceleration)
    if enabled:
        properties.setScrollMetric(metric.MinimumVelocity, minimum)
        properties.setScrollMetric(metric.MaximumVelocity, maximum)
    else:
        # 起滑速度高于最高速度，松手后不产生惯性滑行，拖动本身不受影响
        properties.setScrollMetric(metric.MinimumVelocity, maximum + 1.0)
        properties.setScrollMetric(metric.MaximumVelocity, maximum)
    # 连续划动按新的松手速度重新起滑，不再叠乘加速
    properties.setScrollMetric(metric.AcceleratingFlickSpeedupFactor, 1.0)
    properties.setScrollMetric(metric.AcceleratingFlickMaximumTime, 0.0)
    scroller.setScrollerProperties(properties)
    return enabled


def refresh_touch_scrolling(config=None):
    """按最新配置刷新已启用的触摸滚动区域"""
    config = _touch_scroll_config(config)
    enabled, *_metrics = touch_scroll_parameters(config)
    for scroller in list(_ACTIVE_SCROLLERS):
        try:
            apply_touch_scroll_properties(scroller, config)
            if not enabled:
                scroller.stop()
        except RuntimeError:
            _ACTIVE_SCROLLERS.discard(scroller)


def kinetic_scroll_tail(velocity, pixels_per_meter, config=None):
    """按惯性参数计算松手后的滑行距离与时长

    velocity 为逻辑像素每毫秒，pixels_per_meter 为屏幕每米逻辑像素数
    返回滑行距离的绝对值与时长（毫秒），未启用或低于起滑阈值时返回 None
    """
    if pixels_per_meter <= 0:
        return None
    enabled, deceleration, minimum, maximum = touch_scroll_parameters(
        _touch_scroll_config(config)
    )
    if not enabled:
        return None
    speed = abs(velocity) * 1000.0 / pixels_per_meter
    if speed < minimum:
        return None
    speed = min(speed, maximum)
    duration = speed / deceleration
    distance = 0.5 * speed * duration * pixels_per_meter
    return distance, duration * 1000.0


def enable_touch_scrolling(scroll_area, *, grab_gesture=True):
    """启用 QScrollArea 的触屏拖动及惯性滚动"""
    viewport = scroll_area.viewport()
    if grab_gesture:
        QScroller.grabGesture(
            viewport,
            QScroller.ScrollerGestureType.TouchGesture,
        )
    scroller = QScroller.scroller(viewport)
    _ACTIVE_SCROLLERS.add(scroller)
    apply_touch_scroll_properties(scroller)
    for scrollbar in (
        scroll_area.verticalScrollBar(),
        scroll_area.horizontalScrollBar(),
    ):
        scrollbar.sliderPressed.connect(scroller.stop)
        scrollbar.actionTriggered.connect(
            lambda _action, active_scroller=scroller: active_scroller.stop()
        )
    return scroller


class _AutoHideScrollBars(QObject):
    IDLE_TIMEOUT_MS = 900
    COLLAPSED_EXTENT = 2
    # 折叠后仅剩 2px 宽，原生浅灰滑块在白底上几乎不可见，
    # 折叠态需换用更深的颜色保证可辨识度
    COLLAPSED_HANDLE_COLOR = theme_color("#4B4B4B")
    HIT_TOLERANCE = 3

    def __init__(self, scroll_area):
        super().__init__(scroll_area)
        self._scroll_area = scroll_area
        self._base_stylesheet = scroll_area.styleSheet()
        self._viewport = scroll_area.viewport()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.IDLE_TIMEOUT_MS)
        self._timer.timeout.connect(self._hide)
        self._scrollbars = []
        self._collapsed = True
        self._reserve_vertical = False

        self._viewport.setMouseTracking(True)
        self._viewport.installEventFilter(self)
        scroll_area.setMouseTracking(True)
        scroll_area.installEventFilter(self)
        watched_parents = [self._viewport, scroll_area]
        for scrollbar, policy, orientation in (
            (
                scroll_area.verticalScrollBar(),
                scroll_area.verticalScrollBarPolicy(),
                Qt.Orientation.Vertical,
            ),
            (
                scroll_area.horizontalScrollBar(),
                scroll_area.horizontalScrollBarPolicy(),
                Qt.Orientation.Horizontal,
            ),
        ):
            scrollbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
            scrollbar.setMouseTracking(True)
            scrollbar.installEventFilter(self)
            scrollbar.sliderPressed.connect(self._show)
            scrollbar.sliderReleased.connect(self._schedule_hide)
            scrollbar_parent = scrollbar.parentWidget()
            if (
                scrollbar_parent is not None
                and scrollbar_parent not in watched_parents
            ):
                scrollbar_parent.setMouseTracking(True)
                scrollbar_parent.installEventFilter(self)
                watched_parents.append(scrollbar_parent)
            if policy != Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
                object_name = "autoHideScrollBar{}".format(id(scrollbar))
                scrollbar.setObjectName(object_name)
                extent = (
                    scrollbar.sizeHint().width()
                    if orientation == Qt.Orientation.Vertical
                    else scrollbar.sizeHint().height()
                )
                self._scrollbars.append(
                    (scrollbar, orientation, max(1, extent), object_name)
                )
        self._apply_extents()

    def reserve_vertical_space(self):
        """动态列表滚动条显隐时保持视口宽度，收起时仅缩窄滑块"""
        area = self._scroll_area
        if (self._reserve_vertical or
                area.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff):
            return
        self._reserve_vertical = True
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        bar = area.verticalScrollBar()
        bar.rangeChanged.connect(self._update_vertical_state)
        self._update_vertical_state(bar.minimum(), bar.maximum())
        self._apply_extents()

    def _update_vertical_state(self, minimum, maximum):
        self._scroll_area.verticalScrollBar().setEnabled(maximum > minimum)

    def _apply_extents(self):
        rules = []
        extents = []
        for scrollbar, orientation, expanded_extent, object_name in self._scrollbars:
            reserved = self._reserve_vertical and orientation == Qt.Orientation.Vertical
            extent = (
                expanded_extent
                if not self._collapsed or reserved
                else self.COLLAPSED_EXTENT
            )
            extents.append((scrollbar, orientation, extent, object_name))
            if orientation == Qt.Orientation.Vertical:
                direction = "vertical"
                size_rule = "width: {}px;".format(extent)
            else:
                direction = "horizontal"
                size_rule = "height: {}px;".format(extent)
            selector = "QScrollBar#{}".format(object_name)
            if self._collapsed:
                # 仅给 handle 设颜色时，Qt 仍会用原生样式绘制整条滚动条，
                # 因此必须同时清掉槽道与翻页区域背景，才会走自绘路径
                rules.append(
                    "{0}:{1} {{ {2} background: transparent; }}".format(
                        selector,
                        direction,
                        size_rule,
                    )
                )
                rules.append(
                    "{0}::handle:{1} {{ background: {2}; border: none; border-radius: 0px; }}".format(
                        selector,
                        direction,
                        self.COLLAPSED_HANDLE_COLOR,
                    )
                )
                rules.append(
                    "{0}::add-line:{1}, {0}::sub-line:{1} {{ {2}: 0px; background: transparent; }}".format(
                        selector,
                        direction,
                        "height" if direction == "vertical" else "width",
                    )
                )
                rules.append(
                    "{0}::add-page:{1}, {0}::sub-page:{1} {{ background: transparent; }}".format(
                        selector,
                        direction
                    )
                )
            else:
                rules.append(
                    "{}:{} {{ {} }}".format(selector, direction, size_rule)
                )
                track, handle, hover, pressed, line = (
                    ("#25282b", "#707a80", "#89969c", "#69c8d0", "#303438")
                    if DARK_MODE else
                    ("#f1f3f4", "#a0a7aa", "#808b90", "#315e7d", "#e5e9eb")
                )
                rules.extend((
                    "{0}:{1} {{ background: {2}; }}".format(selector, direction, track),
                    "{0}::handle:{1} {{ background: {2}; border: none; min-height: 24px; min-width: 24px; }}".format(selector, direction, handle),
                    "{0}::handle:{1}:hover {{ background: {2}; }}".format(selector, direction, hover),
                    "{0}::handle:{1}:pressed {{ background: {2}; }}".format(selector, direction, pressed),
                    "{0}::add-page:{1}, {0}::sub-page:{1} {{ background: transparent; }}".format(selector, direction),
                    "{0}::add-line:{1}, {0}::sub-line:{1} {{ background: {2}; border: none; }}".format(selector, direction, line),
                ))
            if reserved:
                if self._collapsed:
                    inset = max(0, extent - self.COLLAPSED_EXTENT)
                    rules.append(f"{selector}::handle:vertical {{ margin-left: {inset}px; }}")
                rules.append(
                    f"{selector}:vertical:disabled, {selector}::handle:vertical:disabled, "
                    f"{selector}::add-line:vertical:disabled, {selector}::sub-line:vertical:disabled "
                    "{ background: transparent; border: none; }"
                )
        if rules:
            stylesheet = "\n".join(
                item for item in (self._base_stylesheet, "\n".join(rules)) if item
            )
            self._scroll_area.setStyleSheet(stylesheet)
            for scrollbar, orientation, extent, _object_name in extents:
                container = scrollbar.parentWidget()
                if orientation == Qt.Orientation.Vertical:
                    container.setFixedWidth(extent)
                else:
                    container.setFixedHeight(extent)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type == QEvent.Type.Wheel:
            if self._is_over_scrollbar(QCursor.pos()):
                self._show()
        elif event_type in (
            QEvent.Type.Enter,
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
        ):
            global_position = (
                QCursor.pos()
                if event_type == QEvent.Type.Enter
                else event.globalPosition().toPoint()
            )
            if self._is_over_scrollbar(global_position):
                self._show()
        elif event_type == QEvent.Type.Leave:
            self._schedule_hide()
        return super().eventFilter(watched, event)

    def _is_over_scrollbar(self, global_position):
        position = self._scroll_area.mapFromGlobal(global_position)
        for scrollbar, orientation, _extent, _object_name in self._scrollbars:
            scrollbar_position = scrollbar.mapFrom(self._scroll_area, position)
            hit_area = scrollbar.rect()
            if orientation == Qt.Orientation.Vertical:
                hit_area.adjust(-self.HIT_TOLERANCE, 0, self.HIT_TOLERANCE, 0)
            else:
                hit_area.adjust(0, -self.HIT_TOLERANCE, 0, self.HIT_TOLERANCE)
            if hit_area.contains(scrollbar_position):
                return True
        return False

    def _show(self, *_args):
        self._timer.start()
        if self._collapsed:
            self._collapsed = False
            self._apply_extents()

    def _schedule_hide(self, *_args):
        self._timer.start()

    def _hide(self):
        if not self._collapsed:
            self._collapsed = True
            self._apply_extents()


def enable_auto_hide_scrollbars(scroll_area):
    scroll_area._auto_hide_scrollbars = _AutoHideScrollBars(scroll_area)


class _ContentWidthScrollArea(QScrollArea):
    """QScrollArea 让内部 widget 仅水平跟随视口宽度，高度由 widget 自身决定

    Qt 默认的 ``setWidgetResizable(True)`` 会在视口缩放时把内部 widget 强制
    resize 到与视口同高，当内部是 QStackedWidget 且各页内容多少不同步时，
    会把短页面也撑到视口高度，滚动条拖到底出现大片空白
    该子类只对内部 widget 设置宽度，让其高度保持自己的 sizeHint，
    这样滚动条总高度才会与实际内容高度一致
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._height_refresh = None

    def setHeightRefreshCallback(self, callback):
        """设置视口宽度变化后需要同步刷新内容高度的回调"""
        self._height_refresh = callback

    def resizeEvent(self, event):
        super().resizeEvent(event)
        widget = self.widget()
        if widget is not None:
            # 仅同步宽度，高度交给 widget 自身的 sizePolicy / fixedSize
            widget.setFixedWidth(self.viewport().width())
            widget.updateGeometry()
            # 等事件循环空闲时 layout 已根据新宽度重新算过，再刷新高度
            if self._height_refresh is not None:
                self._height_refresh()


RESTART_REQUIRED_CONFIG_KEYS = (
    *DESKTOP_RESTART_KEYS,
    "open_action",
    "tray_click_action",
    "tray_menu_action_order",
    "tray_menu_visible_actions",
    "dashboard_full_acrylic",
)


# 动画参数的界面元数据：标签、滑块范围、单位后缀、行说明
ANIMATION_PARAMETER_UI = {
    "scroll_step_interval": (
        "滚动间隔", 1, 200, " ms",
        "两步滚动之间的时间间隔，其他值不变时，此值越小滚动越流畅，但占用越高、滚动越慢（类似于FPS）",
    ),
    "scroll_step_size": (
        "每次滚动幅度", 1, 30, " px",
        "每一步滚动的距离，其他值不变时，此值越小滚动越流畅，但滚动越慢",
    ),
    "scroll_end_pause": (
        "滚动到末尾停留", 1, 5000, " ms",
        "滚动到末尾后停留的时长",
    ),
    "restart_pause": (
        "回到顶部后停留", 1, 5000, " ms",
        "回到顶部后重新开始前的等待时长",
    ),
    "fade_interval": (
        "淡入淡出间隔", 1, 200, " ms",
        "淡入、淡出每一步之间的时间间隔",
    ),
    "fade_step": (
        "淡入淡出步长", 1, 100, " %",
        "每一步变化的不透明度，此值越大过渡越快",
    ),
    "seamless_step_interval": (
        "滚动间隔", 1, 200, " ms",
        "两步滚动之间的时间间隔，其他值不变时，此值越小滚动越流畅，但占用越高、滚动越慢（类似于FPS）",
    ),
    "seamless_step_size": (
        "每次滚动幅度", 1, 30, " px",
        "每一步滚动的距离，其他值不变时，此值越小滚动越流畅，但滚动越慢",
    ),
    "seamless_loop_pause": (
        "循环重置停顿", 0, 5000, " ms",
        "一轮内容滚完后重置前的停顿",
    ),
    "seamless_loop_gap_permill": (
        "循环间留空", 1, 300, " ‰",
        "两轮内容之间的空白间距，此值越大间隔越明显",
    ),
}


TITLE_THEME_PARAMETER_UI = {
    "title_outline_opacity": (
        "描边透明度", 0, 100, " %",
        "数值越高，色块描边越接近主题颜色",
    ),
    "title_guide_line_width_permill": (
        "标题引导线宽度", 1, 1000, " ‰",
        "相对于显示器宽度设置标题右侧色块宽度",
    ),
}
