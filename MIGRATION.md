# CLI Bridge 迁移部署手册

> 把 **Claude Code CLI / Kimi Code CLI ↔ Hardware Buddy (M5StickC Plus)** 的
> BLE 桥接链路迁移到一台新 Windows 机器需要做的所有事情。
>
> 本文同时是 2026-05-02 当天搭建过程的踩坑复盘。先看 [§2 新设备一键部署](#二新设备一键部署) 跑通流程，再回头看 [§3 踩坑复盘](#三踩坑复盘) 理解每一步背后的"为什么"。

---

## 一、整体架构

```
┌──────────────────┐       PreToolUse hook (stdin/stdout JSON)
│ Claude Code CLI  │  ──────────────────────────────┐
│ 或 Kimi Code CLI │                                │
└──────────────────┘                                ▼
                                       ┌──────────────────────┐
                                       │ hook.py (短命子进程) │
                                       └──────────────────────┘
                                                │  HTTP POST
                                                │  127.0.0.1:8765/approve
                                                ▼
                                       ┌──────────────────────┐
                                       │ daemon.py (常驻后台) │  ← 本地后台
                                       │ asyncio + bleak      │
                                       └──────────────────────┘
                                                │  Nordic UART (BLE)
                                                ▼
                                       ┌──────────────────────┐
                                       │ M5StickC Plus + buddy │
                                       │ A=approve, B=deny    │
                                       └──────────────────────┘
```

关键约束：

- **BLE 单 central**：Claude Desktop 应用与 daemon **不能同时连**设备（蓝牙物理层限制）。两者切换时要在 Hardware Buddy 窗口点 **Forget** 让 Desktop 释放设备。
- **CLI 桥接零固件改动**：固件里 `promptTool/promptHint` 是不透明字符串，host 侧改 hook 即可；不需要重新烧录。

---

## 二、新设备一键部署

> 假设新机器是 Windows 10/11，已有 git。整个流程 **15 分钟**内可以跑通。

### 2.1 前置依赖

| 软件 | 版本 | 备注 |
| ---- | ---- | ---- |
| Python | 3.9+ | 推荐 Anaconda 自带的 base 环境（旧机就是这么用的）|
| pip | — | 随 Python |
| PlatformIO Core | 任意 | 仅当**首次烧录**新硬件时需要；CLI 桥接本身不需要 |
| Claude Code CLI | latest | https://claude.com/claude-code |
| Kimi Code CLI | latest | 可选，仅当用 Kimi |
| Git for Windows | 任意 | 提供 `bash.exe`（Claude Code CLI 默认 shell）|

```bash
python --version          # 期望 >= 3.9
pip --version
git --version
```

### 2.2 拉代码

```bash
git clone https://github.com/<your-fork>/claude-desktop-buddy E:\Work\claude-desktop-buddy
cd E:\Work\claude-desktop-buddy
```

后续路径都假设项目在 `E:\Work\claude-desktop-buddy`。如果你放在别的盘，**全局替换**这个路径——`.claude/settings.local.json` 里写死了绝对路径，hook 命令也是。

### 2.3 安装 Python 依赖

```bash
pip install -r tools\cli_bridge\requirements.txt
```

依赖只有一个：`bleak>=0.21`（蓝牙 LE 跨平台库）。如果机器上同时存在多个 Python（conda base + 系统 Python），用绝对路径指明：

```bash
D:\ProgramData\Anaconda3\python.exe -m pip install bleak
```

> 踩坑 9.1：曾出现 `ModuleNotFoundError: No module named 'bleak'`，原因是装到了别的解释器。

### 2.4 烧录设备（仅当首次）

如果硬件 buddy 已经在用，跳过这一节。否则：

```bash
flash.bat
```

脚本会：
1. 检查 `python` / `pio` 命令存在
2. `mode | findstr COM` 列出可用串口
3. 提示输入 COM 端口（默认 COM3）
4. `pio run` 编译，再 `pio run -t upload` 烧录

烧录失败的常见原因：端口被串口监视器占用、COM 选错、驱动未装（M5StickC Plus 走 CH9102/CH340，可能要单独装驱动）。

### 2.5 BLE 配对（**最关键的一步**）

> **这一步在旧机上吃了最多时间**。务必在装 daemon **之前**完成。

固件强制开启 LE Secure Connections，Windows 必须有设备的 LTK 才能订阅 NUS TX 通知，否则 daemon 启动后会报 `BleakError: Could not start notify on 0029: Unreachable`。

**正确流程**：

1. 设备开机（按任意按钮唤醒）。
2. **Windows → 设置 → 蓝牙和设备 → 添加设备 → 蓝牙**。
3. 列表里选 `Claude-XXXX`（XXXX 是 BT MAC 后几位）。
4. 设备屏幕显示 6 位 PIN，在 Windows 弹窗输入。
5. 出现"已配对"即成功。

> 注意：如果之前这台 Windows 上跑过 Claude Desktop 的 Hardware Buddy 并点过 Forget，需要重新走一次上面的配对流程——Forget 把 LTK 也清了。

### 2.6 启动 daemon

> 每次想用 CLI bridge 时跑这个。daemon 在前用 Desktop 必须先 Forget。

```bash
tools\cli_bridge\bridge_on.bat
```

脚本会：
- 提示你"先去 Hardware Buddy 窗口点 Forget"，按任意键继续
- 后台拉起 `pythonw.exe daemon.py`
- 打印日志路径 `%LOCALAPPDATA%\claude-buddy-bridge\daemon.log`

**验证 daemon 起来了**：

```bash
type "%LOCALAPPDATA%\claude-buddy-bridge\daemon.log"
```

应该看到类似：

```
2026-05-02 21:50:11 INFO daemon starting pid=12345 mock=False
2026-05-02 21:50:11 INFO http listening on 127.0.0.1:8765
2026-05-02 21:50:13 INFO scanning for Claude-* device (15s)...
2026-05-02 21:50:18 INFO connecting to Claude-A1B2 [XX:XX:XX:XX:XX:XX]
2026-05-02 21:50:20 INFO connected, sending handshake
```

**HTTP 接口验证**（设备上不会真的弹 prompt，因为没绑 hook）：

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8765/approve -Method Post `
  -ContentType 'application/json' `
  -Body '{"tool":"Bash","hint":"git status","timeout":10}'
```

> 踩坑 4.1：**不要**在 PowerShell 里用 `curl.exe -d "{\"...\"}"`——PowerShell 把 `\"` 当字面量传出去，daemon 解析失败返回 400。用 `Invoke-RestMethod` 就好。

### 2.7 配置 Claude Code CLI hook

把 `.claude/settings.local.json` 里 `hooks` 段写好（首次 clone 后这个文件已经在仓库里，但路径里的 `E:/Work/claude-desktop-buddy/` 要按你实际位置改）：

```json
{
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

**重要**：
- hook 是 **项目作用域** —— Claude Code CLI 必须在 `E:\Work\claude-desktop-buddy` 或其子目录里启动才会加载。在 `Desktop` 目录里起 CLI 这个 hook 不生效。
- 改完后 settings 不会自动热加载。要么打开 `/hooks` 菜单走一遍触发重载，要么重启 Claude Code。

### 2.8 配置 Kimi Code CLI hook（可选）

把下面这段并入 `~/.kimi/config.toml`：

```toml
[[hooks]]
event = "PreToolUse"
matcher = "Shell|WriteFile|StrReplaceFile|FetchURL"
command = "python E:/Work/claude-desktop-buddy/tools/kimi_bridge/hook.py"
timeout = 30
```

> Kimi 的 tool 名跟 Claude Code 不一样（`Shell` 而非 `Bash`，`WriteFile/StrReplaceFile` 而非 `Write/Edit`）。`tools/kimi_bridge/hook.py` 已经做好映射，daemon 完全复用。

### 2.9 配置白名单（可选）

如果某些命令你确定安全、不想每次都按设备按钮，可以在对应 bridge 目录放 `whitelist.json`。

**`tools/cli_bridge/whitelist.json` 示例**：

```json
[
  {"tool": "Bash", "pattern": "^git\\s+(status|log|diff|show)\\b"},
  {"tool": "Bash", "pattern": "^pio\\s+(run|upload|erase)\\b"},
  {"tool": "WebFetch", "pattern": "github\\.com"}
]
```

**`tools/kimi_bridge/whitelist.json` 示例**（tool 名不同）：

```json
[
  {"tool": "Shell", "pattern": "^git\\s+(status|log|diff|show)\\b"},
  {"tool": "FetchURL", "pattern": "github\\.com"}
]
```

规则说明：
- `pattern` 是 Python `re.search` 正则，匹配对应工具的输入字段（`Bash/Shell` → `command`、`Write/WriteFile` → `path`、`WebFetch/FetchURL` → `url`）。
- 命中白名单的调用直接放行（`sys.exit(0)`），不推 buddy，由 CLI 原生权限系统接管。
- **修改后即时生效**，无需重启 daemon。

### 2.10 端到端验证

1. `cd E:\Work\claude-desktop-buddy && claude`
2. 在 CLI 里说一句 `跑 git status`
3. 设备屏幕应该弹出 prompt：`Bash` + `git status`，LED 红闪
4. 按 **A** → CLI 拿到 allow，命令执行
5. 再来一次按 **B** → CLI 拿到 deny，命令拒绝

跑通了说明全链路 OK。

### 2.11 关闭 daemon

用完之后（或想切回 Desktop 的 Hardware Buddy）：

```bash
tools\cli_bridge\bridge_off.bat
```

脚本读 PID 文件 `%LOCALAPPDATA%\claude-buddy-bridge\daemon.pid` 杀进程，找不到 PID 就遍历 `tasklist` 找 `pythonw.exe` 兜底。

---

## 三、踩坑复盘

按主题分类，每条给「症状 → 原因 → 解决」三段。

### 3.1 BLE / daemon / 设备连接

| # | 症状 | 原因 | 解决 |
|---|------|------|------|
| 1.1 | 设备屏幕一直"未连接"，CLI 用户找不到入口 | Hardware Buddy 桥接是 Claude Desktop 应用的功能，CLI 自身不带 | 自建 daemon (`tools/cli_bridge/`) 走 PreToolUse hook |
| 1.2 | daemon 扫不到设备 / 连不上 | BLE 单 central 物理限制，Desktop 还在持有连接 | 在 Hardware Buddy 窗口点 **Forget**；写 `bridge_on.bat` 启动前提示用户 |
| 1.3 | `BleakError: Could not start notify on 0029: Unreachable` | 固件要 LE Secure Connections，Windows 没有 LTK（Forget 把 LTK 一起清了）| Windows 设置里**手动配对** Claude-XXXX，输入设备屏幕显示的 6 位 PIN |
| 1.4 | bleak WinRT 偶发 `AssertionError` 断开 | bleak 在 Windows WinRT backend 已知 bug | daemon 加自动重连循环吃异常，下一轮 reconnect 即可 |
| 1.5 | daemon 每 30s 强制 disconnect，prompt 丢失 | watchdog 等 30s 内必有 TX，但 buddy idle 时不主动发 | daemon 每 20s 主动 `{"cmd":"status"}`，buddy ack 喂 watchdog；阈值放到 45s |

### 3.2 PreToolUse hook 输出协议

**坑 2.1**：字段命名是 `allow` / `deny` / `ask`（**不是** `approve` / `once`）。
- buddy 协议里设备返回 `{"cmd":"permission","decision":"once"}`；hook 里要映射 `once → allow`、`deny → deny`。
- 见 `tools/cli_bridge/hook.py` 的 `emit("allow", ...)` / `emit("deny", ...)`。

**坑 2.2**：默认超时 60s，超时 fail-open（放行）。daemon 不可达必须主动透传给 CLI 走原生提示，不能让用户卡 25s。
- 解决：daemon busy 立即 503，hook 收到 503/connection-refused 直接 `sys.exit(0)` 不输出 decision，CLI 自动 fallback 到终端 prompt。
- 见 `hook.py:passthrough()`。

### 3.3 Windows 后台进程 / pythonw / PID

**坑 3.1**：`pythonw.exe` 把 stdout/stderr 绑到 NUL，`> file.log` 重定向**静默失败**。
- 解决：daemon 内部 `RotatingFileHandler` 显式写日志到 `%LOCALAPPDATA%\claude-buddy-bridge\daemon.log`，不靠 shell 重定向。
- 见 `daemon.py:setup_logging()`。

**坑 3.2**：`bridge_on.bat` 里 `echo Claude Code <-> Buddy bridge` 被 cmd 解析成"从文件 `-` 重定向输入到 `Buddy`"——前半行被吞掉，输出乱。
- 解决：`echo Claude Code ^<-^> Buddy bridge`（cmd 用 `^` 转义 `<`、`>`）。
- 同样的修改在 `tools/kimi_bridge/bridge_on.bat`。

**坑 3.3**：`bridge_on.bat` 报 `daemon already running (pid X). Run bridge_off.bat first.`
- 旧进程还在：先跑 `bridge_off.bat`
- PID 文件残留（之前 daemon 异常退出没清）：手动删 `%LOCALAPPDATA%\claude-buddy-bridge\daemon.pid`

### 3.4 HTTP / 端口 / 多 CLI 并发

**坑 4.1**：PowerShell 用 `curl.exe -d '{\"tool\":...}'`，daemon 收到 400 Bad Request。
- 原因：PowerShell 不识别 `\"` 转义，把它当字面量传给 curl.exe。
- 解决：用 PowerShell 原生 `Invoke-RestMethod`，body 直接写单引号 JSON 字符串（见 §2.6）。

**坑 4.2**：HTTP server（线程）跟 asyncio loop（主线程）之间要 `run_coroutine_threadsafe` 桥接，否则 `RuntimeError: no running event loop`。
- 见 `daemon.py:Handler.do_POST` 里的 `asyncio.run_coroutine_threadsafe(coro, state["loop"])`。

**坑 4.3**：批量重构时 CLI 连续发多个 `Edit`/`Write` 命令，设备屏幕疯狂闪烁、按 A 不知道批的是哪个。
- 解决：daemon 改用 **debounce/supersede** 模型。收到新 prompt 后延迟 `DEBOUNCE_SEC = 3` 秒再推 buddy；期间若又来了新请求，旧请求被标记为 superseded（返回 `unavailable`，hook 透传到原生 prompt），buddy 屏幕只显示最后一个。批量重构时不会疯狂闪烁。
- 该机制已取代早期的 `asyncio.Lock()` 串行化方案。

**坑 4.4**：8765 端口被占。
- 改 `daemon.py` 顶部 `HTTP_PORT`，**同步**改 `cli_bridge/hook.py` 和 `kimi_bridge/hook.py` 的 `DAEMON_URL`。

### 3.5 Kimi CLI 与 Claude Code CLI 的差异

**坑 5.1**：是否要重新烧固件让设备识别 Kimi？
- 不需要。固件 `src/data.h:118-121` 里 `promptTool/promptHint` 是不透明字符串，`strncpy` 进缓冲区直接渲染。host 侧改 hook 即可。

**坑 5.2**：tool 名字段不一样，需要单独 hook。
- Claude Code: `Bash / Write / Edit / MultiEdit / WebFetch / NotebookEdit`
- Kimi: `Shell / WriteFile / StrReplaceFile / FetchURL`
- 解决：新建 `tools/kimi_bridge/hook.py` 处理映射，daemon 完全复用 `cli_bridge/daemon.py`。
- 配置文件位置：Claude Code 是项目内 `.claude/settings.local.json`；Kimi 是用户全局 `~/.kimi/config.toml`。

### 3.6 settings.local.json / hook 加载

**坑 7.1**：CLI 在别的目录里启动，hook 不触发。
- 项目作用域 hook 只在项目目录或其子目录里加载。
- 解决：`cd E:\Work\claude-desktop-buddy && claude`。
- 不写到全局是有意为之——避免在不相关的项目里也走 BLE 桥接。

**坑 7.2**：改完 settings 没立刻生效。
- Claude Code settings 监听器在某些情况下不自动重载。
- 解决：打开 `/hooks` 菜单一次（触发重载），或重启 CLI。

### 3.7 其他

**9.2 Bash shell 错配为 git.exe**：`git --version` 返回 127——CLI 把 shell 配成了 `git.exe` 而非 `bash.exe`。
- 临时绕过：CLI 输入框用 `!` 前缀手动跑命令。
- 永久修：在 settings 里把 shell 路径指回 `C:\Program Files\Git\bin\bash.exe`。

**9.3 `/buddy` `/desktop` 不是内置命令**：早期试图找一个现成斜杠命令把桥接跑起来，结果都不存在——这是为什么最后选了"自建 daemon + PreToolUse hook"方案。

**9.4 WebFetch/WebSearch 被企业网络策略拦截**：报 `Unable to verify if domain github.com is safe to fetch`。
- 解决：改用 `gh` CLI（如 `gh repo view`）或 `curl -sL` raw GitHub。

**9.5 token 字段在 CLI bridge 里没法填**：CLI 桥接看到的是工具调用层（PreToolUse hook 在 API 请求之前），看不到 LLM 推理层的 token 用量。Desktop 是客户端能实时统计，CLI 不行。架构限制，不传或传占位值即可。

**9.6 调整超时不想改代码**：`BUDDY_DAEMON_TIMEOUT`（默认 30s，hook 连 daemon 的 HTTP 超时）和 `BUDDY_APPROVE_TIMEOUT`（默认 25s，设备等待按键超时）可以在启动 CLI 前通过环境变量覆盖。例如 PowerShell 里 `\$env:BUDDY_APPROVE_TIMEOUT=15` 再 `claude`。

---

## 四、关键文件清单

把下面这些文件**整体复制**到新机器对应位置就完成代码层迁移。

### 4.1 仓库内（git 跟踪 + 复制即可）

```
E:\Work\claude-desktop-buddy\
├── tools\cli_bridge\
│   ├── daemon.py           # BLE+HTTP daemon 主程序，watchdog/status-ping/auto-reconnect
│   ├── hook.py             # Claude Code PreToolUse hook（含 whitelist 匹配）
│   ├── whitelist.json      # 正则白名单：命中则直接放行，不推 buddy
│   ├── bridge_on.bat       # 启动 daemon（含 Forget 提示和 <-> 转义）
│   ├── bridge_off.bat      # 停 daemon（PID 文件 + tasklist 兜底）
│   ├── requirements.txt    # bleak>=0.21
│   └── README.md
├── tools\kimi_bridge\
│   ├── hook.py             # Kimi CLI hook（不同的 tool 名 → 同样的 daemon）
│   ├── whitelist.json      # Kimi 版白名单（tool 名用 Shell/WriteFile/StrReplaceFile/FetchURL）
│   ├── bridge_on.bat       # 复用 cli_bridge/daemon.py
│   ├── bridge_off.bat
│   └── README.md
├── .claude\
│   └── settings.local.json # hook 注册 + 权限白名单
├── flash.bat               # Windows 一键烧录脚本（首次烧录用）
├── README.md
├── REFERENCE.md            # BLE 协议规范
└── MIGRATION.md            # 本文
```

### 4.2 项目外的运行时文件（**机器特定**，不要 commit）

| 路径 | 作用 | 谁创建 |
|------|------|--------|
| `%LOCALAPPDATA%\claude-buddy-bridge\daemon.log` | daemon 日志（5MB × 3 滚动） | daemon 启动时 |
| `%LOCALAPPDATA%\claude-buddy-bridge\daemon.pid` | 当前 daemon PID | daemon 启动时 |
| `~/.kimi/config.toml` | Kimi CLI 全局配置（含 hook 段） | 手动 |
| Windows 蓝牙 LTK | 设备配对凭证 | Windows 设置→蓝牙→添加设备 |

### 4.3 .claude/settings.local.json 完整内容

迁移到新机器时按这个填，**记得改路径**：

```json
{
  "permissions": {
    "allow": [
      "Bash(gh repo *)",
      "WebSearch",
      "Bash(pip --version)",
      "Bash(git --version)",
      "Bash(pio --version)",
      "Bash(platformio --version)",
      "Bash(where python *)",
      "Bash(where pip *)",
      "Bash(where git *)",
      "Bash(where pio *)",
      "Bash(conda --version)",
      "Bash(pip show *)",
      "Bash(cmd *)",
      "Bash(powershell.exe *)",
      "Bash(conda info *)",
      "WebFetch(domain:github.com)",
      "Skill(update-config)"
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

> 注意：`permissions.allow` 是按你日常工作流积累的白名单，不要照抄，按需调整。`hooks` 段才是必须的。

---

## 五、故障排查快查

| 现象 | 第一时间检查 |
|------|--------------|
| 设备完全不响应 | 设备开机？按按钮唤醒；蓝牙在设置里是开的？ |
| daemon 启动后扫不到设备 | Desktop 的 Hardware Buddy 是不是连着？去点 Forget |
| `BleakError: Could not start notify ... Unreachable` | Windows 设置→蓝牙→添加设备，重新配对（输 PIN） |
| `bridge_on.bat` 报 daemon already running | 跑 `bridge_off.bat`；不行就删 `%LOCALAPPDATA%\claude-buddy-bridge\daemon.pid` |
| daemon 起来但 CLI 没弹设备 prompt | 1) CLI 是不是在项目目录起的？2) `/hooks` 菜单进出一次重载 settings |
| 设备屏幕弹了但按 A/B 没反应 | 看 daemon.log 有没有 `buddy decision req_X -> once`；没有就是 BLE TX 中断了，重连一次 |
| HTTP 8765 测试返回 400 | PowerShell 用 `Invoke-RestMethod`，别用 `curl.exe -d` |
| `ModuleNotFoundError: No module named 'bleak'` | 装到了别的 Python；用绝对路径解释器 `-m pip install bleak` |
| daemon 每 30s 重连一次 | 老版本 watchdog 误触发；确认 `daemon.py` 有 `_ping_loop`（每 20s 发 status）|
| 批量重构时设备疯狂闪烁 | debounce 机制：3 秒内连续 prompt 只显示最后一个，旧的走原生流。正常行为 |

**日志位置**：`%LOCALAPPDATA%\claude-buddy-bridge\daemon.log`（永远先看这个）。

**无硬件单元测试**（不连真设备调试 daemon）：

```bash
python tools\cli_bridge\daemon.py --mock-ble
```

另开终端：

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8765/approve -Method Post `
  -ContentType 'application/json' `
  -Body '{"tool":"Bash","hint":"git status","timeout":15}'
```

回到 daemon 终端输入 `once` 或 `deny`，curl 那头就会拿到结果。

---

## 六、附录：迁移 Checklist（可打印）

```
□ 装好 Python 3.9+ / git / Claude Code CLI / (可选) Kimi Code CLI / (可选) PlatformIO
□ git clone 仓库到 E:\Work\claude-desktop-buddy
□ pip install -r tools\cli_bridge\requirements.txt
□ (首次烧录硬件) flash.bat
□ Windows 设置 → 蓝牙 → 添加设备 → 选 Claude-XXXX → 输 PIN
□ 验证 .claude\settings.local.json 里的路径是 E:/Work/claude-desktop-buddy/...
□ tools\cli_bridge\bridge_on.bat
□ type "%LOCALAPPDATA%\claude-buddy-bridge\daemon.log"  确认 connected, sending handshake
□ Invoke-RestMethod 打 8765 验证 HTTP 接口
□ cd 项目目录 → claude → 触发一次 Bash 命令 → 设备弹 prompt → 按 A 通过
□ (Kimi) 把 [[hooks]] 段加到 ~/.kimi/config.toml
□ 用完 tools\cli_bridge\bridge_off.bat
```

---

## 附：上下文快照

- 复盘日期：2026-05-02
- 主会话文件：`C:\Users\whiteless\.claude\projects\E--Work-claude-desktop-buddy\8a215a6a-ebf1-4376-bc85-6a1338496427.jsonl`（1.17MB）
- 仓库提交：`a280c64 Add screenshots to README and bridge-enable steps to REFERENCE (#1)`（基线）；CLI bridge 相关代码当时尚未提交（`git status` 显示 untracked）
- 本机环境：Windows 10 Pro 19045 + Anaconda Python + Git for Windows + PlatformIO Core
