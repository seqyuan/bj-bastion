# bj-mcp：把 bj 挂成 MCP server

**本文件面向 agent。** 使用者只读 [README.md](README.md)；agent 的 skill 操作规程见 [SKILL.md](SKILL.md)。

## 先说结论：MCP 不是默认方案

| 场景 | 用什么 | 原因 |
|---|---|---|
| WorkBuddy / 任意有 bash 的 agent | **skill + `bj` CLI**（默认） | 首次引导、菜单选择、密码输入都在编排层，MCP 碰不到；CLI 输出可直接解析，少一层间接 |
| Cursor / Claude Desktop 等 bash 能力弱、或禁止直接起子进程的客户端 | **MCP** | 这些客户端调工具比拼 shell 命令可靠，结构化 schema 能减少参数拼错 |
| 多个客户端要共用同一条堡垒机会话 | **MCP** | 跨进程锁串行化，避免两个客户端互踢（堡垒机只允许一条会话） |
| 需要统一审计谁在什么时候跑了什么 | **MCP** | 每次调用落 `~/.bj/mcp-audit.jsonl` |

MCP **只替换执行层**，不替换编排层。以下事情 MCP 做不了，仍由 skill / 用户在终端完成：

- `bj setup`（写 ssh 别名与配置）
- `bj init`（交互式输密码，不回显，密码不进对话）
- `bj probe` 之后的「让用户从候选里选名字」（需要 AskUserQuestion 之类的交互）
- 把选中名字写进 `~/.bj/config` 或项目 `AGENTS.md`

所以**首次配置必须先按 SKILL.md 走完一遍**，MCP 只是之后「跑命令、传文件、投作业」的另一条入口。MCP server 里没有任何密码，也拿不到密码。

## 启用

`bj_mcp.py` 零第三方依赖，只用 Python 标准库，不需要 `pip install mcp`。内部同事装包容易被代理卡住，这是刻意选择。

1. 取两个绝对路径：

```bash
python3 -c 'import sys; print(sys.executable)'      # PYTHON_ABSOLUTE_PATH
cd <仓库目录> && pwd                                # REPO_ABSOLUTE_PATH
```

2. 把 [mcp.json.example](mcp.json.example) 的两个占位符替换掉，合并进客户端的 MCP 配置：

| 客户端 | 配置文件 |
|---|---|
| WorkBuddy | `~/.workbuddy/mcp.json` 的 `mcpServers` |
| Claude Desktop (macOS) | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Claude Desktop (Windows) | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor | `.cursor/mcp.json`（项目级）或 `~/.cursor/mcp.json` |

跑过 `install.sh` 后也可以用安装产物填：`args` 写 `bj-mcp` 的**绝对路径**（如 `/Users/<你>/.local/bin/bj-mcp`，Windows 为 `C:\Users\<你>\.local\bin\bj-mcp`），`env.BJ_SCRIPT` 写 `bj` 的绝对路径。两种写法等价，前者不依赖仓库目录是否保留。**配置里不要用 `~`，多数客户端不展开它。**

**合并，不要覆盖**：已有其它 MCP server 时，只把 `bj-bastion` 这一项加进 `mcpServers`。

3. Windows 上 `command` 用同一个 Python 解释器的绝对路径（该解释器需要已装 `pywinpty`），`args` / `env.BJ_SCRIPT` 用 Windows 风格绝对路径。server 始终用「当前 Python 解释器 + bj 脚本路径」启动，不依赖 shebang，所以 Windows 原生可用。

4. 重启客户端，用 `bj_status` 验证。返回 `state=dead` 是正常的（还没连），表示 server 已挂上；下次执行命令时 `bj` 会自动登录。

可选环境变量：

| 变量 | 作用 |
|---|---|
| `BJ_SCRIPT` | 指向 `bj` 主程序；不设则依次找 `~/.local/bin/bj`、PATH 里的 `bj`、同目录 `bj` |
| `BJ_PROFILE` | 默认目标名（工具里的 `profile` 参数优先） |
| `BJ_BACKEND` | `pty` / `tmux`，透传给 `bj` |

## 工具（12 个）

所有工具都返回结构化结果：`ok` / `rc` / `stdout` / `stderr` / `profile` / `duration_ms`，同时给出一段可直接读的文本。执行失败时 `isError=true`，但**不会抛协议级错误**，方便 agent 直接读 `stderr` 判断。

| 工具 | 作用 | 关键参数 |
|---|---|---|
| `bj_status` | 会话健康：`ok` 存活 / `busy` 远端忙 / `dead` 僵死或断开；不主动登录 | `profile` |
| `bj_profiles` | 列出已配置目标，不连堡垒机 | — |
| `bj_exec` | 执行**单行**命令，返回退出码与 stdout | `command`（必需）, `timeout`, `profile` |
| `bj_run` | 上传本地脚本并执行，按扩展名选解释器 | `script`（必需）, `args`, `timeout` |
| `bj_submit` | 上传并 `qsub` 投递，打印作业号 | `script`（必需）, `dir`, `dry_run` |
| `bj_jobs` | `qstat -u $USER` 或 `qhost` | `action`, `extra` |
| `bj_put` | 上传文件，md5 校验、失败重试 | `local`, `remote`（必需） |
| `bj_get` | 下载文件，长度校验 | `remote`, `local`（必需） |
| `bj_find` | 远端按名字找文件，最多 60 条 | `name`（必需）, `path` |
| `bj_serve` | 远端常驻 HTTP 服务 start / stop / list / log | `action`（必需）, `name`, `port`, `command` |
| `bj_reconnect` | 强制重连并刷新菜单缓存，**会中断远端前台进程** | `profile` |
| `bj_probe` | 首次配置时列出 0/1/2 级菜单候选 JSON | `level`, `class`, `asset` |

### 调用时的硬约束

1. **不要并行发多个工具调用**。堡垒机同一账号只允许一条会话。server 已用跨进程锁（`~/.bj/mcp.lock`，POSIX `flock`）串行化，但并发请求仍会排队，长任务会把后面的调用全堵住。
2. `bj_exec` 只接受单行；多行逻辑先 `bj_put` 上传脚本再 `bj_run`。
3. 命令在远端真实执行。删除、覆盖、kill 之类的操作先向用户确认。
4. 算力任务用 `bj_submit` 投 `qsub`，不要试图直连计算节点。
5. 长任务加大 `timeout`。命令超时但会话仍存活时，server **不会重连**（`bj` 的 `busy` 判定会保住远端作业），错误里会写明「未自动重连」。只有确认卡死才调 `bj_reconnect`。
6. 单次返回最多 60000 字符，超长输出会被截断；大文件用 `bj_get` 拉回本地再看。

## 审计

每次调用追加一行 JSON 到 `~/.bj/mcp-audit.jsonl`：

```json
{"ts":"2026-12-07T21:00:10","tool":"bj_exec","args":{"command":"echo hello","password":"***"},"rc":0,"duration_ms":120}
```

- 键名含 `password` / `secret` / `token` / `credential` 的参数会打成 `***`；长字符串截断到 500 字符。
- 文件权限 `600`。
- 日志只记参数与退出码，**不记 stdout 内容**（避免把远端数据带进本机日志）。

## 排错（给 agent）

| 现象 | 处理 |
|---|---|
| server 起不来，stderr 报「找不到 bj 主程序」 | 在配置 `env` 里显式设 `BJ_SCRIPT` 为 bj 的绝对路径 |
| `bj_status` 一直 `dead`，`bj_exec` 报 `account is locked` | 有第二条会话占着名额；执行 `bj -p <目标> down`，或先关掉另一个客户端，等 1-5 分钟 |
| `bj_exec` 报「等待其它 bj 会话释放锁超时」 | 另一个客户端正跑长任务；等它结束，不要强杀 |
| 工具返回 `rc=124` | 本地 subprocess 超时；远端命令可能仍在跑，用 `bj_status` 看会话，别急着 `bj_reconnect` |
| `tools/list` 里没有工具 | 客户端协议版本不匹配；server 支持 `2025-06-18` / `2025-03-26` / `2024-11-05`，未知版本会回退到最新版 |
| Windows 上登录失败 | 确认 `command` 指向的解释器已装 `pywinpty`，跑 `python bj doctor` 看缺什么 |

## 与 skill 共存

两者可以挂在同一台机器上：`skill` 走 `bj` CLI，MCP 也走同一个 `bj`，共享 `~/.bj/config` 与会话。跨进程锁对两者都生效（MCP 侧强制；CLI 侧由 `bj` 的 `close_others` 兜底）。**但同一时刻只让一个入口活跃**，否则 `close_others` 仍会按堡垒机的并发限制关掉旧会话。
