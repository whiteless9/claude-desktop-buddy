# CLI Bridge (Claude Code)

> Kimi Code CLI 用户请移步 `tools/kimi_bridge/`。

Claude Code CLI 不经过 Claude Desktop 应用，所以默认情况下 Hardware Buddy 收
不到 CLI 的权限提示。这个目录下的 daemon + hook 把 Claude Code CLI 的
PreToolUse 决定桥接到设备上。

## 工作方式

```
Claude Code CLI
    │  PreToolUse hook
    ▼
hook.py       (短命子进程)
    │  HTTP POST 127.0.0.1:8765
    ▼
daemon.py     (常驻后台, asyncio + bleak)
    │  Nordic UART (BLE)
    ▼
M5StickCPlus
```

⚠️ **BLE 物理层只允许一个 central** 连 buddy。Claude Desktop 应用和 daemon
**不能同时连**。所以两边切换：用 CLI 时跑 `bridge_on.bat`（Desktop 必须先
Forget/断开），用 Desktop 时 `bridge_off.bat` 后再到 Hardware Buddy 窗口
重连。

## 安装

需要 Windows + Python 3.9+。

```
pip install -r tools\cli_bridge\requirements.txt
```

启用 hook（在仓库根 `.claude/settings.local.json`，与现有 `permissions` 段
合并即可）：

```json
{
  "permissions": {
    "allow": [
      "Bash(git status *)",
      "WebFetch(domain:github.com)"
    ]
  },
  "hooks": {
    "PreToolUse": [{
      "matcher": "Bash|Write|Edit|MultiEdit|WebFetch|NotebookEdit",
      "hooks": [{
        "type": "command",
        "command": "python E:/Work/claude-desktop-buddy/tools/cli_bridge/hook.py",
        "timeout": 30
      }]
    }]
  }
}
```

> `permissions.allow` 里的条目按你实际工作流调整，不要照抄。`hooks` 段才是桥接生效所必须的。

**BLE 配对（只做一次）**：固件强制 LE Secure Connections，Windows 必须先配对才能订阅 BLE 通知。去 Windows 设置 → 蓝牙 → 添加设备 → 选 `Claude-XXXX` → 输入设备屏幕显示的 6 位 PIN。如果之前点过 Forget，需要重新配对。

## 日常使用

1. 在 Claude Desktop 的 Hardware Buddy 窗口点 Forget 或关 Connect（Desktop 让出 BLE）
2. 跑 `tools\cli_bridge\bridge_on.bat`
3. 在 CLI 里照常工作；触发敏感工具时设备屏幕会显示 prompt + LED 红闪：
   - **A 键**：approve（once）
   - **B 键**：deny
4. 用完关 daemon：`tools\cli_bridge\bridge_off.bat`，Desktop 那边可重新 Connect

哪些工具会推到设备：`Bash | Write | Edit | MultiEdit | WebFetch | NotebookEdit`。
其他工具（Read / Grep / Glob 等）透传给 Claude Code 原生权限流。

## daemon 不可达时的行为

hook 故意不偷偷放行也不偷偷拦截：daemon 没起来 / 设备没连上 / 25 秒内没
按按钮，hook 都会 **透传给原生权限流**（终端弹原生 prompt）。

| 情况 | hook 输出 | 终端体验 |
|---|---|---|
| daemon 已起 + 按 A | `allow` | 命令直接执行 |
| daemon 已起 + 按 B | `deny` | 命令被拒绝 |
| daemon 没起 | 空 stdout + stderr 提示 | 终端弹原生 prompt |
| 25s 没按键 | 空 stdout + stderr 提示 | 终端弹原生 prompt |
| 3s 内连续 prompt | 空 stdout (superseded) + stderr | 终端弹原生 prompt，buddy 只显示最后一个 |

## 故障排查

**日志**：`%LOCALAPPDATA%\claude-buddy-bridge\daemon.log`（5MB × 3 滚动）

**daemon 启动后扫不到设备**：
- 设备没开机：按任意按钮唤醒
- 设备被 Desktop 占用：Hardware Buddy 窗口点 Forget
- Windows 蓝牙服务出错：服务管理器重启 "Bluetooth Support Service"

**`bridge_on.bat` 报 daemon already running**：
- 旧进程还在：先 `bridge_off.bat`
- PID 文件残留：删 `%LOCALAPPDATA%\claude-buddy-bridge\daemon.pid`

**HTTP 端口 8765 被占**：在 `daemon.py` 顶部改 `HTTP_PORT`，记得同步改 `hook.py` 的 `DAEMON_URL`。

## 无硬件单元测试

```
python tools\cli_bridge\daemon.py --mock-ble
```

另开一个终端：

```
curl -X POST http://127.0.0.1:8765/approve ^
  -H "Content-Type: application/json" ^
  -d "{\"tool\":\"Bash\",\"hint\":\"git status\",\"timeout\":15}"
```

回到 daemon 终端输入 `once` 或 `deny`，curl 那头就会拿到结果。

## 白名单

`whitelist.json` 与 `hook.py` 同目录。命中白名单的工具调用直接放行，不推
buddy（由 CLI 权限系统接管）。格式：

```json
[
  {"tool": "Bash", "pattern": "^git\\s+status\\b"},
  {"tool": "Bash", "pattern": "^pio\\s+run\\b"},
  {"tool": "WebFetch", "pattern": "github\\.com"}
]
```

`pattern` 是 Python `re.search` 正则，匹配对应工具的输入字段（Bash→command、
Write→file_path、WebFetch→url）。修改后即时生效，无需重启 daemon。

## 环境变量

hook 和 daemon 的默认值可通过环境变量覆盖（在启动 CLI 或 daemon 前设置）：

| 变量 | 默认值 | 作用 |
|------|--------|------|
| `BUDDY_DAEMON_TIMEOUT` | `30` | hook 连 daemon HTTP 的超时（秒） |
| `BUDDY_APPROVE_TIMEOUT` | `25` | 设备等待按键的超时（秒） |

示例（PowerShell）：

```powershell
$env:BUDDY_APPROVE_TIMEOUT = 15
claude
```

## 限制 / 已知问题

- **单 central**：Desktop 和 daemon 互斥（物理层限制，绕不开）
- **Prompt debounce**：daemon 收到新请求后会延迟 3 秒再推 buddy；期间若又来了
  新请求，旧请求被 superseded（返回 unavailable，走原生 prompt），buddy 只显示
  最后一个。适合批量重构时减少屏幕闪烁。
- **bleak WinRT 偶发**：连接失败、disconnect callback 不触发等。daemon 内
  有 30s watchdog 强制重连兜底
- **屏幕 hint 限制**：buddy 字体只能渲染 ASCII，非 ASCII 字符会被替换为 `?`
- **隐私**：传给设备的 `hint` 字段会显示在屏幕上（命令片段、文件名、URL host），
  截短到 ~48 字符以内
