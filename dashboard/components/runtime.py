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

"""Run permissioned third-party component actions and JSON-line workers."""

import json
import base64
import locale
import stat
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl


_OUTPUT_LIMIT = 64 * 1024


class ComponentRuntimeManager(QObject):
    def __init__(self, dashboard, component_directory):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.component_directory = Path(component_directory)
        self._processes = {}
        self._workers = {}

    @staticmethod
    def open_target(target):
        url = QUrl.fromUserInput(target)
        if not url.isValid() or not url.scheme():
            raise ValueError("组件打开目标无效")
        if url.scheme().lower() not in {"http", "https", "mailto", "file"}:
            raise ValueError("组件只允许打开网址、邮件地址或文件")
        if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in {
            ".exe", ".com", ".bat", ".cmd", ".ps1", ".msi", ".scr",
            ".lnk", ".url", ".vbs", ".js",
        }:
            raise ValueError("可执行文件必须通过带权限的程序动作启动")
        if not QDesktopServices.openUrl(url):
            raise OSError("系统无法打开组件指定的目标")

    def run_action(self, package, action, data_store):
        if action["type"] == "open_web":
            url = QUrl(action["target"])
            if not url.isValid() or url.scheme().lower() not in {"http", "https"} or not url.host():
                raise ValueError("网页地址必须使用 http 或 https")
            if not QDesktopServices.openUrl(url):
                raise OSError("系统无法打开网页")
            return
        if action["type"] == "open_location":
            target = Path(action["target"])
            if action.get("select", False):
                if not target.is_file():
                    raise ValueError("要选中的文件不存在")
                arguments = ["/select,", str(target.resolve())]
            else:
                if not target.is_dir():
                    raise ValueError("目录不存在")
                arguments = [str(target.resolve())]
            self._start_process(package.id, "explorer.exe", arguments,
                                QProcessEnvironment.systemEnvironment(), None,
                                worker=False, data_store=data_store, package=package,
                                permission="open_location")
            return
        if action["type"] == "open_file" and Path(action["target"]).suffix.lower() not in {".exe", ".com"}:
            target = Path(action["target"])
            if not target.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve()))):
                raise OSError("系统无法打开文件")
            return
        if action["type"] == "worker":
            self._invoke_worker(package, action, data_store)
            return

        state = data_store.read()
        temp_dir = (
            tempfile.TemporaryDirectory(prefix="hwm-component-")
            if any(isinstance(arg, dict) and "resource" in arg
                   for arg in action.get("args", []))
            else None
        )
        arguments = self._resolve_arguments(
            action.get("args", []), state, package,
            Path(temp_dir.name) if temp_dir is not None else None,
        )
        env = QProcessEnvironment.systemEnvironment()
        program = action.get("target")
        native_arguments = None
        if action["type"] in ("cmd", "powershell"):
            if temp_dir is None:
                temp_dir = tempfile.TemporaryDirectory(prefix="hwm-component-")
            script_path = self._extract_resource(
                package.filename, action["script"], Path(temp_dir.name)
            )
            args_file = Path(temp_dir.name) / "arguments.json"
            args_file.write_text(
                json.dumps(arguments, ensure_ascii=False), encoding="utf-8"
            )
            env.insert("HWM_COMPONENT_ARGS_FILE", str(args_file))
            if action["type"] == "powershell":
                program = "powershell.exe"
                arguments = [
                    "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", str(script_path),
                    *arguments,
                ]
            else:
                program = os.environ.get("COMSPEC", "cmd.exe")
                env.insert("HWM_COMPONENT_SCRIPT", str(script_path))
                arguments = []
                native_arguments = '/d /s /c ""%HWM_COMPONENT_SCRIPT%""'
        if action.get("admin"):
            if temp_dir is None:
                temp_dir = tempfile.TemporaryDirectory(prefix="hwm-component-")
            program, arguments, env = self._prepare_elevated(
                package.id, program, arguments, env, temp_dir, data_store,
                native_arguments=native_arguments,
            )
            native_arguments = None
        self._start_process(
            package.id, program, arguments, env, temp_dir,
            worker=False, data_store=data_store, package=package,
            permission=action["type"], admin=action.get("admin", False),
            native_arguments=native_arguments,
            success_message=action.get("success_message", ""),
        )

    def _prepare_elevated(self, package_id, program, arguments, environment, temp_dir, data_store,
                          *, native_arguments=None):
        environment.insert("HWM_COMPONENT_ID", package_id)
        environment.insert("HWM_COMPONENT_DATA_DIR", str(data_store.directory))
        spec_path = Path(temp_dir.name) / "elevated.json"
        spec_path.write_text(json.dumps({
            "program": program, "arguments": arguments,
            "native_arguments": native_arguments,
            "environment": {key: environment.value(key) for key in environment.keys()},
            "working_directory": str(self.component_directory),
        }, ensure_ascii=False), encoding="utf-8")
        helper_args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve().parents[2] / "main.py")]
        helper_args += ["--component-elevated", str(spec_path)]
        environment.insert("HWM_ELEVATE_EXECUTABLE", sys.executable)
        environment.insert("HWM_ELEVATE_ARGUMENTS", subprocess.list2cmdline(helper_args))
        script = ("$ErrorActionPreference='Stop'; try { "
                  "$p=Start-Process -FilePath $env:HWM_ELEVATE_EXECUTABLE "
                  "-ArgumentList ($env:HWM_ELEVATE_ARGUMENTS+' '+$PID) "
                  "-Verb RunAs -PassThru -Wait; exit $p.ExitCode "
                  "} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }")
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        return "powershell.exe", ["-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], environment

    def _resolve_arguments(self, specifications, state, package, destination):
        values = []
        for spec in specifications:
            if isinstance(spec, str):
                values.append(spec)
            elif "data" in spec:
                value = state[spec["data"]]
                if isinstance(value, (dict, list)):
                    raise ValueError("组件程序参数只能引用简单数据值")
                values.append(str(value))
            else:
                if destination is None:
                    raise ValueError("此运行动作不能引用组件资源")
                values.append(str(self._extract_resource(
                    package.filename, spec["resource"], destination
                )))
        return values

    def _extract_resource(self, filename, member_name, destination):
        member = PurePosixPath(member_name)
        if (member.parts[:1] not in (("scripts",), ("assets",))
                or member.is_absolute() or ".." in member.parts or "\\" in member_name):
            raise ValueError("组件资源路径无效")
        destination = Path(destination).resolve()
        target = (destination / Path(*member.parts)).resolve()
        if destination not in target.parents:
            raise ValueError("组件资源路径超出临时目录")
        target.parent.mkdir(parents=True, exist_ok=True)
        package_path = self.component_directory / filename
        if package_path.is_dir():
            package_root = package_path.resolve()
            source_path = package_root.joinpath(*member.parts)
            resolved_source = source_path.resolve()
            path_parts = [package_root.joinpath(*member.parts[:i]) for i in range(1, len(member.parts) + 1)]
            if (any(part.is_symlink() or getattr(part, "is_junction", lambda: False)() for part in path_parts)
                    or package_root not in resolved_source.parents
                    or not resolved_source.is_file()
                    or resolved_source.stat().st_size > 8 * 1024 * 1024):
                raise ValueError("文件夹组件资源无效或过大")
            with resolved_source.open("rb") as source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=64 * 1024)
        else:
            with ZipFile(package_path) as archive:
                info = archive.getinfo(member.as_posix())
                if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16) or info.file_size > 8 * 1024 * 1024:
                    raise ValueError("组件资源无效或过大")
                with archive.open(info) as source, target.open("wb") as output:
                    output.write(source.read(8 * 1024 * 1024 + 1))
        return target

    def _invoke_worker(self, package, action, data_store):
        process = self._workers.get(package.id)
        if process is None or process.state() == QProcess.ProcessState.NotRunning:
            state = data_store.read()
            temp_dir = tempfile.TemporaryDirectory(prefix="hwm-component-worker-")
            args = self._resolve_arguments(
                package.runtime.get("args", []), state, package,
                Path(temp_dir.name),
            )
            program = package.runtime.get("program")
            if not program:
                temp_dir.cleanup()
                raise ValueError("组件未声明 worker 程序")
            process = self._start_process(
                package.id, program, args, QProcessEnvironment.systemEnvironment(),
                temp_dir, worker=True, data_store=data_store, package=package,
                permission="worker",
            )
            self._workers[package.id] = process
        payload = {
            "type": "invoke",
            "action": action["action"],
            "args": self._resolve_arguments(
                action.get("args", []), data_store.read(), package,
                Path(self._processes[process]["temp_dir"].name),
            ),
            "data": data_store.read(),
        }
        process.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))

    def _start_process(self, package_id, program, arguments, environment,
                       temp_dir, *, worker, data_store, package, permission, admin=False,
                       native_arguments=None, success_message=""):
        process = QProcess(self)
        process.setProgram(program)
        process.setArguments(arguments)
        if native_arguments is not None:
            process.setNativeArguments(native_arguments)
        process_environment = QProcessEnvironment(environment)
        process_environment.insert("HWM_COMPONENT_ID", package_id)
        process_environment.insert(
            "HWM_COMPONENT_DATA_DIR", str(data_store.directory)
        )
        process.setProcessEnvironment(process_environment)
        process.setWorkingDirectory(str(self.component_directory))
        state = {"buffer": bytearray(), "output": bytearray(), "temp_dir": temp_dir,
                 "worker": worker, "store": data_store, "package": package,
                 "permission": permission, "admin": admin,
                 "success_message": success_message}
        self._processes[process] = state
        process.readyReadStandardOutput.connect(
            lambda current=process: self._read_stdout(current)
        )
        process.readyReadStandardError.connect(
            lambda current=process: self._read_stderr(current)
        )
        process.errorOccurred.connect(
            lambda error, current=process: self._process_error(current, error)
        )
        process.finished.connect(
            lambda code, status, current=process:
                self._process_finished(current, code, status)
        )
        process.start()
        return process

    def _read_stderr(self, process):
        state = self._processes.get(process)
        if state is None:
            return
        remaining = _OUTPUT_LIMIT - len(state["output"])
        if remaining > 0:
            state["output"].extend(process.readAllStandardError().data()[:remaining])
        else:
            process.readAllStandardError()

    def _read_stdout(self, process):
        state = self._processes.get(process)
        if state is None:
            return
        incoming = process.readAllStandardOutput().data()
        if not state["worker"]:
            return
        buffer = state["buffer"]
        buffer.extend(incoming)
        if len(buffer) > _OUTPUT_LIMIT:
            buffer.clear()
            self.dashboard.show_message_popup("组件运行失败", "worker 输出超过大小限制")
            process.kill()
            return
        while b"\n" in buffer:
            line, _, remaining = buffer.partition(b"\n")
            state["buffer"] = bytearray(remaining)
            buffer = state["buffer"]
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            self._handle_worker_message(state, message)

    def _handle_worker_message(self, state, message):
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if kind == "message":
            title = str(message.get("title", "组件消息"))[:100]
            text = str(message.get("text", ""))[:2000]
            self.dashboard.show_message_popup(title, text)
        elif kind == "save_data":
            try:
                state["store"].write(message.get("values"))
            except (OSError, ValueError, TypeError) as error:
                self.dashboard.show_message_popup("组件数据未保存", str(error))
            else:
                for page in getattr(self.dashboard, "_page_instances", {}).values():
                    package = getattr(page, "COMPONENT_PACKAGE", None)
                    refresh = getattr(page, "refresh_component_data", None)
                    if package is not None and package.id == state["package"].id and callable(refresh):
                        refresh()
        elif kind == "open_web":
            self.dashboard.run_component_action(state["package"], {
                "type": "open_web", "target": message.get("target", "")
            }, state["store"])
        elif kind == "page":
            page_id = message.get("id")
            if isinstance(page_id, str) and page_id in {page["id"] for page in state["package"].pages}:
                try:
                    self.dashboard.open_page(state["package"].route(page_id))
                except (KeyError, ValueError):
                    pass

    def _process_error(self, process, error):
        state = self._processes.get(process)
        if state is None or error != QProcess.ProcessError.FailedToStart:
            return
        self.dashboard.show_message_popup(
            "组件程序无法启动", process.errorString()[:1000]
        )

    def _process_finished(self, process, code, _status):
        state = self._processes.pop(process, None)
        if state is None:
            return
        if state["worker"]:
            package = state["package"]
            if self._workers.get(package.id) is process:
                self._workers.pop(package.id, None)
        elif code or _status == QProcess.ExitStatus.CrashExit:
            output = bytes(state["output"])
            try:
                message = output.decode("utf-8")
            except UnicodeDecodeError:
                message = output.decode(locale.getencoding(), errors="replace")
            message = message[:2000] or (
                "进程意外结束" if _status == QProcess.ExitStatus.CrashExit
                else f"进程退出代码：{code}"
            )
            self.dashboard.show_message_popup("组件程序运行失败", message)
        elif state.get("success_message"):
            self.dashboard.show_message_popup("组件脚本运行完成", state["success_message"])
        if state["temp_dir"] is not None:
            state["temp_dir"].cleanup()
        process.deleteLater()

    def stop_component(self, package_id):
        pending = [
            (process, state) for process, state in tuple(self._processes.items())
            if state["package"].id == package_id
        ]
        self._stop_pending(pending)

    def stop_permission(self, package_id, permission):
        pending = [
            (process, state) for process, state in tuple(self._processes.items())
            if state["package"].id == package_id
            and (state["permission"] == permission or (permission == "admin" and state.get("admin")))
        ]
        self._stop_pending(pending)

    def _stop_pending(self, pending):
        for process, state in pending:
            if state["worker"] and process.state() != QProcess.ProcessState.NotRunning:
                process.write(b'{"type":"shutdown"}' + bytes([10]))
                process.closeWriteChannel()
            elif process.state() != QProcess.ProcessState.NotRunning:
                process.terminate()
        self._finish_processes(pending)

    def shutdown(self):
        pending = list(self._processes.items())
        for process, state in pending:
            if process.state() == QProcess.ProcessState.NotRunning:
                continue
            if state["worker"]:
                process.write(b'{"type":"shutdown"}' + bytes([10]))
                process.closeWriteChannel()
            else:
                process.terminate()
        self._finish_processes(pending)

    def _finish_processes(self, pending):
        deadline = time.monotonic() + 1.2
        for process, _state in pending:
            if process.state() == QProcess.ProcessState.NotRunning:
                continue
            remaining = max(0, round((deadline - time.monotonic()) * 1000))
            if not process.waitForFinished(remaining):
                process.kill()
        for process, _state in pending:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.waitForFinished(100)
