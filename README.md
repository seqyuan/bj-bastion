# bj — 透过交互式菜单堡垒机操作集群

很多单位的堡垒机不是标准 SSH 跳板：`ssh` 登录后要先在一个 TUI 菜单里选「资产分类 → 目标节点 → 登录账号」，选完才给 shell。这一个应用层菜单把常见工具全部挡住了。

`bj` 用 tmux 持有一个持久 pty、expect 自动过菜单、`send-keys` 注入命令、`capture-pane` 取回输出，从而让"在本地像操作一台机器一样操作集群"重新变得可行。

## 为什么其他方案不行

| 方案 | 机制 | 为什么卡住 |
|---|---|---|
| `ProxyJump` / `sshpass` / `ProxyCommand` | SSH 层转发 | 堡垒机在 sshd 之上加了应用层菜单，不是 TCP 跳板 |
| VSCode Remote-SSH / JetBrains Gateway | 远端落 server，走 SSH stdio 跑 RPC | 需要一条直达目标的 SSH 通道 |
| Xshell / SecureCRT / MobaXterm | 自研 SSH2 协议栈 + 跳板链 | 协议栈再完整也过不了服务端菜单；首跳仍需人工点 |
| `ssh -L` / `-D` 端口转发 | SSH channel | 多数堡垒机直接关闭 `AllowTcpForwarding`，本地能 listen 但发不出数据 |

同类桌面工具（例如 [wisp-science](https://github.com/xuzhougeng/wisp-science)）的 SSH 部分其实就是调系统 `ssh`，所以能力上限一样。

**唯一的自动化通路是 shell 通道本身**，这正是 `bj` 做的事。

## 特性

- **记录名字，不记序号**：菜单重排、增删节点都不影响；序号在每次登录前动态解析并缓存
- **不依赖提示符外观**：`PS1` 是 `$`、`#`、`%`、`❯`、带颜色、多行甚至为空，都能正确判定登录就绪
- **密码存系统凭据库**：macOS Keychain，不进配置文件、不进命令行参数、不落盘
- **文件传输可靠**：base64 分块 + md5 校验 + 失败自动重试
- **多目标 / 项目级配置**：同一堡垒机上的多个节点，按项目切换，项目目录跟着走

## 平台支持

`bj` 有两个可切换的后端，干的同一件事：持有一个持久 pty、替人在菜单里按键。

| 后端 | 依赖 | 适用 |
|---|---|---|
| `tmux` | tmux + expect 二进制 | macOS / Linux / WSL2（默认，最成熟） |
| `pty` | 纯 Python；Windows 需 `pywinpty` | 无 tmux 的环境；Windows 原生（默认） |

用 `BJ_BACKEND=pty` 或 `BJ_BACKEND=tmux` 强制指定。两者可以混用，切目标时会自动关掉另一后端的会话。

| 平台 | 状态 | 说明 |
|---|---|---|
| macOS | 完整支持 | 默认 tmux 后端；密码走 Keychain |
| Linux | 完整支持 | 默认 tmux 后端；密码走 `secret-tool` / `pass` / 600 文件 |
| Windows 原生 | 支持（pty 后端） | 需要 `pip install pywinpty`，Windows 10 1809+ 自带 ConPTY |
| Windows + WSL2 | 支持（tmux 后端） | 更成熟，推荐给重度使用 |

### Windows 用户

不需要 WSL。装好 Python 后：

```powershell
pip install pywinpty
git clone git@github.com:seqyuan/bj-bastion.git
cd bj-bastion
python bj doctor
```

原生 Windows 下自动走 pty 后端（ConPTY），配置和凭据放在 `%USERPROFILE%\.bj\`。密码用 `password_file`（600 等效）或自备读取命令填进 `password_cmd`。

`pty` 后端在 macOS 上用同一份 Python 代码跑通（`pty.openpty` 与 `winpty.PtyProcess` 接口对应）；Windows 的 ConPTY 分支按 pywinpty 接口实现，未在真机验证。遇到问题可切到 WSL2 + tmux 后端。

精度损失一处要说清：`pty` 后端不支持 `bj attach`（没有 tmux 那样的多客户端接管），全屏交互程序请在 tmux 后端或本地终端里用。

## 安装

```bash
git clone git@github.com:seqyuan/bj-bastion.git
cd bj-bastion
./install.sh
```

依赖：`tmux`、`expect`（macOS 自带）、`python3`。

在 `~/.ssh/config` 配好堡垒机别名，对应配置文件里的 `host`：

```
Host bastion
    Hostname bastion.example.com
    Port 22
    User your_domain_account
```

## 首次使用

不用手写配置文件，一条命令搞定（`bj setup` 会写入 `~/.ssh/config` 和 `~/.bj/config`，已存在则跳过）：

```bash
bj setup --host bastion --hostname 203.0.113.9 --port 22 --user your_domain_account
bj init                      # 终端里输密码（不回显），存入 Keychain
bj doctor                    # 确认依赖和配置都齐了
```

`setup` 会先对目标做一次真实连接，按服务端报的 `Their offer:` 逐项补齐老算法，写进 `~/.ssh/config`：

- 老服务器（只提供 `ssh-rsa` 主机密钥、`diffie-hellman-group14-sha1`、`hmac-sha1` 之类）→ 自动生成 `HostKeyAlgorithms +ssh-rsa` 等参数。新客户端（OpenSSH 8.8+）默认已禁用这些，不补就协商失败。
- 客户端已彻底移除的算法（如 `ssh-dss`）会被自动丢弃，否则会得到 `Bad key types`。
- 判定依据不是版本号，而是**能否走到认证阶段**——只有出现 `Permission denied` 才算算法协商成功。堡垒机常用自研 sshd，banner 五花八门，靠版本猜不准。
- 不想探测加 `--no-probe`。

```
Host bastion
    Hostname 203.0.113.9
    Port 22
    User your_domain_account
    HostKeyAlgorithms +ssh-rsa
```

然后探测堡垒机的三级菜单，把候选里的**名字**填进 `~/.bj/config`：

```bash
bj probe 0                                              # 资产分类
bj probe 1 --class '示例-资产分类'                        # 目标节点
bj probe 2 --class '示例-资产分类' --asset '10.0.0.10'    # 登录账号
```

```bash
bj up
bj sh 'hostname; qstat -u $USER'
```

## 命令

| 命令 | 作用 |
|---|---|
| `bj list` | 列出配置的目标 |
| `bj up` / `reconnect` / `down` / `status` / `attach` | 连接管理，`attach` 用于全屏交互程序 |
| `bj probe <0\|1\|2> [--class ..] [--asset ..]` | 分级探测菜单候选，输出 JSON |
| `bj init` | 把密码存入系统凭据库 |
| `bj sh '命令' [--timeout 60]` | 执行单行命令，返回 stdout 与退出码 |
| `bj run 脚本 [参数...]` | 上传并执行，`.sh`/`.py` 自动选解释器 |
| `bj submit 脚本 [--dir 目录]` | 上传并 `qsub` 提交，`--dry-run` 可先演 |
| `bj push` / `pull` / `edit` / `ls` / `find` | 文件往返与查找 |
| `bj serve start 名称 端口 '命令'` | 远端 `nohup` 常驻，返回可访问地址 |
| `bj mon '命令' 间隔` | 循环刷新 |
| `bj -p 目标 ...` | 切换目标 |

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

## 关于密码

推荐 `bj init`：`getpass` 交互读取，写入 macOS Keychain，配置里只留读取命令：

```
password_cmd = security find-generic-password -w -s bj-bastion -a your_account
```

登录时 `expect` 直接执行这条命令取密码，**明文只在 expect 进程内存里**：不进配置文件、不进 argv、不写磁盘、不打日志。

非 macOS 可填任意输出密码到 stdout 的命令（`secret-tool lookup`、`pass show`、`op read` 等）。也支持退化为 600 权限的密码文件：

```
password_file = ~/.bj/secret
```

## 设计笔记

1. **序号是易失事实，名字是持久事实。** 菜单序号会随运维增删节点变化，甚至同一个序号在不同节点上指向完全不同的账号。所以配置里只存名字，登录前现算序号并缓存一天。
2. **就绪判定不能依赖 PS1。** 先 5 秒内认常见提示符走快路径，认不出就反复发 `echo __BJRDY_<随机>__`，标记出现即代表 shell 在跑。用了哪条路径会记进缓存，`bj status` 可见。
3. **对象是 pty 不是数据流。** 这也是为什么必须用 `capture-pane` 读屏幕而不是读 stdout：ssh 的 stdout 是一个终端，不是一个管道。

## 已知限制

- 命令跑在登录节点，不是计算节点。算力任务需 `qsub`。
- 本地 tmux 会话断开，前台进程即丢失。长任务请 `nohup` 或 `bj serve`。
- 会话空闲会被堡垒机掐断，`bj sh` 会自动重连。
- 多数堡垒机限制并发会话，`bj` 切目标时会自动关闭其它会话。
- 单行输出超过 pane 宽度会折行；超长输出建议重定向到远端文件再 `pull`。
- 不支持多行命令，复杂逻辑请落成本地脚本用 `bj run`。

## License

MIT
