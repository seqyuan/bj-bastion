---
name: bastion-cluster
version: 1.1.0
description: 通过交互式菜单堡垒机在本机操作集群。用户提到堡垒机、集群、qsub、qstat、投递或查看任务、登录节点，或在项目里读写远端脚本与数据、启动节点服务、查找集群文件时使用。
---

# 堡垒机集群操作（bj）

目标环境的堡垒机是**自研菜单式跳板**（banner `SSH-2.0-TERM-SSHD` 这一类）：ssh 登录后要用序号或名字选「资产分类 → 目标节点 → 登录账号」，不是标准 SSH 跳板。因此 `ProxyJump`、`sshpass`、VSCode Remote-SSH、端口转发全部不可用（`-L`/`-D` 实测被服务端拒绝）。

`bj` 用持久的 pty（tmux 或纯 Python，见下）承载会话、自动过菜单、注入命令、读回屏幕，是当前唯一能无人化的通路。

## 会话健康（v1.1.0 起）

`bj` 把会话分成三态，**不要把它们混为一谈**：

| 状态 | 含义 | 该做什么 |
|---|---|---|
| `ok` | shell 可交互 | 正常发命令 |
| `busy` | 会话在、ssh 在，但 ping 不回 —— 远端多半在跑长任务 | **不要重连**，加大 `--timeout` 或等它结束 |
| `dead` | 会话不存在 / ssh 已退出 / 屏幕尾部有断线特征 / 卡在登录菜单 | `bj` 会自动重连，无需人工干预 |

机器可读判定：

```bash
bj health              # {"state":"ok|busy|dead", ...}
bj health --strict      # dead 时退出码 1，便于脚本判断
```

`bj sh` 超时后不再无条件重连。若判定 `busy`，会明确报「未自动重连，以免杀掉正在运行的作业」并保留会话；只有 `dead` 才自愈重连。因此看到超时错误时，先 `bj health` 看状态，别急着 `bj reconnect`。

pty 后端的 daemon 在 ssh 进程退出后会自行删除 run file 并释放端口；`bj down` / 切换目标时还会按 pid 兜底清掉无响应的残留进程。所以**不会再出现「alive=false 却仍占着堡垒机唯一名额」的僵死会话**。如果遇到 `account is locked`，先 `bj down` 清一次再重试。

## MCP（可选入口）

如果当前客户端是 Cursor / Claude Desktop 这类不方便直接跑 shell 的工具，或需要统一审计，可以把 `bj` 挂成 MCP server（`bj-mcp`，零第三方依赖）。配置与 12 个工具见仓库 [MCP.md](MCP.md)。

**边界**：MCP 只替换执行层。本文件里的首次引导、`bj init` 密码输入、菜单选择仍然照旧，不要试图通过 MCP 完成。MCP 里也没有密码。同一时刻只让一个入口（skill 或 MCP）活跃，否则堡垒机的并发限制会关掉旧会话。

## TERM-SSHD 的已知行为（都实测过）

| 行为 | 表现 | 应对 |
|---|---|---|
| banner 非 OpenSSH | `SSH-2.0-TERM-SSHD`，版本号无意义 | 能力只能靠实测协商判断，不能按版本猜 |
| 只有老主机密钥 | offer `ssh-rsa` / `ssh-dss` | 需 `HostKeyAlgorithms +ssh-rsa`，`ssh-dss` 要丢弃 |
| 认证分两段 | 第一跳域账号密码；选完目标账号**不再要密码** | 密码只给第一跳，第三级只发序号 |
| 同一时刻只一条会话 | 第二条会静默 EOF 或报 `account is locked, try again later` | 切目标前必须关旧会话；不要并行两个目标 |
| 序号会变、账号列表因节点而异 | 有的节点根本没有某个序号 | 只记名字 |
| 空闲自动踢 | 无操作一段时间断开 | `bj sh` 自动重连 |

**把 `account is locked` 当成并发信号处理**：不是封号，别急着让用户改密码或等很久。先确认没有第二条会话，再重试一次通常就好。

## 首次使用：主动引导，不要让用户去读文档

判断依据：`bj doctor` 报缺失项，或 `bj list` 为空，或用户说"连不上/没配过"。

**不要一次性追问一串问题，也不要用户自己编辑配置文件。** 按这个顺序走：

**第 0 步：先看平台**

```bash
bj doctor
```

- `平台: win32`：Windows 原生走 pty 后端（ConPTY），需要 `pip install pywinpty`；缺什么 `doctor` 会直接说。如果 pywinpty 装不上，退到 WSL2 + tmux。
- `平台: darwin` / `linux`：默认 tmux 后端，缺 tmux 或 expect 时 `doctor` 会给出安装命令。

后端可用 `BJ_BACKEND=pty|tmux` 强制指定，两者可混用。`pty` 后端不支持 `bj attach`。

**第 1 步：一次问齐连接信息**

用 AskUserQuestion 一次收集，不要分多轮：

- 堡垒机地址（IP 或域名）
- 端口（默认 22）
- 堡垒机登录账号（域账号，不是目标机账号）
- 本地 ssh 别名（默认 `bastion`）

然后：

```bash
bj setup --host bastion --hostname <地址> --port <端口> --user <账号>
```

它会写入 `~/.ssh/config` 和 `~/.bj/config`，幂等，重复执行不会重复写。

**兼容参数也会自动探测**：`setup` 用真实连接试一次算法协商，按服务端报的 `Their offer:` 补齐 `HostKeyAlgorithms +ssh-rsa` 一类参数。老服务器（RHEL6/7 时代的 OpenSSH）几乎都需要，新客户端默认禁用了 SHA-1 系列算法。判定依据是能否走到认证阶段（出现 `Permission denied`），不是版本号——堡垒机多用自研 sshd，banner 不可信。

如果探测失败或超时，用 `bj setup ... --no-probe` 先写基础配置，再手工加参数。

**第 2 步：密码交给用户自己**

明确告诉用户：**请不要把密码发给我**，在终端里执行，输入过程不回显。

```bash
bj init
```

这一步写入系统凭据库。如果用户已经在终端跑了，就不用再问。

**第 3 步：三级菜单，逐级让用户选**

```bash
bj probe 0
```

返回 JSON，把 `items[].name` 交给 AskUserQuestion 让用户选，记下选中的**名字**。然后：

```bash
bj probe 1 --class '<第1级名字>'
bj probe 2 --class '<第1级名字>' --asset '<第2级名字>'
```

每级都用 AskUserQuestion 选，**只记名字，绝不记序号**。如果候选太多（比如十几个账号），可以按用户已知的用途缩小（例如"跑流程用哪个账号"）。

名字匹配规则：先精确相等，再唯一包含。`bj` 在每次登录前把名字解析成当次序号并缓存到 `~/.bj/cache/<profile>.json`（TTL 一天，`bj reconnect` 强制刷新），所以菜单增删节点不需要改配置。

**第 4 步：落盘**

把三项名字写进 `~/.bj/config` 的对应段；如果这是某个项目专用，写进项目根的 `AGENTS.md`：

```markdown
## 集群
- profile: default
- asset: <第2级名字>
- account: <第3级名字>
- path: <该项目的远端目录>
```

**第 5 步：验证**

```bash
bj doctor                       # 应显示"环境就绪"
bj sh 'hostname; whoami'        # 能返回即完成
```

### 反模式

- ❌ 问用户"你的堡垒机菜单序号是多少"
- ❌ 让用户粘贴 `~/.bj/config` 让他自己改
- ❌ 索要密码，或让用户把密码打在对话里
- ❌ 只问地址就 `bj up`，失败后再一轮轮补信息

## 开始之前

```bash
bj list          # 看已配置的目标
bj status        # 看当前目标是否已连接、用的哪级缓存、健康三态
bj health        # 机器可读的 ok/busy/dead（MCP 与脚本用）
```

**优先级**：命令行 `-p` > 项目 `AGENTS.md` 的 `## 集群` 段 > 环境变量 `BJ_PROFILE` > `default`。

## 项目级配置

在项目根的 `AGENTS.md` 加一段，让这个项目固定用哪个节点、哪个目录：

```markdown
## 集群
- profile: default
- asset: 10.0.0.10
- account: your_account
- path: /home/your_account/projects/xxx
```

`path` 会成为 `bj run` / `bj submit` 的工作目录。同一台机器上不同项目用不同目录时，这是唯一需要写的地方。

## 密码

不要向用户索要密码文本，也不要把密码写进配置或命令行。让用户自己执行：

```bash
bj init        # 终端里输两次（不回显），写入系统凭据库
```

默认输两次是有意的：输错一次会记一次堡垒机失败次数，而 TERM-SSHD 对认证失败和并发都回 `account is locked`，容易误判。`--no-verify` 可跳过。

配置里只放读取命令（`password_cmd`），登录时由 `bj` 执行，明文只在那个进程内存里。用户在终端输入的过程与对话无关。

`bj init` 检查 `isatty()`，非交互环境直接拒绝——所以你**代跑不了**，这正好保证了密码不经过对话。不要试图用输入框之类的 UI 收密码，那会把明文留在对话记录里。

Windows 落到 DPAPI 加密文件（绑定当前用户），macOS 落 Keychain，Linux 落 `secret-tool`。

## 跨用户兼容（不同 .bashrc 风格）

登录成功的判定**不依赖提示符外观**。`wait_shell()` 先用 prompt 快速判定（`$ # % > ❯` 结尾都认），5 秒内认不出来就退化成「反复发 `echo __BJRDY_<随机>__`，等它出现」——与 `PS1` 是常规、带颜色、多行还是空的，都无关。

每次登录会把实际用的判定方式记进 `~/.bj/cache/<profile>.json` 的 `ready_mode`，`bj status` 可见：

- `ready_mode=prompt`：提示符常规，走快路径
- `ready_mode=marker`：该用户 PS1 非常规或为空，走标记探测。**这是正常现象，不需要改配置**

验证某台机器在不依赖提示符时也能登录：

```bash
BJ_FORCE_MARKER=1 bj reconnect
BJ_FORCE_MARKER=1 bj sh 'hostname'
```

**已考虑的其他差异**：登录横幅/MOTD/conda 提示都在发命令之前，不影响标记边界；`alias ls='ls --color'` 因 `capture-pane` 读渲染后屏幕而不含 ANSI；多行 PS1 会整段被「含命令文本那行之前全部丢弃」的逻辑清掉；`stty -echo` 时找不到命令回显就不剥离，输出依然完整。

## 常用命令

```bash
bj sh 'qstat -u $USER'                    # 执行单行命令，返回 stdout 与退出码
bj sh 'qhost | head'                      # 看节点
bj run ./pipeline.sh sampleA              # 上传到 ~/.bj_run/ 并在 path 下执行
bj submit ./job.sh --dir ~/work           # 上传并 qsub；先加 --dry-run 演一遍
bj push 本地 远端 / bj pull 远端 本地       # 文件往返，md5 校验，失败自动重试
bj edit ~/work/run.sh                     # 拉回本地编辑后自动推回
bj find '*.R' ~/work                      # 远端查找
bj serve start app 5051 'python app.py'   # 常驻服务，返回 http://<addr>:5051/
bj serve list / log app / stop app
bj mon 'qstat -u $USER' 5                 # 循环刷新（人看用；AI 用 bj sh 即可）
bj attach                                 # 人工接管，全屏交互程序用
```

## 硬约束

1. **堡垒机通常只允许一条会话在线**。`bj` 切目标时会自动关掉其它 `bjvpn-*` 会话，并带退避重试；不要并行跑两个目标，会互相踢掉。典型症状：第二个连接在选完账号后直接 EOF，表现为「tmux 会话已消失」且耗时异常短。
2. 命令跑在**登录节点**，不是计算节点。算力任务必须 `qsub`。计算节点通常不能直接 ssh。
3. 本地 tmux 会话断了，前台进程就没了。长流程用 `nohup ... &`，或 `bj serve`。
4. `bj sh` 只接受单行；多行/复杂逻辑先落成本地脚本再 `bj run`。
5. 单行输出超过 pane 宽度会折行；超长输出建议重定向到远端文件再 `bj pull`。
6. 会话空闲会被堡垒机掐断，`bj sh` 会自动重连（代价几秒），不必手动 `up`。
7. 远端节点上起的 web 服务，若本机与该网段连通，可直接用浏览器访问 `IP:port`。要 IDE 体验就在登录节点起 JupyterLab 或 code-server，而不是折腾 SSH 隧道。
8. **不要给目标机加公钥做直连**，除非确认 sshd 读 `authorized_keys`。很多环境的 sshd 走 `AuthorizedKeysCommand` 或统一认证，追加公钥无效——判据是：用该机自身的 key `ssh localhost` 若也被拒，就说明文件根本没被读取。想直连只能让管理员改 sshd 策略。

## 排错

| 现象 | 处理 |
|---|---|
| `登录未完成` + 最后几行有菜单 | 名字匹配失败，跑 `bj -p <目标> probe <层级>` 重新对一次 |
| `登录未完成` + 最后几行有菜单 | 名字匹配失败，跑 `bj -p <目标> probe <层级>` 重新对一次 |
| `命令 Ns 未返回` | 先看 `bj health`。`busy` 说明长任务在跑，加大 `--timeout` 或等它结束，**别重连**；`dead` 会自动重连 |
| `bj: 没有这个目标` | `bj list` 看可用名，或检查 AGENTS.md 的 profile 拼写 |
| `探测失败: @@FAIL@@nopassword` | 没配密码来源，跑 `bj init` |
| 堡垒机报 `Network is unreachable` | 网络抖动，等 30 秒再试，先 `nc -z <堡垒机> <端口>` 确认 |
| `account is locked` | 并发信号，不是封号。`bj down` 清一次残留会话，等 1-5 分钟再试，期间不要反复重连 |
| 第二个目标连不上 | 并发会话限制，`bj down` 再切 |
| 会话僵死（连不上又报已连接） | `bj down` 会跨后端按 pid 兜底清理；再 `bj up` |
