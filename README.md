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

通过简单的方式将当天的作业显示在桌面上。你还可以在仪表盘中配置推送（邮件或钉钉），将每天的作业发出给同学、家长，或其他人！

## 使用须知

- 完成首次启动配置后，程序会在 `./data/` 下保存多项数据。若在首次启动配置时直接退出，则不会创建这些数据文件。
- 打开 `Homework Manager.exe`（`main.py`）会启动此程序并将本程序加入系统托盘。此后请右键单击/点击系统托盘上的此程序，访问程序的 GUI。
- 请通过 `uninstall.py` 或打包好的 `Uninstall.exe` 卸载程序，也可以通过 Windows 设置 - 应用卸载程序；请不要擅自移除文件，否则可能会有注册表残留。

## 技术说明

> **这是一个 Vibe Coding 项目，可能存在与常规开发相悖的运作逻辑和发布模式。如有不足，请指正。**
使用的人工智能模型：能工智人、DeepSeek v4.1 Flash/v4 Pro、ChatGPT 6.3 Astra/6.2 Sol/6.1 Terra/6 Luna/5.6 Terra

### 支持范围

- 程序目标操作系统：Windows 10/11。
- 从源码运行需要 Python 3.10 或更新版本（并且所选依赖版本支持该 Python 版本）、包含 Tcl/Tk 的 Python，以及 `requirements.txt` 中的依赖。
- 使用发布包无需另外安装 Python。

### 技术栈

| 模块 | 技术 |
| --- | --- |
| 应用逻辑 | Python |
| 界面 | 仪表盘、作业浮窗：PySide6/Qt；仪表盘初始化、预览作业：Tkinter/Tcl/Tk |
| 系统托盘和图像 | pystray、Pillow |
| Windows 通知 | winotify 与 Windows 通知 API |
| Windows 可执行程序打包 | PyInstaller |

### 运行和构建

1. 安装 Python 3.10 或更新版本，并确保支持 Tcl/Tk。
2. 使用 `python -m pip install -r requirements.txt` 安装 `requirements.txt` 中列出的依赖项。
3. 用 `python main.py` 启动应用。
4. 运行 `python build.py`，以在 `./release/` 中创建可执行程序。

### Fork 与重新发布

Fork、修改后独立发布或以自己的项目身份分发前，请先在 `appInfo.py` 中按需更新以下信息

- `APP_NAME` 为应用名称，`APP_PUBLISHER` 为发布者名称
- `APP_ID` 为 Windows 应用标识，独立发布时应使用唯一值。修改后 Windows 可能将其识别为独立应用，原有通知和卸载注册信息可能需要单独清理
- `APP_URL` 应指向自己的 GitHub 仓库主页，`UPSTREAM_URL` 指向主分支的 GitHub 仓库主页
- `APP_VERSION` 应与发布标签保持一致
- `UPSTREAM_BASE_VERSION` 记录衍生版本基于的主分支版本，`UPSTREAM_COMPATIBLE_VERSION` 记录声明兼容的主分支版本，可留空

更新页面检查 `UPSTREAM_URL` 对应仓库的发布版本，并与 `UPSTREAM_BASE_VERSION` 比较。该字段为空时使用 `APP_VERSION` 比较，兼容版本字段仅用于展示

发布前还请检查邮件模板、文件名等处的项目名称和链接，并保留原项目的版权及 GPL 许可声明

## 许可证

本项目采用 GNU 通用公共许可证第 3 版授权，或（由你选择）任何后续版本。详情见 `LICENSE.md`。第三方组件保留各自的许可；详情见 `THIRD_PARTY_NOTICES.md`。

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
AI models used: Human, DeepSeek v4.1 Flash/v4 Pro, ChatGPT 6.3 Astra/6.2 Sol/6.1 Terra/6 Luna/5.6 Terra

### Supported Scope

- Target operating systems: Windows 10/11.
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

### Forking and Publishing

Before publishing a modified fork or distributing under your own project identity, update the relevant values in `appInfo.py`

- Set `APP_NAME` to the application name and `APP_PUBLISHER` to the publisher name
- Use a unique `APP_ID` for an independent release. Windows may recognize it as a separate application, and old notification and uninstall registrations may require separate cleanup
- Set `APP_URL` to your GitHub repository homepage and `UPSTREAM_URL` to the upstream GitHub repository homepage
- Keep `APP_VERSION` consistent with the release tag
- Use `UPSTREAM_BASE_VERSION` for the upstream version on which the fork is based and `UPSTREAM_COMPATIBLE_VERSION` for the upstream version it claims to support. Both may be left empty

The update page checks releases from `UPSTREAM_URL` against `UPSTREAM_BASE_VERSION`. If that field is empty, it compares against `APP_VERSION`. The compatible version is displayed as information only

Before publishing, also review names and links in email templates and filenames, and retain the original copyright and GPL license notices

## License

This project is licensed under the GNU General Public License, version 3, or (at your option) any later version. See `LICENSE.md` for details. Third-party components retain their own licenses; see `THIRD_PARTY_NOTICES.md` for details.

Copyright is attributed to AUimpostor <auimpostor@outlook.com>.
