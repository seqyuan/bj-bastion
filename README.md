# bj — 透过菜单式堡垒机操作集群

单位的堡垒机不是标准 SSH 跳板：`ssh` 登录后要先在 TUI 菜单里选「资产分类 → 目标节点 → 登录账号」，选完才给 shell。这一层应用菜单把 ProxyJump、VSCode Remote-SSH、Xshell 跳板链等常见方案全部挡住。

`bj` 持有一个持久伪终端，替人在菜单里按键，然后把命令注入进去、屏幕读回来。装上之后，操作由 AI 助手代跑——你只需要说「看下昨天的任务跑完没」「把这个脚本投上去」。

**本文件面向使用者；agent 的操作规程见 [SKILL.md](SKILL.md)。**

## 它做什么

跑命令、传文件、改远端脚本、投 `qsub`、在节点上起常驻服务、远端查找文件，都在本地完成，不用记堡垒机的菜单操作。

## 快速开始

```bash
git clone --branch latest git@github.com:seqyuan/bj-bastion.git
cd bj-bastion && ./install.sh

mkdir -p ~/.workbuddy/skills/bastion
cp SKILL.md ~/.workbuddy/skills/bastion/
```

装好后有两件事需要你本人做（其余都交给 agent）：

```bash
bj setup --host bastion --hostname 10.0.0.1 --port 22 --user your_domain_account
bj init          # 终端里输两次密码，不回显
```

`bj setup` 写 `~/.ssh/config` 和 `~/.bj/config`，并自动处理老服务器算法（需要时加 `HostKeyAlgorithms +ssh-rsa`）。`bj init` 把密码存进系统凭据库，密码不落盘、不进命令行参数。之后 agent 自己会探测菜单、让你选节点和账号，并记住选择。

## 堡垒机的坑（也是这个项目存在的原因）

针对国内常见的**自研菜单式堡垒机**（banner 为 `SSH-2.0-TERM-SSHD` 这一类），以下行为均实测：

| 行为 | 表现 |
|---|---|
| banner 不是 OpenSSH | 只能实测协商，不能按版本推断算法支持 |
| 主机密钥只有老算法 | 需 `HostKeyAlgorithms +ssh-rsa`；`ssh-dss` 已被新客户端移除 |
| 认证分两段 | 第一跳要域账号密码；选完目标账号后不再要密码 |
| 只允许一条会话 | 第二条连接静默 EOF 或回 `account is locked`，容易被误判成封号 |
| 菜单序号会变 | 增删节点后序号平移，不同节点账号列表还不同 |
| 空闲会断开 | 一段时间无操作自动踢 |

`bj` 的处理：只记名字不记序号、登录前现算序号并缓存、切目标自动关旧会话、断线自动重连。会话僵死（ssh 已断但守护进程还在）会自动自毁并按 pid 兜底清理；远端正跑长任务时超时**不会**误判断线、不会杀掉作业。

## 已知限制

- 命令跑在登录节点，不是计算节点，算力任务需 `qsub`
- 本地会话断开，前台进程即丢失；长任务用 `nohup` 或 `bj serve`
- **同一堡垒机账号同时只能有一条会话**，别在两个终端里跑两个目标，会互相踢掉
- 不支持多行命令，复杂逻辑落成本地脚本再投

## 平台与后端

两个后端干同一件事，`BJ_BACKEND=pty|tmux` 可强制切换。

| 平台 | 后端 | 密码存储 |
|---|---|---|
| macOS / Linux / WSL2 | tmux + expect | Keychain / `secret-tool` |
| Windows 原生 | pty（ConPTY，需 `pip install pywinpty`） | DPAPI 加密文件 |

Windows 不需要 WSL：

```powershell
pip install pywinpty
git clone git@github.com:seqyuan/bj-bastion.git
cd bj-bastion
python bj doctor
```

如实说明：`pty` 后端在 macOS 上用同一份 Python 代码验证通过，Windows 的 ConPTY 分支**未在真机验证**；`pty` 后端也不支持 `bj attach`。

## MCP（可选）

默认用法是 skill + `bj` 命令行。如果客户端是 Cursor / Claude Desktop 这类 bash 能力弱的工具，或需要多个客户端共用一条会话、统一审计，可以把 `bj` 挂成 MCP server：

```bash
./install.sh     # 会同时安装 ~/.local/bin/bj-mcp
```

`bj-mcp` 零第三方依赖，只用 Python 标准库。配置方法与 12 个工具见 [MCP.md](MCP.md)（面向 agent）；配置项模板是 [mcp.json.example](mcp.json.example)。

注意：**首次配置仍然要用 skill 或手工完成**（`bj setup` / `bj init` / `bj probe`），MCP 不碰密码、也做不了「让用户从菜单里选名字」这类交互。MCP 只替换「执行命令」这一层。

## 为什么其他工具不行

| 方案 | 为什么卡住 |
|---|---|
| `ProxyJump` / `sshpass` / `ProxyCommand` | 堡垒机在 sshd 之上加了应用层菜单，不是 TCP 跳板 |
| VSCode Remote-SSH / JetBrains Gateway | 需要一条直达目标的 SSH 通道 |
| Xshell / SecureCRT / MobaXterm | 协议栈再完整也过不了服务端菜单，首跳仍需人工点 |
| `ssh -L` / `-D` 端口转发 | 堡垒机通常关闭 `AllowTcpForwarding` |

结论：只剩一条 shell 通道可用，自动化只能围绕它做。

## 脱敏

仓库只有脱敏模板（`10.0.0.10`、`your_account`、`示例-资产分类`）。真实的堡垒机地址、账号、节点名不要提交到这里。团队共享配置走私有仓库或内部文档，分发 `~/.bj/config` 即可。

## License

MIT
