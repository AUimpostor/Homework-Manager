# 发布与迁移

## 构建可升级版本

基线为 `v1.7-Beta`，对应结构版本 `0`。该版本没有升级向导，首次升级需获取带向导的新版，关闭旧程序后将原 `data` 目录完整复制到新版目录，保留旧程序和原数据。新版发布程序首次启动会识别没有结构标记的旧数据，试算、确认并备份后再切换数据目录。全新安装直接使用当前结构。

`0001.json` 将结构版本从 `0` 升到 `1`，对应 `v1.7-Beta-1`。规则移除旧版标题宽高与内置组件开关，保留停用桌面和定时推送时的行为，补齐等待窗、触控和更新渠道的缺省值。旧推送凭据保留密文，请在原电脑的原 Windows 账户中通过凭据库完成迁移。

发布方在仓库和构建输出目录以外保管 Ed25519 私钥。使用未加密的 PKCS#8 PEM 文件，限制读取权限。在 Windows 下执行

```powershell
.venv\Scripts\python.exe build.py --update-key "D:\Signing\hwm.pem"
```

构建会将公钥嵌入主程序，生成 `update.json` 和 `homework-manager-win64.zip`。将这两个文件放到同一个 GitHub Release，标签与 `appInfo.APP_VERSION` 完全相同。使用同一个签名密钥发布后续版本。不同分支使用各自的应用 ID、仓库与签名密钥。未传入密钥的本地构建和源码模式只支持查看发布信息。

用户可以在“设置 → 程序”选择启动检查渠道，默认关闭。在“应用 → 更新”中选择下载，检查完成后先显示影响摘要，再单独确认安装。安装器只替换主程序、卸载器、升级器、`_internal` 和迁移后的 `data`，保留原位置的第三方组件和其他文件。

成功后原件保留在安装目录的 `.hwm-update-*/backup`，其中可能包含敏感数据，请按原数据的权限保护。确认新版本运行正常后可自行清理已完成的备份。存在 `.hwm-pending` 时不要清理。意外中断会在下次主程序启动时触发恢复，如主程序无法加载，直接运行安装目录中的 `Updater.exe`。

## 追加下一条迁移的示例

以下仅为开发示例。将 `migrations/manifest.json` 的 `schema_version` 改为 `2`，将 `rules` 改为 `["0001.json", "0002.json"]`。新增 `migrations/0002.json`，内容如下

```json
{
  "from": 1,
  "to": 2,
  "impacts": [
    {
      "level": "notice",
      "title": "调整了比例单位",
      "description": "设置页将使用百分比"
    }
  ],
  "targets": [
    {
      "file": "config.json",
      "operations": [
        {
          "type": "move",
          "from": "a",
          "to": "b",
          "expression": "int(value * 100)",
          "impact": {
            "level": "destructive",
            "title": "比例改为整数百分比",
            "description": "将舍去百分比的小数部分"
          }
        },
        {
          "type": "remove",
          "path": "obsolete_style",
          "impact": {
            "level": "destructive",
            "title": "移除了旧版样式",
            "description": "已保存的旧版样式设置将被删除",
            "suggestion": "升级后可重新选择样式"
          }
        }
      ]
    }
  ]
}
```

- 清单按结构版本递增，规则必须连续，每次加一。已发布的规则保持不变。没有数据变化的功能移除也可单独增加一条含 `impacts` 的规则。
- 规则级 `impacts` 总是提示。操作级 `impact` 只在实际命中时提示。等级为 `silent`、`notice`、`warning`、`destructive`、`blocking`。最后一级禁止安装。
- 文件名为相对 `data` 的小写 JSON 路径，字段用点号分隔。缺失文件跳过。缺失字段仅由 `default` 或 `set` 创建。迁移文件须为 JSON 对象，备份目录与结构标记不可作为目标。
- `rename`、`move`、`copy` 用 `from` 和 `to`，可用 `to_file` 指定另一文件。目标已存在时默认中止。显式 `conflict: "overwrite"` 需要破坏性声明。`move_file` 用 `to` 移动当前文件，不覆盖已有文件。
- `remove`、`transform`、`set`、`default`、`map`、`merge` 用 `path`。设置和合并使用 `value`，映射使用 `values` 对象，未命中则保留原值。删除、重设、转换、映射和带表达式的移动必须声明破坏性影响。
- `condition` 对 `path` 的值计算 `expression`，可用 `source_file` 指定读取条件的文件。命中时记录可选的 `impact` 并在当前对象执行 `operations`。表达式可用 `startswith(value, 'vault:')` 判断前缀。`foreach` 对 `path` 下数组或字典中的每个对象执行 `operations`。
- 表达式只读取标量 `value`，支持基本四则运算、比较、条件表达式、`not`、`int`、`float`、`str`、`round`、`min` 和 `max`。禁止属性访问、导入或执行任意 Python 代码。
- 运行 `.venv\Scripts\python.exe -m unittest discover -s tests` 验证迁移、包校验、提醒与回滚。
