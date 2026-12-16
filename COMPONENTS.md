# 第三方组件包

组件可以是 ZIP 文件，也可以是展开的文件夹，两者都放在应用目录下的 `components` 文件夹。组件包根目录使用 `pack.json`，定义内容放在 `components/` 下，脚本和附加文件放在根目录的 `scripts/` 或 `assets/` 下。文件夹组件不能包含符号链接。旧格式不再受支持。

`pack.json` 必须包含 `id` 和 `name`，还可包含 `description`、`details`、`icon`、`version`、`author`、`permissions`、`website`、`tray_items`、`startup_items` 和 `shutdown_items`。`details` 会显示在组件详细信息中。

## 随 Homework Manager 启动和退出运行

在 ZIP 或文件夹组件的 `pack.json` 中按需声明两个列表。每个列表最多 16 项，每项必须包含组内唯一的 `id`、显示名称 `name` 和普通的 `run` 动作，不支持 `default_enabled`。示例需要在包内提供两个脚本。

```json
{
  "id": "sync_demo",
  "name": "同步示例",
  "permissions": ["powershell", "cmd", "admin"],
  "startup_items": [
    {"id": "prepare", "name": "准备同步目录",
     "run": {"type": "powershell", "script": "scripts/prepare.ps1", "admin": true}}
  ],
  "shutdown_items": [
    {"id": "save", "name": "保存同步记录",
     "run": {"type": "cmd", "script": "scripts/save.cmd"}}
  ]
}
```

启用时可逐项授权，默认全部拒绝。未授权也可以启用组件。用户可以在「组件详细信息 → 管理权限」中单独调整启动项、退出项和外部权限。执行时必须同时具备该项授权及对应操作权限。可执行程序、CMD 和 PowerShell 可声明 `admin: true`，还需要声明并获得 `admin` 权限及通过 Windows 的提权确认。拒绝提权不会降级运行。

- 手动启动和随 Windows 启动都会触发启动项。重复打开程序、打开或关闭仪表盘、启用组件均不触发。新授权的启动项从下一次启动生效。
- 托盘退出和仪表盘退出都按当时的授权执行退出项。重启时先执行退出项，再在新进程中执行启动项。强制结束、崩溃或系统强制关机时无法保证执行。
- 每个阶段按声明顺序派发，动作可并行完成。退出时各项最多等待 5 秒，整个阶段最多等待 10 秒，系统确认也计入等待时间。请避免让退出动作依赖交互。
- 后台宿主不会打开仪表盘。组件停用、删除或撤权时会清理相关后台进程。运行结果记录在 `data/logs/component_runtime.log`，不记录参数和脚本输出。

## 系统托盘选项

组件可在 `pack.json` 中通过 `tray_items` 声明最多 16 个系统托盘选项：

```json
{
  "id": "example",
  "name": "示例组件",
  "permissions": ["open_web"],
  "tray_items": [
    {
      "id": "open_site",
      "name": "打开网站",
      "run": {"type": "open_web", "target": "https://example.com"},
      "default_enabled": true
    }
  ]
}
```

每项必须包含组件内唯一的 `id`、最长 80 个字符的显示名 `name`、动作 `run` 和布尔值 `default_enabled`。ID 使用小写字母开头，只能包含小写字母、数字和下划线，最长 32 个字符。`default_enabled` 决定用户首次看到该选项时是否显示，用户可以在设置中的托盘菜单编辑器更改显示状态和顺序。

首次启用此类组件时，用户可分别授权每个托盘选项；拒绝不影响组件启用和其他权限。之后可在组件详细信息的“管理权限”中更改选择。托盘选项授权独立于其他权限，执行托盘动作时只检查该选项的授权；`run` 仍须在清单中声明对应权限。停用、删除组件或撤销对应授权后，托盘选项会移除。点击选项会打开或唤醒仪表盘，由仪表盘执行动作；仪表盘关闭时，组件运行的进程也会按正常流程结束。

`components/data.json` 是数据键与默认值组成的对象，`components/pages/` 下的 JSON 页面包含 `title`、可选的 `description` 和 `entries`，不包含 `version`。`components/home_cards/` 下每个 JSON 文件定义一个首页卡片，使用 `page` 指定目标，可选 `title` 和 `description`。页面地址为 `组件ID:页面位置`，例如 `demo:settings/general` 对应 `components/pages/settings/general.json`，也可以使用 `hwm:app/about` 打开内置关于页面。

卡片列表可用 `data` 提供静态记录，或用 `data_key` 引用 `components/data.json` 中声明的列表默认值。两者不能同时指定，列表最多 64 条记录，每条记录是简单字段组成的对象。`schema.item` 指定 `title` 和可选的 `subtitle` 字段，`schema.key` 指定稳定标识字段。`schema.icon` 可设为图标字符，也可设为 `{"field":"enabled","enabled":"启用图标","disabled":"禁用图标"}`，字段值为 `false` 时使用禁用图标。

绑定数据键后，可用 `schema.reorder: true` 启用拖动排序并自动保存。`schema.expandable.actions` 提供卡片展开后的按钮，支持普通按钮的 `open_page`、`open_popup`、`run`、`save_data` 和 `close_popup`，也支持 `{"label":"切换状态","action":"toggle_field","field":"enabled"}` 和 `{"label":"删除","action":"delete_record"}`，这两个数据动作会立即保存。`toggle_field` 操作的字段必须是布尔值。`schema.add_entry: true` 显示添加入口，`add_title` 设置标题，`add_action` 指定普通按钮动作，例如打开组件浮窗。外部运行动作仍需声明对应权限。完整示例见 `components/components_example/components/pages/cards.json`。

浮窗按钮可以使用 `action: "add_record"` 向 `data_key` 指定的列表追加记录。`record` 将卡片字段映射到 `{"data":"数据键"}`（优先读取当前浮窗控件值）、`{"value":"固定值"}` 或 `{"uuid":true}`（生成唯一标识）。添加时会校验列表和字段，保存成功后刷新列表并关闭浮窗，列表最多 64 条。完整示例见 `components/components_example/components/popups/add_card.json`。

卡片按钮的 `label`、`tool_tip`、`enabled` 和 `visible` 可以根据记录字段动态决定，例如 `"label":{"field":"enabled","then":"禁用","else":"启用"}`。未指定 `equals` 时按字段的真假判断，也可以指定 `"equals":"指定值"`；`label` 和 `tool_tip` 的结果须为文本，`enabled` 和 `visible` 的结果须为布尔值。按钮支持 `menu_only: true`，只在右键菜单显示。图标可以用 `{"glyph_field":"icon"}` 从每条记录读取。`selection: "first"` 默认选择第一条记录。

`schema.on_select` 和 `schema.on_reorder` 可声明与普通按钮相同的动作，分别在选择变化和排序保存成功后调用；排序回调须同时启用 `reorder`。卡片按钮和这些回调的 `run.args` 除普通参数外，支持 `{"record":"字段名"}`、`{"event":"index"}` 和 `{"event":"order"}`，分别传入当前记录字段、索引和排序后的原索引数组（JSON 文本）。排序事件没有当前记录，选择和卡片按钮没有排序数组。参数作为独立参数传递，运行动作继续执行原有权限检查。worker 使用 `save_data` 写入后，已打开的组件列表会刷新，正在编辑的输入框保持当前内容。动态按钮示例见 `components/components_example/components/pages/cards.json`。

`components/popups/` 放置顶层浮窗定义，格式与页面相同。按钮使用 `{"label":"打开","open_popup":"demo:settings/general"}` 打开本组件的 `components/popups/settings/general.json`。浮窗可以使用组件数据输入控件及 `save_data` 动作，`{"label":"关闭","action":"close_popup"}` 返回上一级浮窗或关闭当前浮窗。页面跳转使用 `open_page`，目标组件未启用时会显示提示。

## 权限

清单通过 `permissions` 声明能力。每项权限都可在组件详细信息的“管理权限”中单独开关。ZIP 授权绑定 SHA-256 指纹，修改 ZIP 后须重新授权。文件夹授权绑定其在组件目录中的位置，编辑文件后仍保留授权，移动到其他位置则须重新授权。

| 权限 | 能力 |
| --- | --- |
| `open_web` | 打开 HTTP 或 HTTPS 网页 |
| `open_location` | 在文件资源管理器打开目录或选中文件 |
| `open_file` | 使用默认应用打开文件，或运行应用程序并传递参数 |
| `cmd` | 运行包内 `scripts/*.cmd` 脚本 |
| `powershell` | 运行包内 `scripts/*.ps1` 脚本 |
| `admin` | 允许使用管理员权限运行应用程序或包内脚本 |
| `worker` | 启动组件常驻进程，并通过 JSON 行消息交互 |

管理员动作还需要分别声明并授权其对应的 `open_file`、`cmd` 或 `powershell` 权限，并通过 Windows 管理员确认。权限确认是用户知情机制，不是操作系统沙箱。不要安装来源不明的组件包。

未授权外部权限时，组件仍可启用并显示其界面与数据；只有使用对应外部能力的按钮动作会被拦截。权限可在组件详细信息中的“管理权限”单独授予或撤销。

## 按钮动作

页面的 `actions.buttons` 每个按钮只能声明一种动作

按钮可使用 `"style": "primary"` 声明主题深蓝色的主要按钮，使用 `"style": "secondary"` 声明灰色的次要按钮；省略 `style` 时默认为次要按钮。页面和顶层浮窗均适用，例如：

```json
{"label":"保存","style":"primary","action":"save_data"}
```

```json
{"label":"打开项目网站","run":{"type":"open_web","target":"https://example.com"}}
```

```json
{"label":"启动程序","run":{"type":"open_file","target":"C:/Windows/System32/notepad.exe","args":[{"data":"note"}]}}
```

```json
{"label":"打开目录","run":{"type":"open_location","target":"C:/Example"}}
{"label":"选中文件","run":{"type":"open_location","target":"C:/Example/report.txt","select":true}}
{"label":"以管理员身份运行","run":{"type":"open_file","target":"C:/Example/tool.exe","admin":true}}
```

`admin` 默认为 `false`，可用于应用程序、CMD 和 PowerShell 脚本动作。仅应用程序支持传入参数；CMD 和 PowerShell 必须使用各自的脚本动作，不能通过文件动作打开脚本或快捷方式。

CMD 和 PowerShell 动作可选填 `success_message`，脚本以退出代码 0 正常结束后，仪表盘会用顶层浮窗显示该提示；脚本失败时不会显示完成提示。

参数数组中的字符串按原样传入，`{"data":"键名"}` 会读取组件数据中的标量并作为一个独立参数传入。参数不会拼接成 shell 命令。

CMD 和 PowerShell 只从组件 ZIP 的 `scripts/` 目录提取脚本运行。PowerShell 脚本参数按独立参数传入。CMD 的参数以 UTF-8 JSON 文件形式传递，脚本通过环境变量 `HWM_COMPONENT_ARGS_FILE` 读取该文件。两种脚本都能读取 `HWM_COMPONENT_ID` 与 `HWM_COMPONENT_DATA_DIR` 环境变量。

运行 PowerShell 脚本时仅对当前进程使用 `-ExecutionPolicy Bypass`，不修改系统执行策略；由组策略强制的限制仍可能阻止运行。

```json
{"label":"运行脚本","run":{"type":"powershell","script":"scripts/report.ps1","args":[{"data":"note"}]}}
```

## 常驻 worker

`components/runtime.json` 指定 worker 程序；程序可使用系统解释器，脚本资源通过参数引用，权限在 `pack.json` 中声明

```json
{
  "program":"python.exe",
  "args":[{"resource":"scripts/worker.py"}]
}
```

按钮调用 worker 时使用 `run.type = "worker"` 和 `run.action` 指定的动作名称。HWM 通过标准输入发送一行 JSON

```json
{"type":"invoke","action":"refresh","args":[],"data":{"note":"示例"}}
```

Worker 逐行向标准输出返回 JSON 对象，可用的消息类型如下

```json
{"type":"message","title":"完成","text":"任务已完成"}
{"type":"save_data","values":{"note":"更新后的内容"}}
{"type":"open_web","target":"https://example.com"}
{"type":"page","id":"demo:home"}
{"type":"completed","request_id":"原样返回本次调用的 request_id","success":true}
```

`save_data` 只写入该组件清单声明的数据键，`open_web` 需要 `open_web` 权限，`page` 只能切换到当前组件自己的页面。每行必须是 UTF-8 JSON，单行上限 64 KiB。

自动运行的 `invoke` 消息额外包含 `request_id`。完成数据写入后，worker 应逐次返回同一标识的 `completed`，失败时将 `success` 设为 `false`。退出动作没有回执时会等待至超时。后台没有连接仪表盘时，worker 可以保存组件数据，交互消息不会唤起界面。

同一会话的后台宿主和仪表盘复用已运行的自动运行组件 worker。关闭仪表盘时只清理仪表盘持有的进程，后台宿主持有的 worker 可以继续处理退出动作。组件停用、删除或所属宿主关闭时，HWM 会向 worker 发送 `{"type":"shutdown"}`，关闭标准输入并等待最多 1.2 秒，然后结束仍在运行的进程。普通外部程序和脚本进程也由 HWM 跟踪和清理。修改文件夹组件后，重新打开仪表盘以重新读取页面定义；运行时脚本和资源按调用时从磁盘读取。
