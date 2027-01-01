# Homework Manager

在 Windows 桌面上管理、展示和分享作业 / Manage, display and share homework on Windows

> **版本提示 / Version Notice**
> - 日常教学推荐使用正式版。正式版经过实际环境测试，或仅在实测版本上做了小幅修补。<br>
>   For classroom use, choose a stable release. These builds have been tested in practice or contain minor fixes to a tested build.
> - Beta 版适合希望提前体验新功能并反馈问题的用户，部分功能可能不稳定。<br>
>   Beta releases let you try new features and report issues. Some features may be unstable.

---

# Language - 简体中文

## 功能特性

- **作业管理**：在仪表盘中按科目编辑作业，按每周时段或指定日期时间安排作业的显示时间。
- **桌面展示**：预览作业，在作业浮窗或全屏桌面中查看作业；全屏桌面还支持应用和文件夹磁贴。
- **作业推送**：通过邮件、钉钉群或 QQ 群推送作业，支持手动发送或按星期和时间定时发送。
- **档案与扩展**：备份和交换作业档案，通过组件添加页面、主页卡片和托盘选项。

## 快速开始

1. 在 Windows 10 或 11 上运行发布包中的 `Homework Manager.exe`，按提示完成首次设置。学校和班级可留空，之后可在设置中补填。发布包无需另装 Python。
2. 右键单击系统托盘中的应用图标，打开仪表盘。单击图标的操作可在设置中调整。
3. 按科目添加作业并预览。需要定时显示时，为作业设置生效时段。

## 组件与扩展

将外部组件 ZIP 包或解压后的组件文件夹放入应用目录下的 `components/`，确保 `pack.json` 位于包的根目录。只安装来源可信的组件。

启用组件时可以暂不授权。需要运行外部程序或添加托盘选项、启动项、退出项时，可在“组件详细信息 → 管理权限”中逐项调整。修改文件夹组件的页面定义后，重新打开仪表盘即可加载；ZIP 包修改后需要重新授权。开发示例和权限规则见[外部组件文档](./COMPONENTS.md)。

## 使用须知

- 完成首次启动配置后，程序会在 `./data/` 下保存多项数据。若在首次启动配置时直接退出，则不会创建这些数据文件。
- 请通过 `uninstall.py` 或打包好的 `Uninstall.exe` 卸载程序，也可以通过 Windows 设置 - 应用卸载程序；请不要擅自移除文件，否则可能会有注册表残留。

## 技术说明

> **这是一个 Vibe Coding 项目，可能存在与常规开发相悖的运作逻辑和发布模式。如有不足，请指正。**

### 支持范围

- 程序目标操作系统：Windows 10/11。
- 从源码运行主程序需要 Python 3.10 或更新版本，以及 `requirements.txt` 中与该 Python 版本兼容的依赖。仅运行独立卸载脚本或构建完整发布包时需要 Tcl/Tk。
- 使用发布包无需另外安装 Python。

### 技术栈

| 模块 | 技术 |
| --- | --- |
| 应用逻辑 | Python |
| 界面 | PySide6（Qt）；卸载器独立使用 Tkinter |
| UAF PDF 导入与导出 | pypdf |
| 系统托盘和图像 | pystray、Pillow |
| Windows 通知 | winotify 与 Windows 通知 API |
| Windows 可执行程序打包 | PyInstaller |

### 运行和构建

1. 安装 Python 3.10 或更新版本。
2. 使用 `python -m pip install -r requirements.txt` 安装 `requirements.txt` 中列出的依赖项。
3. 用 `python main.py` 启动应用。
4. 如需构建发布包，请确保 Python 支持 Tcl/Tk（用于独立卸载器），然后运行 `python build.py`。默认输出目录为 `./release/`，构建前会清空该目录。

新开仪表盘时，已运行的全屏桌面或作业浮窗进程会先显示等待画面。两者均未就绪时，由仪表盘自行显示。等待画面从中心缩放淡入，主窗口完成首次绘制后，等待画面渐隐。

### Fork 与重新发布

Fork、修改后独立发布或以自己的项目身份分发前，请先在 `appInfo.py` 中按需更新以下信息

- `IS_BRANCH`：是否是分支版本，应设为 `True`
- `APP_NAME`：应用名称
- `APP_PUBLISHER`：为发布者名称，分支发布者应填写自己的名称
- `APP_ID`：Windows 应用标识，独立发布时应使用唯一值；修改后 Windows 可能将其识别为独立应用，原有通知和卸载注册信息可能需要单独清理
- `APP_URL`：主分支的 GitHub 仓库主页；不要更改！
- `UPSTREAM_URL`：分支的 GitHub 仓库主页
- `APP_VERSION`：当前应用版本，分支可使用自己的版本编号，注意要和分支发布时的标签保持一致
- `UPSTREAM_BASE_VERSION`：基于的主分支的哪一个版本
- `UPSTREAM_COMPATIBLE_VERSION`：兼容的主分支版本，可留空

请注意：保留原项目的版权及 GPL 许可声明。

## 许可证

本项目采用 [GNU 通用公共许可证第 3 版](./LICENSE.md)或（由你选择）任何后续版本。第三方组件保留各自的许可，详情见[第三方许可声明](./THIRD_PARTY_NOTICES.md)。

版权归 AUimpostor <auimpostor@outlook.com> 所有。

---

# Language - English

## Features

- **Assignments**: Edit homework by subject in the dashboard. Set a weekly schedule or choose specific start and end dates and times.
- **Desktop display**: Preview assignments and view homework in a floating window or a full-screen desktop with application and folder tiles.
- **Delivery**: Send homework by email or to DingTalk and QQ groups. Send manually or schedule delivery by weekday and time.
- **Archives and extensions**: Back up and share assignments. Add pages, home cards and tray menu items through components.

## Quick Start

1. On Windows 10 or 11, run `Homework Manager.exe` from the release package and follow the setup prompts. You can leave school and class blank and fill them in later in Settings. You do not need to install Python separately.
2. Right-click the system tray icon to open the dashboard from the menu. You can customize the left-click action in settings.
3. Add assignments by subject and preview them. Set a schedule if you want to limit when an assignment appears.

## Components and Extensions

Place a third-party ZIP package or unpacked component folder in the application's `components/` directory. Make sure `pack.json` is at the root of the package. Only install components from sources you trust.

You can enable a component without granting permissions. To allow external programs, tray menu items, startup actions or shutdown actions, open **Component Details → Manage Permissions**. Reopen the dashboard to load changes to a folder component's page definitions; a modified ZIP package must be authorized again. See the [component guide](./COMPONENTS.md) (in Chinese) for examples and permission rules.

## Important Notes

- After completing the first-launch setup, the program saves several data files under `./data/`. If you exit directly during the first-launch setup, these data files will not be created.
- Uninstall via **Windows Settings → Apps**, the packaged `Uninstall.exe` or `uninstall.py`. Deleting files manually may leave registry entries behind.

## Technical Notes

> **This is a Vibe Coding project and may involve operational logic and release patterns that contradict conventional development practices. If there are any shortcomings, please point them out.**

### Supported Scope

- Target operating systems: Windows 10/11.
- Running the main application from source requires Python 3.10 or newer and compatible versions of the dependencies in `requirements.txt`. Tcl/Tk is only required to run the standalone uninstall script or build the full release.
- The packaged release does not require a separate Python installation.

### Technology Stack

| Module | Technology |
| --- | --- |
| Application logic | Python |
| UI | The dashboard, splash screen, floating homework window, preview and full-screen desktop use PySide6 (Qt). Only the standalone uninstaller uses Tkinter. |
| UAF PDF import and export | pypdf |
| System tray and images | pystray, Pillow |
| Windows notifications | winotify and the Windows notification API |
| Windows executable packaging | PyInstaller |

### Run and Build

1. Install Python 3.10 or newer.
2. Install the dependencies listed in `requirements.txt` with `python -m pip install -r requirements.txt`.
3. Start the application with `python main.py`.
4. To build a release, make sure your Python installation includes Tcl/Tk for the standalone uninstaller, then run `python build.py`. The script clears the output directory (default `./release/`) before building.

When you open a new dashboard, the running full-screen desktop or floating homework window process displays the splash screen. If neither is ready, the dashboard displays it directly. The splash screen scales up from the center as it fades in, then fades out once the main window has rendered its first frame.

### Forking and Publishing

Before forking, publishing modifications independently, or distributing under your own project identity, update the relevant values in `appInfo.py`

- `IS_BRANCH`: Whether this is a fork. Set to `True` for a fork
- `APP_NAME`: Application name
- `APP_PUBLISHER`: Publisher name. Fork publishers should enter their own name
- `APP_ID`: Windows application identifier. Use a unique value for an independent release. Windows may recognize it as a separate application, and old notification and uninstall registrations may require separate cleanup
- `APP_URL`: Main branch GitHub repository homepage. Keep its original value
- `UPSTREAM_URL`: Your fork's GitHub repository homepage
- `APP_VERSION`: Current application version. A fork may use its own version numbering, which should match its release tag
- `UPSTREAM_BASE_VERSION`: Main branch version on which your fork is based
- `UPSTREAM_COMPATIBLE_VERSION`: Compatible main branch version. May be left empty

Please retain the original project's copyright and GPL license notices.

## License

This project is licensed under the [GNU General Public License, version 3](./LICENSE.md), or (at your option) any later version. Third-party components retain their own licenses. See the [third-party notices](./THIRD_PARTY_NOTICES.md) for details.

Copyright is attributed to AUimpostor <auimpostor@outlook.com>.
