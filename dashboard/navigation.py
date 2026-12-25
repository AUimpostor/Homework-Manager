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

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
import re

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap, QRegion
from PySide6.QtWidgets import QWidget

from dashboard.constants import PAGE_TRANSITION_INPUT_LOCK_MS


BUILTIN_PAGE_ROUTES = {
    "settings/display": ("settings", "display"),
    "settings/appearance": ("settings", "appearance"),
    "settings/editing": ("settings", "editing"),
    "settings/custom_info": ("settings", "custom_info"),
    "settings/preferences": ("settings", "preferences"),
    "settings/dashboard_appearance": ("settings", "dashboard_appearance"),
    "settings/desktop": ("settings", "desktop"),
    "assignment/subject_list": ("assignment", "overview"),
    "push/schedule": ("push", "schedule"),
    "push/mail_subscribers": ("push", "mail"),
    "push/dingtalk_subscribers": ("push", "dingtalk"),
    "push/format": ("push", "format"),
    "data/overview": ("data", "overview"),
    "data/backup": ("data", "backup"),
    "app/about": ("app", "about"),
    "app/update": ("app", "update"),
}


@dataclass(frozen=True)
class DashboardPageRegistration:
    id: str
    factory: type | str
    title: str
    description: str
    glyph: str
    home_order: int
    prepare: Callable | None = None
    lazy_search: tuple = ()
    home_card: bool = True

    def page_class(self):
        if isinstance(self.factory, str):
            module, name = self.factory.split(".")
            return getattr(import_module(f"dashboard.pages.{module}"), name)
        return self.factory

    def search_entries(self):
        if self.lazy_search:
            return [{
                "title": title,
                "description": self.description,
                "glyph": self.glyph,
                "target": (self.id, category, None),
            } for title, category in self.lazy_search]
        return [{
            "title": category["display_name"],
            "description": category["content"],
            "glyph": category["glyph"],
            "target": (self.id, category["id"], None),
        } for category in self.page_class().CATEGORY_DEFINITIONS]


class DashboardNavigation:
    """Manage page registration, navigation history, and transitions."""

    COMPONENT_PAGE_CACHE_LIMIT = 4

    def register_page(self, registration):
        """Register a host-provided page before the dashboard UI is built."""
        if hasattr(self, "_home_features"):
            raise RuntimeError("页面必须在构建仪表盘前注册")
        self._register_page(registration)

    def _register_page(self, registration, *, component=False):
        page_id = registration.id
        pattern = r"[a-z][a-z0-9_]*:[a-z][a-z0-9_]*(?:/[a-z][a-z0-9_]*)*" if component else r"[a-z][a-z0-9_]*"
        if not re.fullmatch(pattern, page_id) or page_id in ("home", "component"):
            raise ValueError(f"无效的页面 ID: {page_id!r}")
        if page_id in self._page_registry:
            raise ValueError(f"重复的页面 ID: {page_id!r}")
        self._page_registry[page_id] = registration

    def _ensure_home_page(self):
        if self._home_initialized:
            return
        self._build_home_page()
        self._apply_home_scale(self._scale)
        self._resize_search()

    def _ensure_page(self, page_id, category=None):
        """首次进入时构建页面，避免拖慢窗口启动"""
        registration = self._page_registry[page_id]
        page = self._page_instances.get(page_id)
        if page is not None:
            return page
        factory = registration.page_class()
        if isinstance(registration.factory, str):
            page = factory(self, initial_category=category)
        else:
            page = factory(self)
        self._page_stack.addWidget(page)
        # Reparenting a styled QFrame may reset its contents margins.
        if hasattr(page, "_apply_category_margins"):
            page._apply_category_margins()
        self._page_instances[page_id] = page
        if abs(page._scale - self._scale) >= 0.01:
            page.apply_scale(self._scale)
        page.setGeometry(self._page_stack.rect())
        if page.layout() is not None:
            page.layout().activate()
        page.apply_sidebar_width(self._stack.width())
        self._global_search.register_source(page.search)
        self._resize_search()
        return page

    def _global_search_entries(self):
        entries = list(self._feature_search_entries)
        for registration in self._page_registry.values():
            page = self._page_instances.get(registration.id)
            if page is None:
                entries.extend(registration.search_entries())
                continue
            for entry in page.global_search_entries():
                _, index, row = entry["target"]
                category = page.CATEGORY_DEFINITIONS[index]["id"]
                entries.append({**entry, "target": (registration.id, category, row)})
        return entries

    def invalidate_assignment_page(self):
        self._discard_page("assignment")

    def _discard_page(self, page_id):
        page = self._page_instances.pop(page_id, None)
        if page is None:
            return
        # Pages share the search field, but each owns separate navigation slots.
        sidebar = self._shared_sidebar
        nav = page.category_nav_scroll
        sidebar._button_slide_slots[:] = [
            slot for slot in sidebar._button_slide_slots if not nav.isAncestorOf(slot)
        ]
        sidebar.category_nav_stack.removeWidget(nav)
        nav.deleteLater()
        self._page_stack.removeWidget(page)
        page.deleteLater()

    def _trim_component_pages(self):
        # 打开的浮窗可能仍在调用来源页面的回调，等浮窗关闭再回收
        if self._popup_layer is not None:
            return
        clean = [
            key for key, page in self._page_instances.items()
            if hasattr(page, "COMPONENT_PACKAGE") and not page._component_data_dirty
        ]
        for key in clean[:-self.COMPONENT_PAGE_CACHE_LIMIT]:
            if self._page_instances[key] is not self._active_page:
                self._discard_page(key)

    def _activate_search_entry(self, entry):
        if self._lazy_build_pending:
            return
        kind, *target = entry["target"]
        if kind == "home":
            self._show_home()
        elif kind == "component":
            self._open_component(target[0])
        elif kind in self._page_registry:
            self.open_page(kind, *target)

    def _current_view(self):
        """返回当前视图标识，供导航历史使用"""
        widget = self._active_page
        if widget is not None:
            for registration in self._page_registry.values():
                if widget is self._page_instances.get(registration.id):
                    index = widget.category_stack.currentIndex()
                    return (registration.id, widget.CATEGORY_DEFINITIONS[index]["id"])
        return ("home",)

    def _remember_view(self):
        """在离开当前视图前记录它，避免连续相同视图入栈"""
        view = self._current_view()
        if not self._page_history or self._page_history[-1] != view:
            self._page_history.append(view)

    def _navigate_back(self):
        """返回到上一页（刚刚浏览的页面），历史为空时回到主页"""
        if self._lazy_build_pending:
            return
        current = self._current_view()
        target = None
        while self._page_history:
            candidate = self._page_history.pop()
            if candidate != current:
                target = candidate
                break
        if target is None or target[0] == "home":
            self._show_home()
            return
        page_id, category = target
        page = self._ensure_page(page_id, category)
        self._select_registered_category(page, category)
        if self._active_page is not page:
            self._switch_page(
                page, entering=False,
                prepare=lambda: self._prepare_registered_page(page_id, page),
            )

    def _show_home(self):
        if self._lazy_build_pending:
            return
        self._ensure_home_page()
        self._page_history.clear()
        if self._stack.currentWidget() is self._page_shell:
            self._switch_page(self._stack.widget(0), entering=False)
        else:
            self._active_page = None
            self._stack.setCurrentIndex(0)
        self._title_bar._title.setText("仪表盘")
        self._title_bar.set_settings_mode(False)

    @staticmethod
    def _select_registered_category(page, category, row=None):
        if isinstance(category, str):
            category = next((
                index for index, definition in enumerate(page.CATEGORY_DEFINITIONS)
                if definition["id"] == category
            ), None)
        if category is not None and 0 <= category < page.category_stack.count():
            page.show_search_result(category, row)

    def open_page(self, page_id, category=None, row=None):
        """Open a registered page by ID and optionally select a category."""
        if page_id.startswith("hwm:"):
            target = BUILTIN_PAGE_ROUTES.get(page_id[4:])
            if target is None:
                self.show_message_popup("无法打开页面", "页面不存在或不能直接打开")
                return
            page_id, category = target
        if page_id not in self._page_registry:
            self.show_message_popup("无法打开页面", "页面不存在或所属组件未启用")
            return
        if self._lazy_build_pending:
            return
        page = self._page_instances.get(page_id)
        if page is None:
            self._start_lazy_page_build(page_id, category, row)
            return
        self._select_registered_category(page, category, row)
        if self._active_page is page:
            self._sync_settings_titlebar()
            return
        self._remember_view()
        self._switch_page(
            page, entering=True, prepare=lambda: self._prepare_registered_page(page_id, page)
        )

    def _start_lazy_page_build(self, page_id, category=None, row=None):
        """先播放进入空白页的转场，动画结束后再构建目标页并从空白页渐入"""
        if self._lazy_build_pending:
            return
        self._lazy_build_pending = True
        self._remember_view()
        self._apply_shared_sidebar_width()
        page_factory = self._page_registry[page_id].page_class()
        self._shared_sidebar.group_label.setText(
            page_factory.SIDEBAR_GROUP_LABEL
        )
        self._title_bar._title.setText("仪表盘")
        self._title_bar.set_settings_mode(
            True, self._shared_sidebar.width()
        )

        def build():
            if self._closing or self._close_overlay is not None:
                self._lazy_build_pending = False
                return
            page = None
            try:
                page = self._ensure_page(page_id, category)
                self._select_registered_category(page, category, row)
            finally:
                self._lazy_build_pending = False
            if page is not None and not self._closing and self._close_overlay is None:
                self._switch_page(
                    page,
                    entering=True,
                    prepare=lambda: self._prepare_registered_page(page_id, page),
                    fade_only=True,
                )

        # 等空白页的进入动画播放完毕后再开始构建，避免构建阻塞转场
        self._page_reveal_callback = build
        self._switch_page(self._loading_page, entering=True)

    @staticmethod
    def _refresh_data_page(page):
        if page.category_stack.currentIndex() == 1:
            page._refresh_backups()
        else:
            page.refresh_category(0)

    def _prepare_registered_page(self, page_id, page):
        page.apply_sidebar_width(self._stack.width())
        if hasattr(page, "COMPONENT_PACKAGE"):
            # 按实际访问顺序保留最近使用的页面，导航历史只记录路由
            self._page_instances.pop(page_id)
            self._page_instances[page_id] = page
            self._trim_component_pages()
        prepare = self._page_registry[page_id].prepare
        if prepare is not None:
            prepare(page)
        if getattr(page, "_pending_search_row", None) is not None:
            page._scroll_to_search_row()
        self._title_bar._title.setText("仪表盘")
        self._sync_settings_titlebar()

    def _switch_page(self, page, entering, prepare=None, fade_only=False):
        outgoing = self._reveal_overlay.capture_outgoing(
            self._stack.currentWidget(), self._capture_page_transition_frame
        )
        self._stack.layout().activate()
        if page is self._home_scroll_area:
            self._active_page = None
            self._stack.setCurrentWidget(page)
        else:
            self._stack.setCurrentWidget(self._page_shell)
            self._page_stack.setCurrentWidget(page)
            self._page_stack.layout().activate()
            page.setGeometry(self._page_stack.rect())
            page_layout = page.layout()
            if page_layout is not None:
                page_layout.activate()
            if page is self._loading_page:
                self._active_page = None
                self._apply_shared_sidebar_width()
                self._shared_sidebar.category_nav_stack.setCurrentWidget(
                    self._shared_sidebar._skeleton_nav
                )
                self._shared_sidebar._selection_bar.clear()
            else:
                self._active_page = page
                self._shared_sidebar.category_nav_stack.setCurrentWidget(
                    page.category_nav_scroll
                )
                self._shared_sidebar.group_label.setText(
                    page.SIDEBAR_GROUP_LABEL
                )
                page._apply_sidebar_mode()
        if prepare is not None:
            prepare()
        self._play_page_transition(
            self._capture_page_transition_frame(self._stack.currentWidget()),
            outgoing,
            entering,
            fade_only,
        )

    def _capture_page_transition_frame(self, widget):
        if widget is not self._page_shell:
            return widget.grab()

        # 保留侧栏的材质和控件颜色，不向快照填入窗口底色
        dpr = widget.devicePixelRatioF()
        frame = QPixmap(widget.size() * dpr)
        frame.setDevicePixelRatio(dpr)
        frame.fill(Qt.GlobalColor.transparent)
        widget.render(frame, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        return frame

    def _play_page_transition(self, incoming, outgoing, entering, fade_only=False):
        overlay = self._reveal_overlay
        overlay.setGeometry(self._stack.rect())
        self._input_guard.acquire("page")
        self._input_lock_timer.start(PAGE_TRANSITION_INPUT_LOCK_MS)
        overlay.play(outgoing, incoming, entering=entering, fade_only=fade_only,
                     loading=self._page_reveal_callback is not None)
        self._title_bar.raise_()

    def _finish_reveal(self):
        self._input_lock_timer.stop()
        self._input_guard.release("page")
        self._reveal_overlay.hide()
        self._reveal_overlay.clear_images()
        callback = self._page_reveal_callback
        self._page_reveal_callback = None
        if callback is not None:
            callback()
