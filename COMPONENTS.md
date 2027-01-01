# 外部组件包

## 从示例开始

1. 在仪表盘的组件管理页启用[组件开发示例](components/components_example/pack.json)，首次试用可以拒绝所有外部权限
2. 从首页卡片进入“数据设置”，修改备注、选择自习时间并保存，再从示例首页打开浮窗，检查备注是否同步
3. 从示例首页打开“全屏浮窗示例”，查看全屏遮罩、自定义面板尺寸、同尺寸翻页和不同尺寸叠层滑入动画
4. 在“卡片列表示例”中添加、拖动或删除卡片，重新打开页面检查顺序
5. 若要试用自动运行，确保系统 PATH 中有可用的 Python 3 解释器 `python.exe`，在“组件详细信息 → 管理权限”中授权 `worker`、“记录应用启动时间”和“记录应用退出时间”，从托盘正常退出并重新启动应用，在“Worker 示例 → 查看最近记录”中核对时间

## 目录和清单

应用扫描 `components/` 下的 ZIP 文件和直接包含 `pack.json` 的一级子文件夹。两者使用同一套校验规则。以下路径均相对于包根目录，只有 `pack.json` 必需

```text
pack.json                    组件清单
components/
  data.json                  私有数据默认值与打包目录说明
  runtime.json               worker 启动配置
  pages/home.json            页面
  popups/example.json        仪表盘顶层浮窗
  home_cards/0.json          仪表盘首页入口
scripts/worker.py            脚本
assets/example.txt           附加资源
assets/icon/example_icon.svg 组件图标
```

- 打包时直接压缩包根目录中的内容，避免多套一层文件夹。同一 ID 只保留一份，ZIP 和开发文件夹并存会使两者都报重复错误
- 文件和目录条目合计最多 256 个，包总大小最多 8 MiB，ZIP 压缩前后分别检查。包内路径使用 `/`，不得使用绝对路径、`..` 或符号链接
- 定义文件使用 UTF-8 JSON，每份最多 256 KiB，不能有重复键。页面、浮窗和首页卡片目录只放 `.json` 文件，页面和浮窗各最多 16 个
- 组件 ID、数据键和各组动作 ID 须匹配 `[a-z][a-z0-9_]{0,31}`，组件 ID 不能使用内置组件 ID `hwm` 或旧版保留 ID `hwm_settings`、`hwm_app`、`hwm_assignment`、`hwm_push`、`hwm_preview`、`hwm_desktop`、`hwm_data`。页面和浮窗路径的每段须匹配 `[a-z][a-z0-9_]*`

`pack.json` 必须包含 `id` 和 `name`，还可包含 `description`、`details`、`icon`、`version`、`author`、`permissions`、`website`、`tray_items`、`startup_items` 和 `shutdown_items`。`details` 会显示在组件详细信息中。

组件清单的 `icon`、托盘选项的 `tray_items[].icon`、卡片列表的 `schema.icon` 和 `schema.add_icon` 使用以下三种字符串：

| 写法 | 含义 |
| --- | --- |
| `"E713"` | Segoe MDL2 Assets 的四位十六进制编码，接受 E000 至 F8FF，大小写均可 |
| `"example_icon.svg"` | 当前组件的 `assets/icon/example_icon.svg` |
| `"hwm:icon-line.svg"` | ID 为 `hwm` 的组件的 `assets/icon/icon-line.svg` |

SVG 和 ICO 共用上述规则。只写文件名，不允许路径、子目录或目录穿越。ZIP 包和文件夹组件均按清单 ID 查找，组件无需启用即可提供图标。目标组件或文件缺失时显示占位图标。迁移时把文件移入 `assets/icon/`，将 `{"file":"assets/example_icon.svg"}` 改为 `"example_icon.svg"`，将原始字形字符、`"\uE713"` 或 `{"glyph":"\uE713"}` 改为 `"E713"`。旧写法会导致组件校验失败。

图标文件只支持静态 SVG 与 ICO，SVG 不超过 256 KiB，ICO 不超过 1 MiB。SVG 图标须为 UTF-8 文本，不能包含脚本、事件属性、外部链接、`url(`、`<style>`、`<use>`、`<image>`、`<foreignObject>`、`<iframe>`、`<object>`、`<embed>` 等标签，在界面中按当前主题颜色统一着色；ICO 图标保留原始颜色。

图标按控件尺寸居中并保持宽高比。SVG 的画布空白也占用图标区域，绘制内容周围留白过多会使图标看起来偏小。ICO 可以包含多个分辨率，界面会选择适合显示尺寸的图像。

## 页面、浮窗和首页卡片

### 仪表盘内置包

以下约定仅适用于随程序分发的 [hwm](built-in_component/hwm/) 包，外部组件不能指定 Python 控制器或绑定

- [首页](built-in_component/hwm/components/pages/home.json) 的 `heading`、`search` 和 `cards` 按声明顺序布局，`gap` 以行高为单位，`unlock` 定义凭据库解锁卡片，`menu` 定义退出菜单
- 每个页面组有一张 [首页卡片](built-in_component/hwm/components/home_cards/)，`page` 指定默认路由，`title` 同时用于侧栏分组，`controller` 引用 `dashboard.pages` 下的模块和页面类。动态分类可提供 `search_title` 作为页面加载前的搜索入口
- 作业预览和桌面卡片通过 `component` 直接打开对应窗口，取值分别为 `assignment_preview` 和 `desktop`
- [信息](built-in_component/hwm/components/pages/settings/custom_info.json) 在 `entries` 同级声明 `"category": {"display_name": "信息", "glyph": "E77B", "index": 3}`，分别指定名称、四位 MDL2 图标编码和组内位置。位置从 0 开始连续排列，`content` 可提供分类说明。分类 ID 默认取文件名去掉扩展名，也可用 `id` 保留已有标识。路由始终按路径生成，例如 `hwm:settings/custom_info`
- 内置分类按需渲染。页面模块可用 `_bindings_<分类ID>` 提供数据及动作，`_ready_<分类ID>` 连接渲染后的控件，复杂动态布局可用 `_render_<分类ID>` 处理。普通页面只需声明条目，未声明 `category` 的页脚和片段不会单独注册
- 条目的 `visible_when` 和 `enabled_when` 分别控制显隐和可用性。通过 `key` 或 `id` 引用同页开关或下拉框，`equals` 默认为 `true`。例如 `"visible_when": {"key": "dashboard_accent", "equals": "custom"}` 和 `"enabled_when": {"id": "schedule_enabled"}`
- 列表元素可用 `"$if": "is_branch"` 在加载模板时按绑定值决定是否创建，例如更新页的分支版本标题。该条件只在构建时求值，不监听控件变化

### 外部组件

页面和浮窗都包含 `title`、可选的 `description` 和 `entries`，版本号只写在清单中。地址由组件 ID、冒号和去掉扩展名的相对路径组成

- `open_page` 可打开本组件页面、其他已启用组件的页面或内置页面，例如 `hwm:app/about`
- `open_popup` 只能打开本组件浮窗，例如 `components_example:example/help` 对应 [popups/example/help.json](components/components_example/components/popups/example/help.json)。使用 `action: "close_popup"` 返回上一级或关闭浮窗
- 浮窗可选填布尔值 `fullscreen`（默认 `false`），设为 `true` 时覆盖整个屏幕显示顶层遮罩；可选填 1 至 10000 的整数 `width` 和 `height` 指定面板尺寸，省略时使用屏幕的大部分区域。嵌套浮窗省略这些字段时沿用当前浮窗的显示方式和尺寸；在全屏浮窗中打开尺寸不同的浮窗时会叠一层新的全屏浮窗从屏幕右侧滑入，完整示例见 [fullscreen/small.json](components/components_example/components/popups/fullscreen/small.json)
- [首页卡片](components/components_example/components/home_cards/0.json)的 `page` 必须指向本组件页面，同一页面只能绑定一张首页卡片。省略 `title` 或 `description` 时沿用页面对应字段。首页卡片使用组件清单中的 `icon`

每个 `entries` 或 `children` 数组最多 64 项。外部组件可使用以下条目

| `type` | 字段和用途 |
| --- | --- |
| `title` | 顶层标题，必填 `label`，可选 `note` 和 `children` |
| `text` | 正文写在 `text` 中 |
| `item` | 输入控件，必填 `label`、`control_type`、`data_key`，可选 `note` |
| `list` | [卡片列表](#卡片列表)，用 `schema` 描述记录与操作 |
| `actions` | 顶层按钮组，`buttons` 包含 1 至 8 个[按钮](#按钮动作)，浮窗中可选填布尔值 `footer` |

## 数据和输入控件

`components/data.json` 只接受两个可选对象 `data` 和 `description`，旧版平铺的数据键须移入 `data`

```json
{
  "data": {"study_time": "18:30", "enabled": true},
  "description": {
    ".": "组件设置",
    "profiles/users": "用户档案",
    "templates": ""
  }
}
```

[data.json](components/components_example/components/data.json)  的 `data` 最多声明 256 个键，默认值可以是字符串、有限数值、布尔值或列表。字符串默认值最多 8000 个 UTF-8 字节。保存结果位于 `data/custom/<组件ID>/state.json`，文件上限 256 KiB。已保存的值优先于默认值，新增键自动使用默认值

`description` 同时声明自动和手动备份的目录范围及说明

- 省略 `description` 时完整打包组件数据，空对象 `{}` 表示不打包该组件的数据
- 键为相对于 `data/custom/<组件ID>/` 的目录路径，使用 `/` 分隔，递归包含子目录，禁止绝对路径、目录穿越、符号链接和重复目录
- 特殊键 `.` 只包含根目录直属文件，包括 `state.json`，声明其他目录时不会自动包含该文件
- 值为说明文本，无说明时填写空字符串
- TAR 根目录的 `directories.json` 按组件 ID 保存实际打包的目录及说明，导入和导出时可在外层全选或取消全选该组件，也可在“数据信息”中单独选择目录，未声明的组件仍按整体选择
- 同时声明父子目录时，文件归入最接近它的声明目录，取消子目录后选择父目录不会带上该子目录的文件
- 仅复制所选目录的数据及说明，恢复时不解压档案根目录的 `directories.json`，无此文件的旧档案仍可使用

每个输入控件都要绑定已声明的键，同一页面或浮窗中的输入控件不能重复绑定。同一个键可在不同页面和浮窗共用。用 `action: "save_data"` 保存当前表单，普通 `run` 动作读取已保存的数据

| `control_type` | 默认值类型 | 配置 |
| --- | --- | --- |
| `text` | 字符串 | 单行文本，`max_length` 为 1 至 8000 个字符，默认 4000 |
| `number` | 整数 | 数值滑块，必填整数 `minimum` 和 `maximum`，下限小于上限，默认值在范围内 |
| `switch` | 布尔值 | 开关，使用 `true` 或 `false` |
| `time` | 字符串 | 时间选择器，`output` 默认 `hh:mm`，`ranges` 限定各部分的可选范围 |
| `browse` | 字符串 | 文件浏览控件，左侧路径输入框，右侧“浏览”按钮，`file_types` 声明可选文件类型 |

例如在 `data.json` 的 `data` 中声明 `"study_time": "18:30"`，再把以下条目放进[数据设置页](components/components_example/components/pages/details.json)的 `entries`

```json
{
  "type": "item",
  "control_type": "time",
  "data_key": "study_time",
  "label": "自习时间",
  "output": "hh:mm",
  "ranges": {"hour": {"minimum": 6, "maximum": 22}}
}
```

`output` 最多 100 个字符，至少包含一个格式符，每种最多出现一次，不能混入其他英文字母。日期时间可写成 `YYYY-MM-DD hh:mm:ss`。选择器允许手动输入，`ranges` 只限制选择器中的选项，脚本读取时间前应自行校验文本

| 格式符 | `ranges` 键 | 默认范围 |
| --- | --- | --- |
| `YYYY` | `year` | 2020–2050，可扩展至 1–9999 |
| `MM` | `month` | 1–12 |
| `DD` | `day` | 1–31，按年月限制实际天数 |
| `hh` | `hour` | 0–23 |
| `mm` | `minute` | 0–59 |
| `ss` | `second` | 0–59 |

每项范围可单独设置整数 `minimum` 或 `maximum`，包含端点。一起使用月和日时，须保证每个可选年月都有可选日期

`browse` 控件左侧为可手动输入的路径文本框，右侧“浏览”按钮打开文件选择对话框，省略 `file_types` 时显示所有文件。例如在 `data.json` 的 `data` 中声明 `"report_path": ""`，再把以下条目放进页面或浮窗的 `entries`

```json
{
  "type": "item",
  "control_type": "browse",
  "data_key": "report_path",
  "label": "报告文件",
  "file_types": ["*.pdf", "*.json"]
}
```

`file_types` 可以是字符串或 1 至 8 项字符串列表，字符串最长 1000 个字符，列表项最长 200 个字符，字符串可用 `;;` 分隔多个筛选器。每项可以是扩展名（`json`、`.json`）、通配模式（`*.json`）或带标题的筛选器（`JSON 文件 (*.json)`）。`file_types` 只限制对话框中的文件显示，不会校验手动输入的路径，脚本使用前应自行校验

## 随 Homework Manager 启动和退出运行

在 `pack.json` 中按需声明两个列表。每个列表最多 16 项，每项必须包含组内唯一的 `id`、最多 80 个字符的显示名称 `name` 和普通的 `run` 动作，不支持 `default_enabled`。下面是示例清单的精简版，配合示例包中的 `data.json`、`runtime.json` 和 [worker.py](components/components_example/scripts/worker.py) 使用

```json
{
  "id": "components_example",
  "name": "组件开发示例",
  "permissions": ["worker"],
  "startup_items": [
    {"id": "record_start", "name": "记录应用启动时间",
     "run": {"type": "worker", "action": "record_start"}}
  ],
  "shutdown_items": [
    {"id": "record_exit", "name": "记录应用退出时间",
     "run": {"type": "worker", "action": "record_exit"}}
  ]
}
```

启用时可逐项授权，默认全部拒绝。未授权也可以启用组件。用户可以在“组件详细信息 → 管理权限”中单独调整启动项、退出项和外部权限。执行时必须同时具备该项授权及对应操作权限。可执行程序、CMD 和 PowerShell 可声明 `admin: true`，还需要声明并获得 `admin` 权限及通过 Windows 的提权确认。拒绝提权不会降级运行。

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
      "icon": "E774",
      "run": {"type": "open_web", "target": "https://example.com"},
      "default_enabled": true
    }
  ]
}
```

每项必须包含组件内唯一的 `id`、最长 80 个字符的显示名 `name`、动作 `run` 和布尔值 `default_enabled`。ID 使用小写字母开头，只能包含小写字母、数字和下划线，最长 32 个字符。`default_enabled` 决定用户首次看到该选项时是否显示，用户可以在设置中的托盘菜单编辑器更改显示状态和顺序。

可选的 `icon` 仅用于该项在 Qt 托盘菜单中的显示，支持 MDL2 编码、本组件图标文件名和跨组件图标引用，例如 `"E774"`、`"example_icon.svg"` 或 `"hwm:icon-line.svg"`。省略时显示通用组件图标。回退到 Windows 原生菜单时仅显示文字。

首次启用此类组件时，用户可分别授权每个托盘选项；拒绝不影响组件启用和其他权限。之后可在组件详细信息的“管理权限”中更改选择。托盘选项授权独立于其他权限，执行托盘动作时只检查该选项的授权；`run` 仍须在清单中声明对应权限。停用、删除组件或撤销对应授权后，托盘选项会移除。点击选项会打开或唤醒仪表盘，由仪表盘执行动作；仪表盘关闭时，组件运行的进程也会按正常流程结束。

## 卡片列表

卡片列表可用 `data` 提供静态记录，或用 `data_key` 引用 `components/data.json` 的 `data` 中声明的列表默认值。两者不能同时指定，列表最多 64 条记录，每条记录是简单字段组成的对象。`schema.item` 指定 `title` 和可选的 `subtitle` 字段，`schema.key` 指定稳定标识字段。`schema.icon` 和 `schema.add_icon` 也可按条件选择图标，例如 `{"field":"enabled","enabled":"example_icon.svg","disabled":"E711"}`，字段值为 `false` 时使用 `disabled`，两个分支均使用上述字符串语法。

绑定数据键后，可用 `schema.reorder: true` 启用拖动排序并自动保存。`schema.expandable.actions` 提供卡片展开后的按钮，支持普通按钮的 `open_page`、`open_popup`、`run`、`save_data` 和 `close_popup`，也支持 `{"label":"切换状态","action":"toggle_field","field":"enabled"}` 和 `{"label":"删除","action":"delete_record"}`，这两个数据动作会立即保存。`toggle_field` 操作的字段必须是布尔值。`schema.add_entry: true` 显示添加入口，`add_title` 设置标题，`add_action` 指定普通按钮动作，例如打开组件浮窗。外部运行动作仍需声明对应权限。完整示例见 `components/components_example/components/pages/cards.json`。

浮窗按钮可以使用 `action: "add_record"` 在 `data_key` 指定的列表首位插入记录。`record` 将卡片字段映射到 `{"data":"数据键"}`（优先读取当前浮窗控件值）、`{"value":"固定值"}` 或 `{"uuid":true}`（生成唯一标识）。添加时会校验列表和字段，保存成功后刷新列表并关闭浮窗，列表最多 64 条。完整示例见 `components/components_example/components/popups/add_card.json`。

卡片按钮的 `label`、`enabled` 和 `visible` 可以根据记录字段动态决定，例如 `"label":{"field":"enabled","then":"禁用","else":"启用"}`。未指定 `equals` 时按字段的真假判断，也可以指定 `"equals":"指定值"`；`label` 的结果须为文本，`enabled` 和 `visible` 的结果须为布尔值。按钮支持 `menu_only: true`，只在右键菜单显示。图标可以用 `{"glyph_field":"icon"}` 从每条记录读取，记录值使用相同的三种图标字符串，缺失或无效时显示占位图标。`selection: "first"` 默认选择第一条记录。

`schema.on_select` 和 `schema.on_reorder` 可声明与普通按钮相同的动作，分别在选择变化和排序保存成功后调用；排序回调须同时启用 `reorder`。卡片按钮和这些回调的 `run.args` 除普通参数外，支持 `{"record":"字段名"}`、`{"event":"index"}` 和 `{"event":"order"}`，分别传入当前记录字段、索引和排序后的原索引数组（JSON 文本）。排序事件没有当前记录，选择和卡片按钮没有排序数组。参数作为独立参数传递，运行动作继续执行原有权限检查。worker 使用 `save_data` 写入后，已打开的组件列表会刷新，正在编辑的输入框保持当前内容。动态按钮示例见 `components/components_example/components/pages/cards.json`。

内置页面模板（`built-in_component/`）不经过上述字段白名单校验，`expandable.actions` 可由 `$binding` 提供 Python 可调用对象，与外部组件共用 `DashboardSchemaList`。控件层额外支持 `visible`（布尔或 `callable(record)`）、`menu`（子项列表或 `callable(record)`）和 `icon`（图标字符串）；带 `menu` 的条目只作为子菜单入口，由 `AnimatedActionMenu` 沿用父菜单样式与动画，子项仍使用 `label`、`enabled`、`callback` 和 `icon`。外部组件清单不支持这些字段，仍由组件校验拦截。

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

页面和浮窗可使用 `separator` 条目，省略 `buttons` 或传入空列表时仅显示分隔线；提供按钮时，按钮在线下方从右向左按声明顺序排列，空间不足时换行。最多可提供 8 个按钮，按钮字段、动作和权限检查与 `actions.buttons` 相同，`style` 默认为 `secondary`。

```json
{"type": "separator", "buttons": [
  {"label": "打开项目网站", "style": "primary", "run": {"type": "open_web", "target": "https://example.com"}}
]}
```

内置页面模板使用相同的 `separator` 条目，按钮以 `type: "primary"` 或 `type: "secondary"` 指定样式，并使用 `callback` 绑定动作。

页面和浮窗的 `actions.buttons` 中，每个按钮必填 `label`，并从 `open_page`、`open_popup`、`action` 和 `run` 中选择一个。`action` 支持 `save_data`、`close_popup` 和 `add_record`，`run` 的 `type` 必须在清单的 `permissions` 中声明

浮窗的顶层 `actions` 可设置 `"footer": true`，将按钮组放在浮窗底部、正文滚动区域之外；省略或设为 `false` 时显示在正文中。多个底栏按钮组按声明顺序排列，页面不支持此字段，例如：

完整示例见 `components/components_example/components/popups/example.json`

```json
{"type": "actions", "footer": true, "buttons": [
  {"label": "取消", "action": "close_popup"},
  {"label": "保存", "style": "primary", "action": "save_data"}
]}
```

按钮可使用 `"style": "primary"` 声明主题深蓝色的主要按钮，使用 `"style": "secondary"` 声明灰色的次要按钮；省略 `style` 时默认为次要按钮。页面和顶层浮窗均适用，例如：

```json
{"label":"保存","style":"primary","action":"save_data"}
```

```json
{"label":"打开项目网站","run":{"type":"open_web","target":"https://example.com"}}
```

```json
{"label":"打开示例文本","run":{"type":"open_file","target":"C:/Windows/System32/notepad.exe","args":[{"resource":"assets/example.txt"}]}}
```

```json
[
  {"label":"打开目录","run":{"type":"open_location","target":"C:/Windows/System32"}},
  {"label":"选中文件","run":{"type":"open_location","target":"C:/Windows/System32/notepad.exe","select":true}},
  {"label":"以管理员身份运行","run":{"type":"open_file","target":"C:/Windows/System32/notepad.exe","admin":true}}
]
```

`admin` 默认为 `false`，可用于应用程序、CMD 和 PowerShell 脚本动作。在 `open_file` 中，仅 `.exe` 和 `.com` 支持传入参数或提权。CMD 和 PowerShell 必须使用各自的脚本动作，不能通过文件动作打开命令解释器、脚本或快捷方式。

CMD 和 PowerShell 动作可选填 `success_message`，脚本以退出代码 0 正常结束后，仪表盘会用顶层浮窗显示该提示；脚本失败时不会显示完成提示。

`args` 最多包含 32 项，可用于应用程序、脚本、worker 启动配置和 worker 调用。参数不会拼接成 shell 命令

- 字符串按原样传入，每项最多 2000 个字符
- `{"data":"note"}` 读取已声明的标量数据并转为字符串，不能引用列表
- `{"resource":"assets/example.txt"}` 将包内 `scripts/` 或 `assets/` 中的文件复制到临时目录，传入临时文件路径。只会复制指定的资源，脚本依赖的其他文件也须显式引用

ZIP 和文件夹组件都只从包内 `scripts/` 目录提取对应的 `.cmd` 或 `.ps1` 脚本运行。两种脚本都能读取 `HWM_COMPONENT_ID`、`HWM_COMPONENT_DATA_DIR` 和 `HWM_COMPONENT_ARGS_FILE` 环境变量。最后一项指向存有 UTF-8 JSON 字符串数组的参数文件，[CMD 示例](components/components_example/scripts/example.cmd)从该文件读取参数，[PowerShell 示例](components/components_example/scripts/example.ps1)还可以直接接收独立参数。

运行 PowerShell 脚本时仅对当前进程使用 `-ExecutionPolicy Bypass`，不修改系统执行策略；由组策略强制的限制仍可能阻止运行。

```json
{"label":"运行脚本","run":{"type":"powershell","script":"scripts/example.ps1","args":[{"resource":"assets/example.txt"}]}}
```

## 常驻 worker

在 `pack.json` 中声明 `worker` 权限，在 [runtime.json](components/components_example/components/runtime.json) 中指定程序和启动参数。可以使用 Python 等解释器，不能使用 CMD 或 PowerShell。首次调用时启动进程，后续调用复用它

```json
{
  "program":"python.exe",
  "args":[{"resource":"scripts/worker.py"}]
}
```

按钮通过 `run.type = "worker"` 和 `run.action` 指定动作。每次调用时，HWM 通过标准输入发送一行 JSON，`args` 是本次动作的参数，`data` 是当前组件数据。下例省略了其他数据键

```json
{"type":"invoke","action":"record_start","args":[],"data":{"last_start":""},"request_id":"start-1"}
```

示例 worker 先请求更新启动时间，再返回本次调用的回执

```jsonl
{"type":"save_data","values":{"last_start":"2026-12-22 08:30:00"}}
{"type":"completed","request_id":"start-1","success":true}
```

其他可用消息见[示例页面](components/components_example/components/pages/worker.json)

```jsonl
{"type":"message","title":"完成","text":"任务已完成"}
{"type":"open_web","target":"https://example.com"}
{"type":"page","id":"components_example:details"}
```

`save_data` 只能更新 `components/data.json` 的 `data` 中声明的键，值类型须与默认值相符，未提交的键保持原值。`open_web` 需要 `open_web` 权限，`page` 只能切换到当前组件自己的页面。标准输出每行必须是 UTF-8 JSON，单行上限 64 KiB。每条消息后及时刷新输出，调试日志写到标准错误

自动运行的 `invoke` 消息额外包含 `request_id`。完成数据写入后，worker 应逐次返回同一标识的 `completed`，失败时将 `success` 设为 `false`。退出动作没有回执时会等待至超时。后台没有连接仪表盘时，worker 可以保存组件数据，交互消息不会唤起界面。

同一会话的后台宿主和仪表盘复用已运行的自动运行组件 worker。关闭仪表盘时只清理仪表盘持有的进程，后台宿主持有的 worker 可以继续处理退出动作。组件停用、删除或所属宿主关闭时，HWM 会向 worker 发送 `{"type":"shutdown"}`，关闭标准输入并等待最多 1.2 秒，然后结束仍在运行的进程。普通外部程序和脚本进程也由 HWM 跟踪和清理。修改文件夹组件后，重新打开仪表盘以重新读取页面定义；运行时脚本和资源按调用时从磁盘读取。
