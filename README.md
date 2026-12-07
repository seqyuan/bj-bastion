# bj — 透过菜单式堡垒机操作集群

单位的堡垒机不是标准 SSH 跳板：`ssh` 登录后要先在 TUI 菜单里选「资产分类 → 目标节点 → 登录账号」，选完才给 shell。这一层应用菜单把 ProxyJump、VSCode Remote-SSH、Xshell 跳板链等常见方案全部挡住。

`bj` 持有一个持久伪终端，替人在菜单里按键，然后把命令注入进去、把屏幕读回来。于是"在本地像操作一台机器一样操作集群"重新可行：跑命令、传文件、改脚本、投 `qsub`、起服务。

## 快速开始

```bash
git clone --branch latest git@github.com:seqyuan/bj-bastion.git
cd bj-bastion && ./install.sh

mkdir -p ~/.workbuddy/skills/bastion
cp SKILL.md ~/.workbuddy/skills/bastion/    # 让 AI 助手按流程调用（可选）
```

```bash
bj setup --host bastion --hostname 10.0.0.1 --port 22 --user your_domain_account
bj init                      # 终端里输两次密码（不回显），存入系统凭据库
bj doctor                    # 确认依赖 / 凭据 / 配置都齐了
```

```bash
bj probe 0                                              # 资产分类
bj probe 1 --class '示例-资产分类'                        # 目标节点
bj probe 2 --class '示例-资产分类' --asset '10.0.0.10'    # 登录账号
```

把探测结果里的**名字**填进 `~/.bj/config`（或项目 `AGENTS.md`，见下节），然后：

```bash
bj up
bj sh 'hostname; qstat -u $USER'
```

`bj setup` 会顺手解决老算法问题：对目标做一次真实协商，需要时自动写入 `HostKeyAlgorithms +ssh-rsa`。客户端已彻底移除的算法（如 `ssh-dss`）会被丢弃，否则会报 `Bad key types`。不想探测加 `--no-probe`。

## 命令

| 命令 | 作用 |
|---|---|
| `bj --version` | 报版本号，反馈问题先贴这个 |
| `bj list` / `status` | 看已配置的目标 / 当前连接状态 |
| `bj up` / `reconnect` / `down` / `attach` | 连接管理，`attach` 用于全屏交互程序 |
| `bj sh '命令' [--timeout 60]` | 执行单行命令，返回 stdout 与退出码 |
| `bj run 脚本 [参数...]` | 上传并执行，`.sh`/`.py` 自动选解释器 |
| `bj submit 脚本 [--dir 目录]` | 上传并 `qsub` 提交，`--dry-run` 可先演 |
| `bj push` / `pull` / `edit` | 文件往返，md5 校验，失败自动重试 |
| `bj ls` / `find` | 列目录 / 远端查找 |
| `bj serve start 名称 端口 '命令'` | 远端 `nohup` 常驻，返回可访问地址 |
| `bj mon '命令' 间隔` | 循环刷新 |
| `bj probe <0\|1\|2>` / `init` / `doctor` | 探测候选 / 存密码 / 查环境 |
| `bj -p 目标 ...` | 切换目标 |

## 菜单式堡垒机的实际情况

本项目针对国内常见的**自研菜单式堡垒机**（banner 为 `SSH-2.0-TERM-SSHD` 这一类）。以下行为都在真实设备上测过，也是新人最容易踩的地方：

| 行为 | 实测表现 | 应对 |
|---|---|---|
| banner 不是 OpenSSH | `SSH-2.0-TERM-SSHD`，版本号无参考价值 | 不要按版本推断算法支持，只能实测协商 |
| 主机密钥只有老算法 | 只 offer `ssh-rsa` / `ssh-dss` | 需 `HostKeyAlgorithms +ssh-rsa`；`ssh-dss` 已被新客户端移除 |
| 认证分两段 | 第一跳是域账号密码；选完目标账号后**不再要密码**（凭据由堡垒机托管） | 密码只需要给第一跳 |
| 只允许一条会话 | 第二条连接会被拒绝，提示 `This account is locked, try again later` | 切目标前必须关旧会话 |
| 菜单序号会变 | 增删节点后序号平移；不同节点的账号列表完全不同 | **只记名字，不记序号** |
| 空闲会断开 | 一段时间无操作自动踢 | `bj sh` 自动重连，代价几秒 |

### 并发：唯一必须守的规则

堡垒机同一时刻只认一条会话。第二条连接不会立刻报错，而是在选完账号后静默 EOF，或回 `account is locked`——很容易误判成「账号被封」，然后反复重试，越试越糟。

`bj` 已处理：切目标时自动关闭另一后端（tmux / pty）的会话，并带退避重试；识别到该提示会立即停止而不是继续重试。但**不要在两个终端里同时跑两个目标**，会互相踢掉。

### 脱敏与内部分发

仓库里只有脱敏模板（`10.0.0.10`、`your_account`、`示例-资产分类`）。真实堡垒机地址、账号、节点名不要提交到本仓库。

团队想共享现成配置，用 `bj setup` 生成后复制 `~/.bj/config`，走私有仓库或内部文档分发。

## 项目级配置

在项目根的 `AGENTS.md` 写一段，这个项目就固定用哪个节点、哪个目录：

```markdown
## 集群
- profile: default
- asset: 10.0.0.10
- account: your_account
- path: /home/your_account/projects/myproj
```

优先级：命令行 `-p` > `AGENTS.md` > 环境变量 `BJ_PROFILE` > `default`。`path` 是 `bj run` 和 `bj submit` 的工作目录。

## 密码

```bash
bj init          # 终端里输两次（不回显），写入系统凭据库
```

**默认输两次**。输错一次的代价不只是重试——会记一次堡垒机失败次数，而 TERM-SSHD 对「认证失败」和「并发」都回 `account is locked`，很容易被带偏。`--no-verify` 可只输一次。

| 平台 | 存储位置 | 说明 |
|---|---|---|
| macOS | 登录 Keychain | `service=bj-bastion`，account 沿用配置里的账号名 |
| Windows | DPAPI 加密文件 `~/.bj/secret-<目标>.dpapi` | 绑定当前 Windows 用户，文件被拷走也解不开 |
| Linux | `secret-tool`（libsecret） | 密码走 stdin，不进 argv |

配置里只留一条 `password_cmd`（把密码输出到 stdout 的命令），登录时由 `bj` 执行。**明文只存在于那一瞬间的进程内存**：不进配置文件、不进命令行参数、不写磁盘、不打日志。

存完会提示「跑 `bj up` 验证」。认证失败就重跑 `bj init` 覆盖，不会产生重复条目。

**不要让 AI 用输入框收密码**——对话里输入的内容会进上下文，等于明文留痕。`bj init` 检查 `sys.stdin.isatty()`，非交互环境（管道、脚本、AI 执行器）直接拒绝，所以这一步物理上只能由你本人完成。

从已有密码文件迁移：`bj init --from-file ~/旧密码文件`（迁完建议删掉原文件）。长期使用 600 权限文件也可以，配置写 `password_file = ~/.bj/secret`。

## 平台与后端

两个后端干同一件事：持有持久 pty、替人在菜单里按键。`BJ_BACKEND=pty|tmux` 可强制，切目标时会自动关掉另一后端的会话。

| 后端 | 依赖 | 适用 |
|---|---|---|
| `tmux` | tmux + expect 二进制 | macOS / Linux / WSL2（默认，最成熟） |
| `pty` | 纯 Python；Windows 需 `pywinpty` | 无 tmux 的环境；Windows 原生（默认） |

| 平台 | 状态 | 说明 |
|---|---|---|
| macOS | 完整支持 | 默认 tmux 后端，密码走 Keychain |
| Linux | 完整支持 | 默认 tmux 后端，密码走 `secret-tool` / 600 文件 |
| Windows 原生 | 支持（pty 后端） | `pip install pywinpty`，Win10 1809+ 自带 ConPTY |
| Windows + WSL2 | 支持（tmux 后端） | 更成熟，推荐给重度使用 |

**Windows 不需要 WSL**：

```powershell
pip install pywinpty
git clone git@github.com:seqyuan/bj-bastion.git
cd bj-bastion
python bj doctor
```

配置和凭据放在 `%USERPROFILE%\.bj\`。

两处如实说明：`pty` 后端在 macOS 上用同一份 Python 代码验证通过，Windows 的 ConPTY 分支按 `pywinpty` 接口实现、**未在真机验证**；`pty` 后端也不支持 `bj attach`（没有 tmux 那样的多客户端接管），全屏交互程序请用 tmux 后端或本地终端。

## 为什么其他工具不行

| 方案 | 机制 | 为什么卡住 |
|---|---|---|
| `ProxyJump` / `sshpass` / `ProxyCommand` | SSH 层转发 | 堡垒机在 sshd 之上加了应用层菜单，不是 TCP 跳板 |
| VSCode Remote-SSH / JetBrains Gateway | 远端落 server，走 SSH stdio 跑 RPC | 需要一条直达目标的 SSH 通道 |
| Xshell / SecureCRT / MobaXterm | 自研 SSH2 协议栈 + 跳板链 | 协议栈再完整也过不了服务端菜单；首跳仍需人工点 |
| `ssh -L` / `-D` 端口转发 | SSH channel | 堡垒机通常关闭 `AllowTcpForwarding`，本地能 listen 但发不出数据 |

结论：这类堡垒机只留下**一条 shell 通道**可用，自动化只能围绕它做。

## 设计笔记

1. **序号是易失事实，名字是持久事实。** 菜单序号随运维增删节点变化，甚至同一序号在不同节点指向完全不同的账号。配置只存名字，登录前现算序号并缓存一天。
2. **就绪判定不能依赖 PS1。** 先 5 秒内认常见提示符走快路径，认不出就反复发 `echo __BJRDY_<随机>__`，标记出现即代表 shell 在跑。用了哪条路径记进缓存，`bj status` 可见。
3. **操作对象是 pty，不是数据流。** 所以必须读"屏幕"而不是读 stdout——ssh 的 stdout 是一个终端，不是一个管道。
4. **凭据不进 argv。** 只有 macOS 的 `security add-generic-password` 受限于命令接口，写入瞬间在 argv 里出现（毫秒级、本机单用户、仅在你亲自执行 `bj init` 时）。Windows DPAPI 与 Linux `secret-tool` 都走 stdin。

## 已知限制

- 命令跑在登录节点，不是计算节点。算力任务需 `qsub`。
- 本地会话断开，前台进程即丢失。长任务请 `nohup` 或 `bj serve`。
- 会话空闲会被堡垒机掐断，`bj sh` 会自动重连。
- 堡垒机限制并发会话，`bj` 切目标时会自动关闭其它会话。
- 单行输出超过终端宽度会折行；超长输出建议重定向到远端文件再 `pull`。
- 不支持多行命令，复杂逻辑请落成本地脚本用 `bj run`。

## License

MIT
