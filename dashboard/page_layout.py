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

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dashboard.widgets.text import MarkdownLabel
from dashboard.constants import ACCENT
from dashboard.theme import DARK_MODE, theme_color
from dashboard.widgets.inputs import DashboardColorButton
from dashboard.widgets.layouts import FlowLayout
from dashboard.widgets.lists import DashboardSchemaList
from dashboard.widgets.painting import _standard_button_color, make_icon
from dashboard.widgets.scrolling import (
    _ContentWidthScrollArea,
    enable_auto_hide_scrollbars,
    enable_touch_scrolling,
)
from dashboard.widgets.sidebar import SidebarButton, SidebarButtonSlideSlot
from dashboard.page_renderer import (
    DashboardComponents,
    build_page_content as _build_page_content,
)


class _CategoryStack(QStackedWidget):
    def sizeHint(self):
        # 滚动区按当前分类锁定高度，避免每次调整宽度都测量隐藏分类的长文本
        current = self.currentWidget()
        if current is None:
            return super().sizeHint()
        hint = current.sizeHint()
        width = self.contentsRect().width()
        # 自动换行后的高度取决于实际可用宽度，默认建议尺寸可能裁掉首尾行
        if width > 0 and current.hasHeightForWidth():
            height = current.heightForWidth(width)
            if height >= 0:
                hint.setHeight(height)
        return hint.grownBy(self.contentsMargins())


def build_standard_dashboard_page(page, categories):
    """构建共享侧边栏与页面专属内容区域"""
    page.setObjectName("settingsPage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    shared_sidebar = page.dashboard._shared_sidebar
    page.sidebar = shared_sidebar
    page._sidebar_top_gap = shared_sidebar._sidebar_top_gap
    page.sidebar_toggle = shared_sidebar.sidebar_toggle
    page.sidebar_toggle_slot = shared_sidebar.sidebar_toggle_slot
    page.home_button = shared_sidebar.home_button
    page.search = shared_sidebar.search
    page.search_container = shared_sidebar.search_container
    page.group_container = shared_sidebar.group_container
    page.group_label = shared_sidebar.group_label
    page.group_label.setText(page.SIDEBAR_GROUP_LABEL)
    page._nav_icons.extend([
        (page.sidebar_toggle, "\uE700"),
        (page.home_button, "\uE80F"),
    ])

    page.category_header = QWidget()
    page.category_header.setObjectName("settingsContentHeader")
    header_layout = QVBoxLayout(page.category_header)
    header_layout.setContentsMargins(0, 0, 0, 0)
    header_layout.setSpacing(0)
    page.category_title = MarkdownLabel()
    page.category_title.setObjectName("settingsPageTitle")
    page._align_label(page.category_title)
    header_layout.addWidget(page.category_title)
    page.category_description = MarkdownLabel()
    page.category_description.setObjectName("settingsPageDescription")
    page._align_label(page.category_description)
    page.category_description.setWordWrap(True)
    header_layout.addWidget(page.category_description)

    page.category_stack = _CategoryStack()
    page.category_stack.setObjectName("settingsCategoryStack")
    # 垂直方向不强制扩张，让高度跟随当前分类页面的 sizeHint，
    # 避免短页面被撑到视口高度从而滚动到空白区域
    page.category_stack.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.Preferred,
    )

    # Keep stable navigation indices while deferring the category contents.
    category_widgets = []
    for category in categories:
        display_name = category["display_name"]
        content = category["content"]
        glyph = category.get("glyph", "")
        button = SidebarButton(mouse_navigation_only=True)
        button.setObjectName("settingsNav")
        button.setText("\u00a0\u00a0" + display_name)
        button.setIcon(make_icon(glyph, "#25252a", 22))
        button.setIconSize(QSize(22, 22))
        button.setAccessibleName(display_name)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setCheckable(True)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.clicked.connect(
            lambda _checked=False, index=len(page._categories): page._select_category(index)
        )
        page._nav_icons.append((button, glyph))
        page._category_buttons.append((button, display_name, content))
        category_widgets.append(button)
        page.category_stack.addWidget(QWidget())
        page._categories.append((display_name, content, None))
        page._category_glyphs.append(glyph)

    page.category_nav_scroll = QScrollArea()
    page.category_nav_scroll.setObjectName("settingsSidebarScroll")
    page.category_nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
    page.category_nav_scroll.setWidgetResizable(True)
    page.category_nav_scroll.setHorizontalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    page.category_nav_scroll.setVerticalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    page.category_nav_scroll.viewport().setObjectName(
        "settingsSidebarScrollViewport"
    )
    page.category_nav_scroll.viewport().setAutoFillBackground(False)
    page.category_nav_content = QWidget()
    page.category_nav_content.setObjectName("settingsSidebarScrollContent")
    page.category_nav_content.setAutoFillBackground(False)
    category_nav_layout = QVBoxLayout(page.category_nav_content)
    category_nav_layout.setContentsMargins(0, 0, 0, 0)
    category_nav_layout.setSpacing(0)
    for widget in category_widgets:
        button_slot = SidebarButtonSlideSlot(widget)
        shared_sidebar._button_slide_slots.append(button_slot)
        category_nav_layout.addWidget(button_slot)
    category_nav_layout.addStretch(1)
    page.category_nav_scroll.setWidget(page.category_nav_content)
    enable_auto_hide_scrollbars(page.category_nav_scroll)
    enable_touch_scrolling(page.category_nav_scroll)
    # 触屏越界和回弹会移动视口，此时滚动条数值可能不变
    page.category_nav_scroll.viewport().installEventFilter(shared_sidebar._selection_bar)
    # 导航滚动时指示条要跟随当前选中行
    page.category_nav_scroll.verticalScrollBar().valueChanged.connect(
        lambda *_args: shared_sidebar._selection_bar.refresh()
    )

    shared_sidebar.category_nav_stack.addWidget(page.category_nav_scroll)

    right = QWidget()
    right.setObjectName("settingsRight")
    right_layout = QVBoxLayout(right)
    right_layout.setContentsMargins(0, 0, 0, 0)
    right_layout.setSpacing(0)
    right_layout.addWidget(page.category_header)
    page.category_scroll = _ContentWidthScrollArea()
    page.category_scroll.setObjectName("settingsScroll")
    page.category_scroll.setFrameShape(QFrame.Shape.NoFrame)
    enable_touch_scrolling(page.category_scroll)
    page.category_scroll.setWidget(page.category_stack)
    enable_auto_hide_scrollbars(page.category_scroll)
    # 视口宽度变化时需要按当前分类页面重新锁定高度
    page.category_scroll.setHeightRefreshCallback(page._queue_category_height_refresh)
    right_layout.addWidget(page.category_scroll, 1)
    return layout, right, right_layout


def standard_dashboard_menu_style(scale, *, custom_arrow=False):
    right_padding = max(33, round(44 * scale)) if custom_arrow else max(18, round(24 * scale))
    style = f"""
        QMenu#settingsCancelMenu {{
            background: #f2f2f2;
            color: #242328;
            border: 1px solid transparent;
            padding: {max(2, round(3 * scale))}px 0px;
        }}
        QMenu#settingsCancelMenu::item {{
            background: transparent;
            padding: {max(6, round(8 * scale))}px {right_padding}px {max(6, round(8 * scale))}px {max(14, round(20 * scale))}px;
        }}
        QMenu#settingsCancelMenu::icon {{
            left: {max(14, round(20 * scale))}px;
        }}
        QMenu#settingsCancelMenu::separator {{
            height: 1px;
            background: transparent;
            margin: {max(3, round(4 * scale))}px {max(9, round(12 * scale))}px;
        }}
        QMenu#settingsCancelMenu::item:selected {{
            background: #d8d8d8;
            color: #242328;
        }}
        QMenu#settingsCancelMenu::item:disabled {{
            color: #858585;
        }}
    """
    if custom_arrow:
        style += """
        QMenu#settingsCancelMenu::right-arrow {
            image: none;
            width: 0px;
        }
        """
    return style


def standard_dashboard_list_style(scale):
    """返回页面和顶层浮窗共用的列表卡片外观"""
    accent = theme_color(ACCENT)
    red, green, blue = (int(accent[index:index + 2], 16) for index in (1, 3, 5))
    return f"""
        QWidget#dashboardSchemaListCard {{
            background: transparent;
            border: 1px solid transparent;
            border-left: {max(1, round(4 * scale))}px solid transparent;
            color: #25252a;
            font-family: "Segoe UI", "Microsoft YaHei UI";
            font-size: {max(10, round(14 * scale))}px;
        }}
        QWidget#dashboardSchemaListCard:hover {{
            background: rgba(255, 255, 255, {20 if DARK_MODE else 100});
        }}
        QWidget#dashboardSchemaListCard[selected="true"] {{
            background: rgba({red}, {green}, {blue}, {30 if DARK_MODE else 20});
            color: #25252a;
            border-left: {max(1, round(4 * scale))}px solid {accent};
        }}
        QLabel#dashboardSchemaListEmpty {{
            color: #8a8f98;
            padding: {max(12, round(16 * scale))}px 0px;
        }}
    """


def standard_dashboard_page_chrome_style(scale, search_pad_left, search_pad_right):
    """返回双栏标准中侧边栏和页面标题的统一外观"""
    return standard_dashboard_list_style(scale) + f"""
        QWidget#settingsPage {{
            background: #315E7D;
            font-family: "Segoe UI", "Microsoft YaHei UI";
        }}
        QWidget#settingsSidebar {{
            background-color: transparent;
        }}
        QWidget#settingsRight, QScrollArea#settingsScroll,
        QWidget#settingsContentHeader {{
            background: #ffffff;
        }}
        QLabel#settingsPageTitle {{
            color: #201d24;
            font-size: {max(24, round(36 * scale))}px;
        }}
        QLabel#settingsPageDescription {{
            color: #4b4950;
            font-size: {max(11, round(15 * scale))}px;
        }}
        QToolButton#settingsNav {{
            text-align: left;
            color: #25252a;
            background: transparent;
            border: none;
            border-left: {round(4 * scale)}px solid transparent;
            min-height: {round(48 * scale)}px;
            padding-left: {round(14 * scale)}px;
            font-size: {max(10, round(16 * scale))}px;
        }}
        QToolButton#settingsNav:hover {{
            background: rgba(255, 255, 255, 48);
        }}
        QToolButton#settingsNav[sidebarCollapsed="true"] {{
            text-align: center;
            padding-left: 0px;
            min-height: 0px;
        }}
        QFrame#dashboardSidebarSkeletonRow {{
            background: rgba(255, 255, 255, 48);
            border: none;
            border-left: {round(3 * scale)}px solid transparent;
            margin: {round(6 * scale)}px {round(14 * scale)}px;
            min-height: {round(28 * scale)}px;
        }}
        QScrollArea#settingsSidebarScroll {{
            background: transparent;
            border: none;
        }}
        QWidget#settingsSidebarScrollViewport,
        QWidget#settingsSidebarScrollContent {{
            background: transparent;
        }}
        QLabel#settingsGroupLabel {{
            color: #34343a;
            font-size: {max(10, round(14 * scale))}px;
            font-weight: 600;
            padding-top: {round(12 * scale)}px;
            padding-bottom: {round(4 * scale)}px;
        }}
        QLineEdit#settingsSearch {{
            background: {'rgba(43, 48, 54, 255)' if DARK_MODE else '#ffffff'};
            border: none;
            border-radius: 0px;
            color: #25252a;
            {'placeholder-text-color: rgba(170, 180, 188, 255);' if DARK_MODE else ''}
            padding: 0px {search_pad_right}px 0px {search_pad_left}px;
            font-size: {max(10, round(16 * scale))}px;
        }}
        QLineEdit#settingsSearch:!focus {{
            background: {'rgba(35, 40, 46, 255)' if DARK_MODE else 'rgba(255, 255, 255, 150)'};
        }}
    """


def populate_dashboard_action_menu(menu, choices, scale):
    actions = []
    for choice in choices:
        action = menu.addAction(str(choice["label"]))
        if choice.get("icon"):
            action.setIcon(make_icon(
                choice["icon"], "#25252a", max(15, round(16 * scale))
            ))
        callback = choice["callback"]
        action.triggered.connect(lambda _checked=False, run=callback: run())
        actions.append(action)
    return actions


def connect_dashboard_action(button, spec, page):
    callback = spec.get("callback")
    choices = spec.get("menu")
    if choices is None and callable(callback):
        button.clicked.connect(lambda _checked=False: callback())
        return
    if callback is not None or not isinstance(choices, list) or not choices:
        raise ValueError("按钮必须提供 callback 或非空 menu")

    def open_menu():
        dashboard = getattr(page, "dashboard", page)
        menu = dashboard._new_action_menu()
        populate_dashboard_action_menu(menu, choices, dashboard._scale)
        menu.aboutToHide.connect(menu.deleteLater)
        dashboard._popup_action_menu(menu, button)

    button.clicked.connect(open_menu)


def standard_dashboard_footer_style(scale):
    return f"""
        QWidget#settingsFooter {{
            background: #ffffff;
            border-top: 1px solid #e8e8e8;
            padding: {round(10 * scale)}px {round(30 * scale)}px;
        }}
    """


def build_standard_dashboard_footer(page, entries, *, flow=False):
    footer = QWidget(page)
    footer.setObjectName("settingsFooter")
    row = (FlowLayout(footer, spacing=0, alignment=Qt.AlignmentFlag.AlignRight)
           if flow else QHBoxLayout(footer))
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    components = DashboardComponents()
    for spec in entries:
        kind = spec["type"]
        if kind == "text":
            widget = MarkdownLabel(str(spec.get("text", "")), footer)
            widget.setObjectName("settingsStatus")
            scale = getattr(page, "_scale", 1.0)
            widget.setContentsMargins(round(10 * scale), 0, 0, 0)
            components.bind_text(spec, widget)
            row.addWidget(widget, 1)
        elif kind in ("secondary", "primary"):
            color = spec.get("color")
            if color is None:
                color = ACCENT if kind == "primary" else _standard_button_color()
            elif str(color).lower() != ACCENT.lower():
                color = theme_color(color)
            widget = DashboardColorButton(
                str(spec["label"]), color, footer,
                disabled_color=spec.get("disabled_color"),
                disabled_text_color=spec.get("disabled_text_color"),
                primary=kind == "primary",
            )
            widget.apply_scale(getattr(page, "_scale", 1.0))
            if spec.get("object_name"):
                widget.setObjectName(spec["object_name"])
            if spec.get("accessible_name"):
                widget.setAccessibleName(spec["accessible_name"])
            widget.setEnabled(spec.get("enabled", True))
            connect_dashboard_action(widget, spec, page)
            components.buttons.append(widget)
            row.addWidget(widget)
        else:
            raise ValueError(f"未知页底栏项目类型: {kind!r}")
        components.register(spec, widget)
    if not flow and not any(spec["type"] == "text" for spec in entries):
        row.insertStretch(0, 1)
    components.refresh()
    return footer, components


def build_standard_popup_footer(parent, entries, page):
    """使用标准页面条目构建浮窗底栏"""
    footer = QWidget(parent)
    footer.setObjectName("dashboardPopupFooter")
    layout = QVBoxLayout(footer)
    scale = getattr(page, "_scale", 1.0)
    layout.setContentsMargins(
        round(24 * scale), round(4 * scale),
        round(30 * scale), round(16 * scale),
    )
    build_page_content(layout, entries, page)
    return footer


def build_page_content(content, entries, page=None, *, components=None):
    return _build_page_content(
        content,
        entries,
        page,
        components=components,
        color_button_class=DashboardColorButton,
        schema_list_class=DashboardSchemaList,
        action_connector=connect_dashboard_action,
        separator_builder=build_standard_dashboard_footer,
        accent=ACCENT,
    )
