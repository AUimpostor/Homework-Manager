# Homework Manager

适用于信息化教学的简单作业显示工具 / A simple homework display tool for digital teaching

> **版本提示 / Version Notice**
> - 不推荐使用 Beta 版本，除非你希望格外参与先进构建，因为它们可能在某些部分存在缺陷。
Beta versions are not recommended unless you want to be particularly involved with advanced builds, as they may have defects in certain parts.
> - 正式版本除了基本验证外经过在相关环境中实际使用测试无误，或基于有实测版本有小型补丁。
The official version, in addition to basic verification, has been tested in actual use in the relevant environment without errors, or is based on a version that has been actually tested with minor patches.

---

# Language - 简体中文

## 概要

通过简单的方式将当天的作业显示在桌面上。你还可以在现代仪表盘中配置推送（邮件或钉钉），将每天的作业发出给同学、家长，或其他人！

## 使用须知

- 完成首次启动配置后，程序会在 `./data/` 下保存多项数据。若在首次启动配置时直接退出，则不会创建这些数据文件。
- 打开 `Homework Manager.exe`（`main.py`）会启动此程序并将本程序加入系统托盘。此后请右键单击/点击系统托盘上的此程序，访问托盘菜单。
- 请通过 `uninstall.py` 或打包好的 `Uninstall.exe` 卸载程序，而不要擅自移除文件，否则可能会有注册表残留。

## 技术说明

> **这是一个 Vibe Coding 项目，可能存在与常规开发相悖的运作逻辑和发布模式。如有不足，请指正。**
使用的人工智能模型：能工智人、DeepSeek v4.1 Flash/v4 Pro、ChatGPT 6.2 Sol/6 Luna/5.6 Terra

### 支持范围

- 本程序仅支持 Windows。程序使用 Windows 注册表、DPAPI、开始菜单快捷方式和 Windows 通知等接口，不支持 macOS/Linux。目标操作系统：Windows 10/11。
- 从源码运行需要 Python 3.10 或更新版本（并且所选依赖版本支持该 Python 版本）、包含 Tcl/Tk 的 Python，以及 `requirements.txt` 中的依赖。
- 使用发布包无需另外安装 Python。

### 技术栈

| 模块 | 技术 |
| --- | --- |
| 应用逻辑 | Python |
| 界面 | 现代仪表盘与作业浮窗使用 PySide6/Qt；其他窗口使用 Tkinter/Tcl/Tk |
| 系统托盘和图像 | pystray、Pillow |
| Windows 通知 | winotify 与 Windows 通知 API |
| Windows 可执行程序打包 | PyInstaller |

### 运行和构建

1. 安装 Python 3.10 或更新版本，并确保支持 Tcl/Tk。
2. 使用 `python -m pip install -r requirements.txt` 安装 `requirements.txt` 中列出的依赖项。
3. 用 `python main.py` 启动应用。
4. 运行 `python build.py`，以在 `./release/` 中创建可执行程序。

## 许可证

本项目采用 GNU 通用公共许可证第 3 版授权，或（由你选择）任何后续版本。详情见 `LICENSE.md`。源文件也带有 SPDX 许可证标识。第三方组件保留各自的许可；详情见 `THIRD_PARTY_NOTICES.md`。

版权归 AUimpostor <auimpostor@outlook.com> 所有。

---

# Language - English

## Description

Display the day's homework on your desktop in a simple way. You can also configure push in the modern dashboard (email or DingTalk) to send out each day's homework to classmates, parents, or others!

## Important Notes

- After completing the first-launch setup, the program saves several data files under `./data/`. If you exit directly during the first-launch setup, these data files will not be created.
- Opening `Homework Manager.exe` (`main.py`) starts this program and adds it to the system tray. After that, please right-click/click the program on the system tray to access the context menu.
- Please uninstall the program via `uninstall.py` or the packaged `Uninstall.exe`, and do not remove files on your own; otherwise, registry residue may remain.

## Technical Notes

> **This is a Vibe Coding project and may involve operational logic and release patterns that contradict conventional development practices. If there are any shortcomings, please point them out.**
AI models used: Human, DeepSeek v4.1 Flash/v4 Pro, ChatGPT 6.2 Sol/6 Luna/5.6 Terra

### Supported Scope

- This program supports Windows only. It uses Windows APIs such as the Windows registry, DPAPI, Start menu shortcuts, and Windows notifications, and does not support macOS/Linux. Target operating systems: Windows 10/11.
- Running from source requires Python 3.10 or newer (and the selected dependency versions must support that Python version), a Python installation that includes Tcl/Tk, and the dependencies in `requirements.txt`.
- The packaged release does not require a separate Python installation.

### Technology Stack

| Module | Technology |
| --- | --- |
| Application logic | Python |
| UI | The modern dashboard and homework overlay use PySide6/Qt; other windows use Tkinter/Tcl/Tk |
| System tray and images | pystray, Pillow |
| Windows notifications | winotify and the Windows notification API |
| Windows executable packaging | PyInstaller |

### Run and Build

1. Install Python 3.10 or newer, and ensure Tcl/Tk support.
2. Install the dependencies listed in `requirements.txt` with `python -m pip install -r requirements.txt`.
3. Start the application with `python main.py`.
4. Run `python build.py` to create an executable in `./release/`.

## License

This project is licensed under the GNU General Public License, version 3, or (at your option) any later version. See `LICENSE.md` for details. The source files also carry SPDX license identifiers. Third-party components retain their own licenses; see `THIRD_PARTY_NOTICES.md` for details.

Copyright is attributed to AUimpostor <auimpostor@outlook.com>.
