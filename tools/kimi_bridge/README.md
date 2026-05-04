# Kimi Bridge

Kimi Code CLI 的 Hardware Buddy 桥接。BLE daemon 复用 `tools/cli_bridge/daemon.py`，本目录只放 kimi-cli 专用的 hook 和配置说明。

## 架构

```
Kimi Code CLI
    │  PreToolUse hook (本目录 hook.py)
    ▼
daemon.py     (常驻后台, asyncio + bleak, 复用 cli_bridge/)
    │  Nordic UART (BLE)
    ▼
M5StickCPlus
```

## 安装

1. 确保 `tools/cli_bridge/` 已安装依赖：

```bash
pip install -r tools\cli_bridge\requirements.txt
```

2. 将 hook 配置写入 Kimi 配置文件（`~/.kimi/config.toml`）：

```toml
[[hooks]]
event = "PreToolUse"
matcher = "Shell|WriteFile|StrReplaceFile|FetchURL"
command = "python E:/Work/claude-desktop-buddy/tools/kimi_bridge/hook.py"
timeout = 30
```

## 日常使用

1. **若之前是 Claude Desktop 连着设备的**：在 Hardware Buddy 窗口点 Forget，释放 BLE
2. 启动 daemon（从 `cli_bridge` 目录）：

```bash
tools\cli_bridge\bridge_on.bat
```

3. 在 Kimi CLI 里照常工作；触发敏感工具时设备屏幕会显示 prompt + LED 红闪：
   - **A 键**：approve（once）
   - **B 键**：deny

4. 用完关 daemon：

```bash
tools\cli_bridge\bridge_off.bat
```

## 故障排查

- **daemon 日志**：`%LOCALAPPDATA%\claude-buddy-bridge\daemon.log`
- 其余排查条目见 `tools/cli_bridge/README.md`

## 白名单

`whitelist.json` 与 `hook.py` 同目录。命中白名单的工具调用直接放行，不推
buddy。格式示例：

```json
[
  {"tool": "Shell", "pattern": "^git\\s+status\\b"},
  {"tool": "Shell", "pattern": "^pio\\s+run\\b"},
  {"tool": "FetchURL", "pattern": "github\\.com"}
]
```

`pattern` 是 Python `re.search` 正则，匹配对应工具的输入字段（Shell→command、
WriteFile→path、FetchURL→url）。修改后即时生效，无需重启 daemon。

## 限制

- **BLE 单 central**：Desktop / daemon 互斥，物理层限制
- **daemon 同时只服务一个 prompt**：第二个请求返回 `busy`，走原生权限流
