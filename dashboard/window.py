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

import ctypes
import json
from pathlib import Path
import subprocess
import sys
import threading

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QFileSystemWatcher,
    QObject,
    QPoint,
    QPropertyAnimation,
    QSize,
    QThreadPool,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config import data_directory, load_config, load_storage, save_config, save_storage
from dashboard.widgets.text import MarkdownLabel
from dashboard.components.packages import builtin_packages, builtin_enabled
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.component_host import DashboardComponentHost
from dashboard.constants import (
    ACCENT,
    CAPTION_BUTTON_WIDTH,
    MAX_UI_SCALE,
    MIN_DASHBOARD_WIDTH,
    MIN_UI_SCALE,
    WINDOW_TITLE,
)
from dashboard.navigation import BUILTIN_PAGE_ROUTES, DashboardNavigation, DashboardPageRegistration
from dashboard.page_layout import (
    populate_dashboard_action_menu,
    standard_dashboard_page_chrome_style,
)
from dashboard.popup import AnimatedActionMenu, DashboardPopupLayer
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE, DASHBOARD_ROOT
from dashboard.theme import DARK_MODE, theme_color, theme_stylesheet
from dashboard.scaling import _target_screen, compute_ui_scale
from dashboard.search import GlobalSearchController, SearchLineEdit
from dashboard.widgets.cards import FeatureCard
from dashboard.widgets.inputs import DashboardColorButton
from dashboard.widgets.layouts import FlowLayout
from dashboard.widgets.painting import _font_glyph_icon
from dashboard.widgets.scrolling import (
    enable_auto_hide_scrollbars,
    enable_touch_scrolling,
)
from dashboard.widgets.sidebar import (
    build_shared_dashboard_sidebar,
    expanded_sidebar_width,
)
from dashboard.window_chrome import (
    TitleBar,
    WindowResizeHandler,
    _WindowShell,
    _set_acrylic_backdrop,
)
from dashboard.window_effects import (
    CloseSnapshot,
    InputGuard,
    PageRevealOverlay,
)
from dashboard.components.runtime import ComponentRuntimeManager
from runtime import (
    ComponentDirectoryWatch,
    close_shutdown_event,
    request_main_action,
    request_shutdown,
    show_windows_notification,
    wait_for_dashboard_page,
    wait_for_shutdown,
)


class ShutdownBridge(QObject):
    requested = Signal()


class PageRequestBridge(QObject):
    requested = Signal(str)


class Dashboard(DashboardComponentHost, DashboardNavigation, QMainWindow):
    def __init__(self, initial_page=None, *, page_registrations=()):
        super().__init__()
        self._page_registry = {}
        self._page_instances = {}
        # 档案恢复会重建编辑页，所有页面共用同一个串行发送队列
        self._assignment_sync_pool = QThreadPool(self)
        self._assignment_sync_pool.setMaxThreadCount(1)
        QApplication.instance().aboutToQuit.connect(self._assignment_sync_pool.waitForDone)
        self._builtin_packages = builtin_packages()
        config = load_config(CONFIG_FILE)
        self._active_component_ids = {key for key in self._builtin_packages if builtin_enabled(config, key)}
        self._builtin_cards = [card for package in self._builtin_packages.values() for card in package.home_cards]
        self._register_builtin_pages()
        self._builtin_page_registrations = dict(self._page_registry)
        self._filter_builtin_pages()
        self._component_directory = APPLICATION_DIR / "components"
        self._package_watch = ComponentDirectoryWatch(self._component_directory)
        self._package_cache = None
        self._component_state_path = data_directory(APPLICATION_DIR) / "components_enabled.json"
        self._component_grants_path = data_directory(APPLICATION_DIR) / "component_permissions.json"
        self._component_runtime = ComponentRuntimeManager(self, self._component_directory)
        self._component_startup_error = ""

        self._component_home_cards = []
        self._register_component_packages()
        for registration in page_registrations:
            self.register_page(registration)
        self._initial_category = None
        if isinstance(initial_page, str) and initial_page.startswith("hwm:"):
            initial_page, self._initial_category = BUILTIN_PAGE_ROUTES.get(initial_page[4:], (None, None))
        self._initial_page = initial_page if initial_page in self._page_registry else None
        QApplication.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
        self.setObjectName("dashboard")
        self.setWindowTitle(WINDOW_TITLE)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._acrylic_enabled = bool(
            config.get("dashboard_full_acrylic", True)
        )
        # DWM paints acrylic across the dashboard HWND, including transparent margins
        self._use_resize_input_ring = self._acrylic_enabled and sys.platform == "win32"
        self._update_resize_margins()
        self._acrylic_drag_fallback = False
        self._acrylic_drag_timer = QTimer(self)
        self._acrylic_drag_timer.setSingleShot(True)
        self._acrylic_drag_timer.setInterval(1200)
        self._acrylic_drag_timer.timeout.connect(
            self._restore_acrylic_after_move
        )
        self._shutdown_event = None
        self._shutdown_bridge = ShutdownBridge(self)
        self._shutdown_bridge.requested.connect(self.close)
        self._page_event = None
        self._route_event = None
        self._page_bridge = PageRequestBridge(self)
        self._page_bridge.requested.connect(
            self._open_requested_page, Qt.ConnectionType.QueuedConnection
        )
        self._closing = False
        self._close_overlay = None
        self._popup_layer = None
        self._cards = {}
        self._page_history = []
        self._lazy_build_pending = False
        self._home_initialized = False
        self._active_page = None
        self._sidebar_collapsed = False
        self._sidebar_transitioning = False
        self._page_reveal_callback = None
        self._scale = compute_ui_scale(_target_screen())
        self._screen_hooked = False
        self._build_ui()
        self._tray_request_timer = QTimer(self)
        self._tray_request_timer.timeout.connect(self._process_component_tray_requests)
        self._tray_request_timer.setInterval(500)
        self._tray_watcher = QFileSystemWatcher(self)
        self._tray_watcher.directoryChanged.connect(self._watch_tray_requests)
        self._watch_tray_requests()
        self._input_guard = InputGuard(self)
        self._input_lock_timer = QTimer(self)
        self._input_lock_timer.setSingleShot(True)
        self._input_lock_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._input_lock_timer.timeout.connect(
            lambda: self._input_guard.release("page")
        )
        self._input_lock_timer.timeout.connect(self._reveal_overlay.allow_interruption)
        if self._initial_page is not None:
            page = self._ensure_page(self._initial_page, self._initial_category)
            self._select_registered_category(page, self._initial_category)
            self._active_page = page
            self._shared_sidebar.category_nav_stack.setCurrentWidget(
                page.category_nav_scroll
            )
            self._shared_sidebar.group_label.setText(page.SIDEBAR_GROUP_LABEL)
            self._page_stack.setCurrentWidget(page)
            self._stack.setCurrentWidget(self._page_shell)
            self._prepare_registered_page(self._initial_page, page)
        self._apply_scale(self._scale)

    def _set_builtin_enabled(self, key, enabled):
        package = self._builtin_packages[key]
        if package.required:
            raise ValueError("必要组件不可停用")
        config = load_config(CONFIG_FILE)
        states = config.get("builtin_components")
        config["builtin_components"] = {**(states if isinstance(states, dict) else {}), key: enabled}
        save_config(CONFIG_FILE, config)
        page_id = key.removeprefix("hwm_")
        if enabled:
            self._active_component_ids.add(key)
        else:
            self._active_component_ids.discard(key)
            if self._current_view()[0] == page_id:
                self._show_home()
            self._page_history[:] = [view for view in self._page_history if view[0] != page_id]

        if key == "hwm_push":
            request_main_action("schedule")
        if key == "hwm_preview" and not enabled:
            request_shutdown("assignment_preview")
        if key == "hwm_desktop" and not enabled:
            request_shutdown("desktop")
        self._filter_builtin_pages()
        self._refresh_home_features()
        if self._home_initialized:
            self._populate_home_cards()

    def _refresh_home_features(self):
        features = self._build_home_features()
        self._home_features = features
        self._feature_search_entries = [
            {
                "title": title,
                "description": description,
                "glyph": glyph,
                "target": ("component", component),
            }
            for title, description, glyph, component in features
        ]
        self._feature_search_entries.insert(
            0,
            {
                "title": "主页",
                "description": "仪表盘功能入口",
                "glyph": "\uE80F",
                "target": ("home",),
            },
        )
        if hasattr(self, "_global_search"):
            self._global_search.refresh()

    def _populate_home_cards(self):
        # 启停内置组件只增删对应的卡片，保留其余控件和绑定
        for feature in self._cards.keys() - set(self._home_features):
            card = self._cards.pop(feature)
            self._flow.removeWidget(card)
            card.hide()
            card.deleteLater()
        for index, feature in enumerate(self._home_features):
            if feature in self._cards:
                continue
            title, description, glyph, component = feature
            card = FeatureCard(title, description, glyph)
            card.clicked.connect(lambda _checked=False, target=component: self._open_component(target))
            if self._home_initialized and self._scale != 1.0:
                card.apply_scale(self._scale)
            self._cards[feature] = card
            self._flow.insertWidget(index, card)
        self._flow.invalidate()

    def _filter_builtin_pages(self):
        for page_id, registration in self._builtin_page_registrations.items():
            if f"hwm_{page_id}" in self._active_component_ids:
                self._page_registry[page_id] = registration
            else:
                self._page_registry.pop(page_id, None)
        self._home_card_specs = [
            card for key, package in self._builtin_packages.items()
            if key in self._active_component_ids
            for card in package.home_cards
        ]

    def _register_builtin_pages(self):
        cards = {
            BUILTIN_PAGE_ROUTES[spec["page"][4:]][0]: (index, spec)
            for index, spec in enumerate(self._builtin_cards)
            if "page" in spec
        }
        factories = {
            "settings": "settings.DashboardSettingsPage",
            "assignment": "assignments.DashboardAssignmentPage",
            "push": "push.DashboardPushPage",
            "data": "data.DashboardDataPage",
            "app": "app.DashboardAppPage",
        }
        for page_id in factories:
            factory = factories[page_id]
            index, card = cards[page_id]
            self.register_page(DashboardPageRegistration(
                page_id, factory, card["title"], card["description"],
                card["glyph"], index,
                prepare=self._refresh_data_page if page_id == "data" else None,
                lazy_search=(("作业编辑", "overview"),) if page_id == "assignment" else (),
            ))

    def _build_home_features(self):
        features = []
        featured_pages = set()
        for card in self._home_card_specs:
            if ("page" in card) == ("component" in card):
                raise ValueError("首页卡片必须指定一个页面或组件目标")
            if "page" in card:
                route = card["page"]
                target = BUILTIN_PAGE_ROUTES.get(route[4:]) if route.startswith("hwm:") else None
                page_id = target[0] if target else None
                if page_id not in self._page_registry or page_id in featured_pages:
                    raise ValueError(f"无效或重复的首页页面：{page_id}")
                featured_pages.add(page_id)
                component = f"internal_{route}"
            else:
                component = card["component"]
                if component not in ("assignment_preview", "desktop"):
                    raise ValueError(f"未知的首页组件：{component}")
            features.append((card["title"], card["description"], card["glyph"], component))
        for entry in sorted(self._page_registry.values(), key=lambda entry: entry.home_order):
            if entry.home_card and entry.id not in featured_pages:
                features.append((entry.title, entry.description, entry.glyph, f"internal_{entry.id}"))
        features.extend(self._component_home_cards)
        return features

    def _build_ui(self):
        shell = _WindowShell()
        shell.setObjectName("windowShell")
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self._stack = QStackedWidget()
        self._stack.setObjectName("dashboardStack")
        shell_layout.addWidget(self._stack)

        central = QWidget()
        central.setObjectName("central")
        scroll_area = QScrollArea()
        scroll_area.setObjectName("contentScroll")
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setWidgetResizable(True)
        enable_auto_hide_scrollbars(scroll_area)
        enable_touch_scrolling(scroll_area)
        scroll_area.setWidget(central)
        self._stack.addWidget(scroll_area)
        self._home_scroll_area = scroll_area
        self._home_central = central

        self._page_shell = QWidget()
        self._page_shell.setObjectName("dashboardPageShell")
        page_shell_layout = QHBoxLayout(self._page_shell)
        page_shell_layout.setContentsMargins(0, 0, 0, 0)
        page_shell_layout.setSpacing(0)
        self._shared_sidebar = build_shared_dashboard_sidebar(self)
        page_shell_layout.addWidget(self._shared_sidebar)
        self._page_stack = QStackedWidget()
        self._page_stack.setObjectName("dashboardContentStack")
        page_shell_layout.addWidget(self._page_stack, 1)
        self._stack.addWidget(self._page_shell)

        self._loading_page = QWidget()
        self._loading_page.setObjectName("dashboardLoadingPage")
        self._loading_page.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True
        )
        loading_layout = QVBoxLayout(self._loading_page)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        loading_layout.setSpacing(0)
        self._loading_header = QWidget()
        self._loading_header.setObjectName("dashboardLoadingHeader")
        self._loading_header.setFixedHeight(170)
        loading_layout.addWidget(self._loading_header)
        loading_body = QWidget()
        loading_body.setObjectName("dashboardLoadingBody")
        self._loading_body_layout = QVBoxLayout(loading_body)
        self._loading_body_layout.setContentsMargins(30, 12, 30, 28)
        self._loading_body_layout.setSpacing(18)
        self._loading_rows = []
        for _ in range(3):
            row = QFrame()
            row.setObjectName("dashboardLoadingRow")
            row.setFixedHeight(74)
            self._loading_body_layout.addWidget(row)
            self._loading_rows.append(row)
        self._loading_body_layout.addStretch(1)
        loading_layout.addWidget(loading_body, 1)
        self._page_stack.addWidget(self._loading_page)
        self.setCentralWidget(shell)
        shell.raise_border()
        self._content = central

        self._refresh_home_features()

        if self._initial_page is None:
            self._build_home_page()

        search_sources = [self._shared_sidebar.search]
        if self._home_initialized:
            search_sources.append(self.search)
        self._global_search = GlobalSearchController(self, search_sources)
        self._reveal_overlay = PageRevealOverlay(
            self._stack, background=QColor(theme_color("#ffffff"))
        )
        self._reveal_overlay.animation.finished.connect(self._finish_reveal)
        self._title_bar = TitleBar(self, self._stack)
        self._position_title_bar()
        self._resize_handler = WindowResizeHandler(self, shell)
        QApplication.instance().installEventFilter(self._global_search)

    def _build_home_page(self):
        central = self._home_central
        scroll_area = self._home_scroll_area
        page = QVBoxLayout(central)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        self._page = page

        heading = MarkdownLabel(WINDOW_TITLE)
        heading.setObjectName("pageTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_font = QFont()
        title_font.setFamilies(["Segoe UI Light", "Microsoft YaHei UI Light"])
        title_font.setWeight(QFont.Weight.Light)
        heading.setFont(title_font)
        page.addWidget(heading)

        line_height = self._base_line_height()
        self._title_gap = QSpacerItem(
            0, line_height * 2, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        page.addItem(self._title_gap)

        self.search = SearchLineEdit()
        self.search.setObjectName("searchBox")
        self.search.setPlaceholderText("查找项目和功能")
        self.search.setClearButtonEnabled(True)
        self.search.configure_responsive()
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search.setMinimumWidth(0)
        search_container = QWidget()
        search_container.setObjectName("homeSearchContainer")
        search_row = QHBoxLayout(search_container)
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.addWidget(self.search)
        page.addWidget(search_container)

        self._search_gap = QSpacerItem(
            0, line_height * 3, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        page.addItem(self._search_gap)

        self._flow = FlowLayout()
        self._populate_home_cards()

        page.addLayout(self._flow)
        page.addStretch(1)

        self.home_exit_button = DashboardColorButton(
            "", theme_color("#FFFFFF"), scroll_area, customizable_color=False
        )
        self.home_exit_button.setObjectName("homeExitButton")
        self.home_exit_button.setAccessibleName("退出")
        self.home_exit_button.setToolTip("退出")
        self.home_exit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_exit_button.clicked.connect(self._show_home_exit_popup)
        self.home_exit_button.raise_()
        self._home_initialized = True
        if hasattr(self, "_global_search"):
            self._global_search.register_source(self.search)

    def _position_title_bar(self):
        if not hasattr(self, "_title_bar") or not hasattr(self, "_stack"):
            return
        self._title_bar.setGeometry(
            0, 0, self._stack.width(), self._title_bar.height()
        )
        self._title_bar.raise_()

    def _position_home_exit(self):
        if not hasattr(self, "home_exit_button"):
            return
        parent = self.home_exit_button.parentWidget()
        self.home_exit_button.move(
            0, max(0, parent.height() - self.home_exit_button.height())
        )
        self.home_exit_button.raise_()

    def _toggle_sidebar(self):
        if self._active_page is not None:
            self._active_page._toggle_sidebar()

    def _apply_shared_sidebar_width(self):
        if self._active_page is not None:
            self._active_page.apply_sidebar_width(self._stack.width())
            return
        if self._sidebar_collapsed:
            width = max(1, round(CAPTION_BUTTON_WIDTH * self._scale))
            self._shared_sidebar.set_sidebar_width(width)
            self._shared_sidebar.home_button.setFixedSize(width, width)
            self._shared_sidebar.sidebar_toggle.setFixedSize(width, width)
            return
        self._shared_sidebar.set_sidebar_width(
            expanded_sidebar_width(
                self._stack.width(),
                self._scale,
                self._page_stack.minimumSizeHint().width(),
            )
        )

    def _apply_shared_sidebar_scale(self, scale):
        sidebar = self._shared_sidebar
        sidebar.layout().setContentsMargins(
            0, round(10 * scale), 0, round(14 * scale)
        )
        sidebar._sidebar_top_gap.changeSize(
            0, round(24 * scale),
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        sidebar.search.set_border_width(sidebar.search.BORDER_WIDTH * scale)
        sidebar.search.configure_responsive(scale)
        sidebar.search_container.layout().setContentsMargins(
            round(16 * scale), round(8 * scale),
            round(14 * scale), round(8 * scale)
        )
        sidebar.group_container.layout().setContentsMargins(
            round(16 * scale), 0, round(14 * scale), 0
        )
        for button in (sidebar.home_button, sidebar.sidebar_toggle):
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            button.setMinimumSize(0, round(48 * scale))
            button.setMaximumHeight(16777215)
        icon_size = max(14, round(22 * scale))
        sidebar.sidebar_toggle.setIcon(
            _font_glyph_icon("\uE700", "#25252a", icon_size)
        )
        sidebar.sidebar_toggle.setIconSize(QSize(icon_size, icon_size))
        sidebar.home_button.setIcon(
            _font_glyph_icon("\uE80F", "#25252a", icon_size)
        )
        sidebar.home_button.setIconSize(QSize(icon_size, icon_size))
        sidebar.layout().invalidate()
        sidebar.layout().activate()

    def _show_home_exit_popup(self):
        menu = self._new_action_menu()
        populate_dashboard_action_menu(menu, [
            {"label": "\u00a0\u00a0关闭窗口", "icon": "\uE8BB",
             "callback": self.close},
            {"label": "\u00a0\u00a0退出", "icon": "\uE7E8",
             "callback": lambda: request_main_action("exit")},
            {"label": "\u00a0\u00a0重启", "icon": "\uE777",
             "callback": lambda: request_main_action("restart")},
        ], self._scale)
        self._popup_action_menu(menu, self.home_exit_button)

    def _base_line_height(self):
        font = QFont(self.font())
        font.setPixelSize(max(8, round(14 * self._scale)))
        return QFontMetrics(font).height()

    def _apply_scale(self, scale):
        """按屏幕分辨率统一刷新字体、间距、卡片与控件尺寸"""
        scale = max(MIN_UI_SCALE, min(MAX_UI_SCALE, scale))
        self._scale = scale
        self._apply_style()
        self._title_bar.apply_scale(scale)
        self._position_title_bar()
        self._apply_shared_sidebar_scale(scale)
        for row in self._shared_sidebar._skeleton_rows:
            row.setFixedHeight(max(30, round(40 * scale)))
        self._loading_header.setFixedHeight(max(120, round(170 * scale)))
        self._loading_body_layout.setContentsMargins(
            round(30 * scale),
            round(12 * scale),
            round(30 * scale),
            round(28 * scale),
        )
        self._loading_body_layout.setSpacing(round(18 * scale))
        for row in self._loading_rows:
            row.setFixedHeight(max(48, round(74 * scale)))

        if self._home_initialized:
            self._apply_home_scale(scale)

        for page in self._page_instances.values():
            page.apply_scale(scale)
        if self._active_page is None:
            self._apply_shared_sidebar_width()
        if "settings" in self._page_instances:
            self._sync_settings_titlebar()
        self._resize_search()
        self._global_search.refresh()
        self._apply_window_limits(scale)

    def _apply_home_scale(self, scale):
        margin_x = max(12, round(36 * scale))
        margin_top = max(10, round(24 * scale)) + self._title_bar.height()
        margin_bottom = max(10, round(26 * scale))
        self._page.setContentsMargins(
            margin_x, margin_top, margin_x, margin_bottom
        )

        line_height = self._base_line_height()
        self._title_gap.changeSize(
            0, line_height * 2,
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self._search_gap.changeSize(
            0, line_height * 3,
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self._page.invalidate()

        self._flow.setSpacing(max(4, round(14 * scale)))
        self._flow.invalidate()
        for card in self._cards.values():
            card.apply_scale(scale)

        exit_icon_size = max(16, round(18 * scale))
        exit_button_size = max(32, round(40 * scale))
        self.home_exit_button.setFixedSize(exit_button_size, exit_button_size)
        self.home_exit_button.setIcon(
            _font_glyph_icon("\uE7E8", "#25252a", exit_icon_size)
        )
        self.home_exit_button.setIconSize(QSize(exit_icon_size, exit_icon_size))
        exit_font = QFont(self.font())
        exit_font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        exit_font.setPixelSize(max(9, round(14 * scale)))
        self.home_exit_button.setFont(exit_font)
        self._position_home_exit()
        self.search.set_border_width(self.search.BORDER_WIDTH * scale)

    def _apply_style(self):
        scale = self._scale
        base_size = max(9, round(14 * scale))
        title_size = max(12, round(20 * scale))
        search_size = max(10, round(16 * scale))
        card_title_size = max(11, round(16 * scale))
        card_description_size = max(9, round(14 * scale))
        search_pad_left = max(6, round(12 * scale))
        search_pad_right = max(10, round(24 * scale))
        self.setStyleSheet(theme_stylesheet(
            f"""
            QWidget#windowShell {{
                background: transparent;
            }}
            QWidget#central {{
                background: #ffffff;
                color: #242328;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {base_size}px;
            }}
            QWidget#dashboardPageShell,
            QStackedWidget#dashboardStack {{
                background: transparent;
            }}
            QWidget#dashboardLoadingPage,
            QWidget#dashboardLoadingHeader,
            QWidget#dashboardLoadingBody {{
                background: #ffffff;
            }}
            QFrame#dashboardLoadingRow {{
                background: #f0f2f4;
                border: none;
                border-radius: 0px;
            }}
            QScrollArea#contentScroll {{
                background: #ffffff;
                border: none;
            }}
            QLabel#pageTitle {{
                color: #201d24;
                font-size: {title_size}px;
            }}
            QLineEdit#searchBox, QLineEdit#settingsSearch {{
                background: {'rgba(43, 48, 54, 255)' if DARK_MODE else '#ffffff'};
                color: #242328;
                {'placeholder-text-color: rgba(170, 180, 188, 255);' if DARK_MODE else ''}
                border: none;
                border-radius: 0px;
                padding: 0px {search_pad_right}px 0px {search_pad_left}px;
                font-size: {search_size}px;
            }}
            QLineEdit#searchBox:!focus, QLineEdit#settingsSearch:!focus {{
                background: {'rgba(35, 40, 46, 255)' if DARK_MODE else 'rgba(255, 255, 255, 150)'};
            }}
            QPushButton#featureCard {{
                text-align: left;
                background: #ffffff;
                border: none;
                border-radius: 0px;
            }}
            QPushButton#featureCard:hover {{
                background: #f3f6f8;
            }}
            QPushButton#featureCard:pressed {{
                background: #e5f1f7;
            }}
            QLabel#featureIcon {{
                color: #315E7D;
                background: transparent;
            }}
            QLabel#featureTitle {{
                color: #25222a;
                font-size: {card_title_size}px;
            }}
            QLabel#featureDescription {{
                color: #716d75;
                font-size: {card_description_size}px;
            }}
            QWidget#titleBar {{
                background: transparent;
            }}
            QWidget#titleBarLeading {{
                background: transparent;
            }}
            QLabel#captionTitle {{
                color: #1c1b20;
                background: transparent;
            }}
            QPushButton#settingsBackCaption {{
                background: transparent;
                border: none;
                border-radius: 0px;
                color: #1c1b20;
            }}
            QPushButton#settingsBackCaption:hover,
            QPushButton#settingsBackCaption:pressed {{
                background: #315E7D;
                color: #ffffff;
            }}
            QPushButton#captionButton {{
                background: transparent;
                border: none;
                border-radius: 0px;
                color: #1c1b20;
            }}
            QPushButton#captionButton:hover {{
                background: #315E7D;
                color: #ffffff;
            }}
            QPushButton#captionButton:pressed {{
                background: #315E7D;
                color: #ffffff;
            }}
            QPushButton#captionClose {{
                background: transparent;
                border: none;
                border-radius: 0px;
                color: #1c1b20;
            }}
            QPushButton#captionClose:hover {{
                background: #c42b1c;
                color: #ffffff;
            }}
            QPushButton#captionClose:pressed {{
                background: #b0241a;
                color: #ffffff;
            }}
            """
        ))
        self._shared_sidebar.setStyleSheet(
            theme_stylesheet(standard_dashboard_page_chrome_style(
                scale, search_pad_left, search_pad_right
            ))
        )

    def _resize_search(self):
        if self._home_initialized:
            self.search.ensurePolished()
            self.search.configure_responsive(self._scale)
        self._shared_sidebar.search.ensurePolished()
        self._shared_sidebar.search.configure_responsive(self._scale)

    def _apply_window_limits(self, scale):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        bounds = screen.availableGeometry()
        edge = round(24 * scale)
        minimum_width = max(1, min(round(MIN_DASHBOARD_WIDTH * scale), bounds.width() - edge))
        minimum_height = max(1, min(round(400 * scale), bounds.height() - edge))
        self.setMinimumSize(minimum_width, minimum_height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_home_exit()
        if getattr(self, "_input_guard", None) is not None:
            self._input_guard.setGeometry(self.rect())
        if self._popup_layer is not None:
            self._popup_layer._position_contents()
        self._apply_shared_sidebar_width()
        self._resize_search()

    def moveEvent(self, event):
        super().moveEvent(event)
        if (
            self._acrylic_enabled
            and sys.platform == "win32"
            and self.isActiveWindow()
            and not self._closing
        ):
            self._begin_acrylic_fallback()
            self._acrylic_drag_timer.start()

    def _begin_acrylic_fallback(self):
        if not self._acrylic_enabled or sys.platform != "win32":
            return
        self._acrylic_drag_timer.stop()
        if not self._acrylic_drag_fallback:
            self._stop_acrylic_fallback_animation()
            self._acrylic_drag_fallback = True
            self._shared_sidebar.dragFallbackProgress = 1.0
            # 先铺好纯色底，避免系统移除模糊时透出桌面
            self._shared_sidebar.repaint()
            self._apply_native_acrylic(False)

    def _restore_acrylic_after_move(self):
        if not self._acrylic_drag_fallback:
            return
        self._acrylic_drag_fallback = False
        should_enable = bool(
            self._acrylic_enabled
            and self.isActiveWindow()
            and not self.isMinimized()
            and not self._closing
        )
        self._apply_native_acrylic(should_enable)
        if should_enable and self._native_backdrop_enabled:
            self._animate_acrylic_fallback(0.0)

    def _stop_acrylic_fallback_animation(self):
        animation = getattr(self, "_acrylic_fallback_animation", None)
        if animation is not None:
            animation.stop()
            self._acrylic_fallback_animation = None

    def _animate_acrylic_fallback(self, target):
        self._stop_acrylic_fallback_animation()
        animation = QPropertyAnimation(
            self._shared_sidebar, b"dragFallbackProgress", self
        )
        animation.setDuration(180)
        animation.setStartValue(self._shared_sidebar.dragFallbackProgress)
        animation.setEndValue(float(target))
        animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        animation.finished.connect(
            lambda: setattr(self, "_acrylic_fallback_animation", None)
        )
        self._acrylic_fallback_animation = animation
        animation.start()

    def changeEvent(self, event):
        super().changeEvent(event)
        if not hasattr(self, "_title_bar"):
            return
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self._title_bar.cancel_state_animation()
                self.setWindowOpacity(0.0)
            elif not event.oldState() & Qt.WindowState.WindowMinimized:
                self._title_bar.cancel_state_animation()
            self._update_resize_margins()
            self._title_bar.set_maximized(self.isMaximized())
            if (event.oldState() & Qt.WindowState.WindowMinimized
                    and not self.isMinimized()):
                self._title_bar.animate_restore()
        if event.type() == QEvent.Type.ActivationChange:
            if self._acrylic_drag_fallback:
                return
            if self.isActiveWindow():
                self._apply_native_acrylic(
                    self._acrylic_enabled and not self.isMinimized()
                )
                if self._acrylic_enabled:
                    self._shared_sidebar.dragFallbackProgress = 0.0

    def _update_resize_margins(self):
        margin = 0 if (
            self._use_resize_input_ring or self.isMaximized() or self.isFullScreen()
        ) else 3
        self.setContentsMargins(margin, margin, margin, margin)

    def paintEvent(self, event):
        super().paintEvent(event)
        # Windows ignores fully transparent pixels during hit testing
        if self.contentsMargins().left():
            painter = QPainter(self)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            color = QColor(0, 0, 0, 1)
            painter.fillRect(0, 0, self.width(), 3, color)
            painter.fillRect(0, self.height() - 3, self.width(), 3, color)
            painter.fillRect(0, 3, 3, self.height() - 6, color)
            painter.fillRect(self.width() - 3, 3, 3, self.height() - 6, color)
            painter.end()

    def showEvent(self, event):
        super().showEvent(event)
        self._resize_handler.sync_input_ring()
        self._apply_native_acrylic(
            self._acrylic_enabled
            and self.isActiveWindow()
            and not self.isMinimized()
            and not self._acrylic_drag_fallback
        )
        handle = self.windowHandle()
        if handle is not None and not self._screen_hooked:
            handle.screenChanged.connect(self._on_screen_changed)
            self._screen_hooked = True

    def _apply_native_acrylic(self, enabled):
        if not self._acrylic_enabled or sys.platform != "win32":
            return
        try:
            self._native_backdrop_enabled = _set_acrylic_backdrop(
                self.winId(), bool(enabled),
                0x9925211F if DARK_MODE else 0x66F8FBFD,
            )
        except (
            AttributeError,
            OSError,
            TypeError,
            ValueError,
            ctypes.ArgumentError,
        ):
            self._native_backdrop_enabled = False

    def _on_screen_changed(self, screen):
        if screen is None:
            return
        scale = compute_ui_scale(screen)
        if abs(scale - self._scale) < 0.01:
            return
        self._apply_scale(scale)
        self._content.updateGeometry()
        self._content.update()

    def _sync_settings_titlebar(self):
        pages = list(self._page_instances.values())
        current = self._active_page
        if current is not None and current in pages:
            self._title_bar.set_settings_mode(True, current.sidebar.width())

    def show_top_level_popup(
        self, title, entries=None, description="", custom_content=None
    ):
        """Build a popup from standard entries or embed a custom body widget."""
        if self._popup_layer is not None and self._popup_layer.isVisible():
            self._popup_layer.push_page(
                title, entries, description, custom_content
            )
            self._popup_layer.raise_()
            return self._popup_layer
        popup = DashboardPopupLayer(
            self, title, entries, description, custom_content
        )
        popup.closed.connect(self._popup_closed)
        self._popup_layer = popup
        popup.start()
        return popup

    def _new_action_menu(self):
        return AnimatedActionMenu.for_dashboard(self, self._scale)

    def _popup_action_menu(self, menu, anchor, align_left=False):
        previous = getattr(self, "_action_menu", None)
        if previous is not None:
            previous.close()
        self._action_menu = menu
        menu.aboutToHide.connect(
            lambda current=menu:
            setattr(self, "_action_menu", None)
            if getattr(self, "_action_menu", None) is current else None
        )
        menu.adjustSize()
        size = menu.sizeHint()
        position = anchor.mapToGlobal(
            QPoint(
                0 if align_left else anchor.width() - size.width(),
                -size.height() - 4,
            )
        )
        menu.popup(position)
        return menu

    def show_confirmation_menu(self, anchor, label, on_confirm, icon=""):
        menu = self._new_action_menu()
        action = menu.addAction(label)
        if icon:
            action.setIcon(
                _font_glyph_icon(
                    icon, "#25252a", max(15, round(16 * self._scale))
                )
            )
        action.triggered.connect(
            lambda _checked=False: on_confirm()
        )
        return self._popup_action_menu(menu, anchor)

    def show_message_popup(self, title, message):
        self.show_top_level_popup(
            title,
            entries=_load_dashboard_entries("popup/message.json", {
                "text": str(message),
                "close_popup_page": self.close_popup_page,
                "accent": ACCENT,
            }),
        )

    def _popup_closed(self):
        self._popup_layer = None
        self._trim_component_pages()
        self._global_search.restore_home_focus()

    def close_popup_page(self):
        if self._popup_layer is not None:
            self._popup_layer.go_back()

    def show_color_picker(self, initial_color, on_selected):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(
            round(12 * self._scale),
            round(12 * self._scale),
            round(12 * self._scale),
            round(12 * self._scale),
        )
        dialog = QColorDialog(QColor(initial_color), page)
        dialog.setWindowTitle("选择颜色")
        dialog.setWindowFlags(Qt.WindowType.Widget)
        dialog.setFont(QFont("Microsoft YaHei UI", 10))
        dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        translations = {
            "Hue": "色调", "Saturation": "饱和度", "Value": "明度",
            "Red": "红色", "Green": "绿色", "Blue": "蓝色",
            "Alpha": "不透明度", "HTML": "颜色代码", "Pick Screen Color": "屏幕取色",
            "Basic colors": "基本颜色", "Custom colors": "自定义颜色",
            "Add to Custom Colors": "添加到自定义颜色",
            "OK": "确定", "Cancel": "取消",
        }
        for button in dialog.findChildren(QPushButton):
            label = button.text().replace("&", "").strip()
            if label in translations:
                button.setText(translations[label])
        for label in dialog.findChildren(QLabel):
            text = label.text().replace("&", "").strip()
            if text in translations:
                label.setText(translations[text])
        layout.addWidget(dialog)

        def accept_color():
            color = dialog.currentColor()
            if color.isValid():
                on_selected(color)
            self.close_popup_page()

        dialog.accepted.connect(accept_color)
        dialog.rejected.connect(self.close_popup_page)
        self.show_top_level_popup(
            "选择颜色", custom_content=page
        )

    def _open_component(self, component):
        if self._lazy_build_pending:
            return
        if component == "assignment_preview" and "hwm_preview" not in self._active_component_ids:
            return
        if component == "desktop" and "hwm_desktop" not in self._active_component_ids:
            return
        page_id = component.removeprefix("internal_")
        if page_id != component and page_id.startswith("hwm:"):
            self.open_page(page_id)
            return
        if page_id != component and page_id in self._page_registry:
            self.open_page(page_id)
            return
        try:
            names = {
                "assignment_preview": "preview.py",
                "desktop": "desktop.py",
            }
            if getattr(sys, "frozen", False):
                command = [sys.executable, "--component", component]
            else:
                target = DASHBOARD_ROOT / names[component]
                pythonw = Path(sys.executable).with_name("pythonw.exe")
                executable = pythonw if pythonw.exists() else Path(sys.executable)
                command = [str(executable), str(target)]
            subprocess.Popen(
                command,
                cwd=str(DASHBOARD_ROOT),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if component == "desktop":
                self.showMinimized()
        except (OSError, KeyError) as error:
            self.show_message_popup("启动失败", str(error))

    def set_page_event(self, event):
        self._page_event = event

    def set_route_event(self, event):
        self._route_event = event

    def start_page_watcher(self):
        """在事件循环启动后监听来自托盘或启动参数的页面切换请求"""
        from runtime import create_dashboard_page_event
        self._archive_page_event = create_dashboard_page_event("archive")
        threading.Thread(target=self._wait_for_archive_request, daemon=True).start()
        if self._route_event is not None:
            threading.Thread(
                target=self._wait_for_route_request,
                daemon=True,
                name="dashboard-route",
            ).start()
        if self._page_event is None:
            return
        threading.Thread(
            target=self._wait_for_page_request,
            daemon=True,
            name="dashboard-page",
        ).start()

    def _wait_for_archive_request(self):
        while wait_for_dashboard_page(self._archive_page_event):
            self._page_bridge.requested.emit("archive")

    def _wait_for_page_request(self):
        while wait_for_dashboard_page(self._page_event):
            self._page_bridge.requested.emit("assignment")

    def _wait_for_route_request(self):
        while wait_for_dashboard_page(self._route_event):
            page = None
            try:
                request_file = CONFIG_FILE.with_name("dashboard_page_request.json")
                request = json.loads(request_file.read_text(encoding="utf-8-sig"))
                if isinstance(request, dict) and isinstance(request.get("page"), str):
                    page = request["page"].strip() or None
            except (OSError, ValueError, TypeError):
                page = None
            if page:
                self._page_bridge.requested.emit(page)

    def _open_requested_page(self, page):
        if not isinstance(page, str) or self._lazy_build_pending:
            return
        if page == "archive":
            page = "hwm:data/backup"
        if not page:
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.open_page(page)

    def set_shutdown_event(self, event):
        self._shutdown_event = event

    def start_shutdown_watcher(self):
        """在事件循环启动后再监听退出事件，避免窗口在进入 exec 前被关闭"""
        if self._shutdown_event is None:
            return
        threading.Thread(
            target=self._wait_for_shutdown,
            args=(self._shutdown_event,),
            daemon=True,
            name="dashboard-shutdown",
        ).start()

    def _wait_for_shutdown(self, event):
        if wait_for_shutdown(event):
            self._shutdown_bridge.requested.emit()

    def closeEvent(self, event):
        if self._close_overlay is not None:
            # 关闭动画仍在播放，等动画结束后由回调真正关闭
            event.ignore()
            return
        if not self._closing and self.isVisible() and not self.isMinimized():
            event.ignore()
            self._title_bar.cancel_state_animation()
            self._start_close_animation()
            return
        self._closing = True
        self._component_runtime.shutdown()
        self._package_watch.close()
        self._tray_request_timer.stop()
        self._tray_watcher.blockSignals(True)
        QApplication.instance().removeEventFilter(self._global_search)
        self._global_search.popup.hide()
        self._resize_handler.sync_input_ring()
        self._resize_handler._update_resize_cursor(Qt.Edges())
        QApplication.instance().removeEventFilter(self._resize_handler)
        geometry = (
            self.normalGeometry()
            if self.isMaximized() or self.isMinimized()
            else self.frameGeometry()
        )
        if geometry.isValid():
            try:
                storage_file = CONFIG_FILE.parent / "storage.json"
                storage = load_storage(storage_file)
                storage["fluent_dashboard_geometry"] = {
                    "x": geometry.x(),
                    "y": geometry.y(),
                    "width": geometry.width(),
                    "height": geometry.height(),
                }
                save_storage(storage_file, storage)
            except (OSError, TypeError, ValueError) as error:
                show_windows_notification(
                    "保存窗口位置失败：{}".format(error),
                    "保存窗口位置失败",
                )
        if self._shutdown_event is not None:
            close_shutdown_event(self._shutdown_event)
            close_shutdown_event(getattr(self, "_archive_page_event", None))
            self._shutdown_event = None
        event.accept()

    def _start_close_animation(self):
        """用窗口快照播放关闭动画；主窗口快照上屏后整体透明，避免挡在快照周围"""
        self._closing = True
        overlay = CloseSnapshot(self.grab(), self.geometry())
        overlay.finished.connect(self._finish_close_animation)
        self._close_overlay = overlay
        overlay.presented.connect(lambda: self.setWindowOpacity(0.0))
        overlay.start()

    def _finish_close_animation(self):
        self._close_overlay = None
        self.close()
