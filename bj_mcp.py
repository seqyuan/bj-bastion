#!/usr/bin/env python3
"""bj-mcp —— 把 bj CLI 薄包装成 MCP stdio server（零第三方依赖）。

设计边界（重要）：
  MCP 只替换「执行层」，不替换「编排层」。首次配置、菜单选择、密码输入
  仍由 skill / 用户在终端完成（bj setup / bj init / bj probe）。
  MCP 不接触密码，也拿不到密码。

它相比直接跑 bj 多做的三件事：
  1. 结构化工具 schema —— bash 能力弱的客户端（Cursor / Claude Desktop）也能调用；
  2. 跨进程串行锁 —— 多个客户端同时连时，不会互相踢掉堡垒机唯一会话；
  3. 审计日志 —— ~/.bj/mcp-audit.jsonl 记录每次调用与退出码。

协议：MCP 2025-06-18 / 2024-11-05，stdio 换行分隔 JSON-RPC 2.0。
所有日志写 stderr，stdout 只输出 MCP 消息。
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time

VERSION = "1.1.0"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = PROTOCOLS[0]
HOME = os.path.expanduser("~")
BJ_DIR = os.path.join(HOME, ".bj")
AUDIT_PATH = os.path.join(BJ_DIR, "mcp-audit.jsonl")
LOCK_PATH = os.path.join(BJ_DIR, "mcp.lock")
MAX_OUTPUT = 60000          # 单次工具返回给模型的最大字符数
DEFAULT_TIMEOUT = 180       # 本地 subprocess 超时（秒）


def log(msg):
    print(f"[bj-mcp] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- bj 定位

def find_bj_script():
    """返回 bj 主脚本路径。始终用当前 Python 解释器执行，Windows 上也能跑。

    优先级：BJ_SCRIPT 环境变量 > ~/.local/bin/bj > PATH 里的 bj > 仓库同目录。
    """
    p = os.environ.get("BJ_SCRIPT")
    if p and os.path.isfile(p):
        return os.path.abspath(p)
    local = os.path.join(HOME, ".local", "bin", "bj")
    if os.path.isfile(local):
        return local
    which = shutil.which("bj")
    if which and os.path.isfile(which):
        return os.path.abspath(which)
    sibling = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bj")
    if os.path.isfile(sibling):
        return sibling
    raise RuntimeError(
        "找不到 bj 主程序。先跑仓库的 install.sh，或设置环境变量 BJ_SCRIPT 指向 bj 文件"
    )


BJ_SCRIPT = None


# ---------------------------------------------------------------- 跨进程锁
# 堡垒机同一账号只允许一条会话。多个 MCP 客户端 / skill 同时操作时，
# 必须排它，否则第二条连接会静默 EOF 或触发 account is locked。

class CrossProcessLock:
    def __init__(self, path, timeout=90):
        self.path = path
        self.timeout = timeout
        self.fh = None
        self._thread_lock = threading.Lock()
        self._local = False

    def acquire(self):
        self._thread_lock.acquire()
        self._local = True
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self.fh = open(self.path, "a+")
            if os.name == "posix":
                import fcntl
                deadline = time.time() + self.timeout
                while True:
                    try:
                        fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        return True
                    except BlockingIOError:
                        if time.time() >= deadline:
                            raise TimeoutError("等待其它 bj 会话释放锁超时（90s）")
                        time.sleep(0.2)
            else:
                # Windows：msvcrt.locking 需要文件非空；失败时退化为进程内串行，
                # 跨进程冲突由 bj 自身的 close_others 兜底。
                try:
                    import msvcrt
                    self.fh.write("0")
                    self.fh.flush()
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                except Exception:
                    pass
                return True
        except Exception:
            self._thread_lock.release()
            self._local = False
            raise

    def release(self):
        try:
            if self.fh:
                if os.name == "posix":
                    import fcntl
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
                else:
                    try:
                        import msvcrt
                        self.fh.seek(0)
                        msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
                    except Exception:
                        pass
                self.fh.close()
        except Exception:
            pass
        self.fh = None
        if self._local:
            self._thread_lock.release()
            self._local = False


LOCK = CrossProcessLock(LOCK_PATH)


# ---------------------------------------------------------------- 审计

SENSITIVE = ("password", "secret", "token", "credential", "passwd", "pw")


def redact(obj):
    if isinstance(obj, dict):
        return {k: ("***" if any(s in k.lower() for s in SENSITIVE) else redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str) and len(obj) > 500:
        return obj[:500] + "…(截断)"
    return obj


def audit(tool, args, rc, duration_ms, error=""):
    try:
        os.makedirs(BJ_DIR, exist_ok=True)
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "tool": tool,
            "args": redact(args or {}),
            "rc": rc,
            "duration_ms": duration_ms,
        }
        if error:
            rec["error"] = error[:300]
        with open(AUDIT_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        try:
            os.chmod(AUDIT_PATH, 0o600)
        except OSError:
            pass
    except OSError:
        pass


# ---------------------------------------------------------------- 调用 bj

def run_bj(profile, rest, timeout=DEFAULT_TIMEOUT):
    """执行一条 bj 子命令，返回 (rc, stdout, stderr)。全部用参数列表，不经 shell。"""
    cmd = [sys.executable, BJ_SCRIPT]
    if profile:
        cmd += ["-p", profile]
    cmd += [str(x) for x in rest]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"bj 本地执行超时（{timeout}s），命令可能仍在远端运行"
    except OSError as e:
        return 125, "", f"无法启动 bj: {e}"


def clip(text):
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n…（输出已截断，共 {len(text)} 字符）"
    return text


def result(tool, args, rc, out, err, t0, extra=None):
    duration = int((time.time() - t0) * 1000)
    ok = rc == 0
    payload = {
        "ok": ok,
        "tool": tool,
        "profile": args.get("profile") or "default",
        "rc": rc,
        "stdout": clip(out),
        "stderr": clip(err),
        "duration_ms": duration,
    }
    if extra:
        payload.update(extra)
    audit(tool, args, rc, duration, "" if ok else (err or out)[:300])
    human = out if ok else (out + "\n" + err).strip()
    if not human:
        human = "（无输出）" if ok else f"执行失败（rc={rc}）"
    return {
        "content": [{"type": "text", "text": clip(human)}],
        "structuredContent": payload,
        "isError": not ok,
    }


def need(args, *keys):
    missing = [k for k in keys if not args.get(k)]
    if missing:
        raise ValueError("缺少必需参数: " + ", ".join(missing))


# ---------------------------------------------------------------- 工具实现
# 每个工具 = 一次 bj 调用。会话、菜单、密码、重连全部由 bj 负责。

def tool_status(a):
    rc, out, err = run_bj(a.get("profile"), ["health"], timeout=30)
    return rc, out, err


def tool_profiles(a):
    rc, out, err = run_bj(None, ["list"], timeout=30)
    return rc, out, err


def tool_exec(a):
    need(a, "command")
    if "\n" in a["command"]:
        raise ValueError("command 只能是单行；多行逻辑请用 bj_run 上传脚本")
    t = int(a.get("timeout") or 120)
    rc, out, err = run_bj(a.get("profile"), ["sh", a["command"], "--timeout", t],
                          timeout=t + 60)
    return rc, out, err


def tool_run(a):
    need(a, "script")
    t = int(a.get("timeout") or 600)
    rest = ["run", a["script"], *a.get("args", []), "--timeout", t]
    rc, out, err = run_bj(a.get("profile"), rest, timeout=t + 60)
    return rc, out, err


def tool_submit(a):
    need(a, "script")
    rest = ["submit", a["script"]]
    if a.get("dir"):
        rest += ["--dir", a["dir"]]
    if a.get("dry_run"):
        rest += ["--dry-run"]
    rest += ["--timeout", int(a.get("timeout") or 120)]
    rc, out, err = run_bj(a.get("profile"), rest, timeout=180)
    return rc, out, err


def tool_jobs(a):
    action = a.get("action") or "qstat"
    if action == "qstat":
        cmd = "qstat -u $USER" + (" " + a["extra"] if a.get("extra") else "")
    elif action == "qhost":
        cmd = "qhost" + (" " + a["extra"] if a.get("extra") else "")
    else:
        raise ValueError("action 只能是 qstat / qhost；其它 SGE 操作请用 bj_exec")
    rc, out, err = run_bj(a.get("profile"), ["sh", cmd, "--timeout", 60], timeout=90)
    return rc, out, err


def tool_put(a):
    need(a, "local", "remote")
    rc, out, err = run_bj(a.get("profile"), ["push", a["local"], a["remote"]], timeout=300)
    return rc, out, err


def tool_get(a):
    need(a, "remote", "local")
    rc, out, err = run_bj(a.get("profile"), ["pull", a["remote"], a["local"]], timeout=300)
    return rc, out, err


def tool_find(a):
    need(a, "name")
    rest = ["find", a["name"]]
    if a.get("path"):
        rest.append(a["path"])
    rc, out, err = run_bj(a.get("profile"), rest, timeout=150)
    return rc, out, err


def tool_serve(a):
    need(a, "action")
    action = a["action"]
    if action not in ("start", "stop", "list", "log"):
        raise ValueError("action 只能是 start / stop / list / log")
    rest = ["serve", action]
    if action in ("stop", "log") and not a.get("name"):
        raise ValueError("stop / log 需要 name")
    if action == "start" and not (a.get("name") and a.get("port")):
        raise ValueError("start 需要 name 和 port")
    if a.get("name"):
        rest.append(a["name"])
    if a.get("port"):
        rest.append(str(a["port"]))
    if a.get("command"):
        rest.append(a["command"])
    rc, out, err = run_bj(a.get("profile"), rest, timeout=90)
    return rc, out, err


def tool_reconnect(a):
    rc, out, err = run_bj(a.get("profile"), ["reconnect"], timeout=240)
    return rc, out, err


def tool_probe(a):
    level = int(a.get("level", 0))
    if level not in (0, 1, 2):
        raise ValueError("level 只能是 0/1/2（资产分类 / 目标资产 / 登录账号）")
    rest = ["probe", level]
    if a.get("class"):
        rest += ["--class", a["class"]]
    if a.get("asset"):
        rest += ["--asset", a["asset"]]
    rc, out, err = run_bj(a.get("profile"), rest, timeout=180)
    return rc, out, err


HANDLERS = {
    "bj_status": tool_status,
    "bj_profiles": tool_profiles,
    "bj_exec": tool_exec,
    "bj_run": tool_run,
    "bj_submit": tool_submit,
    "bj_jobs": tool_jobs,
    "bj_put": tool_put,
    "bj_get": tool_get,
    "bj_find": tool_find,
    "bj_serve": tool_serve,
    "bj_reconnect": tool_reconnect,
    "bj_probe": tool_probe,
}

P = lambda desc, type_="string": {"type": type_, "description": desc}


def schema(props, required=()):
    return {"type": "object", "properties": props,
            "required": list(required), "additionalProperties": False}


PROFILE = P("目标名，对应 ~/.bj/config 里的段名；不填则由 AGENTS.md / BJ_PROFILE / default 决定")

TOOLS = [
    {
        "name": "bj_status",
        "title": "集群连接状态",
        "description": "检查堡垒机会话健康状态（ok 存活 / busy 远端忙 / dead 僵死或断开）。"
                       "不主动登录，开销极小。开始工作前先调它；state=dead 时 bj 会自动重连。",
        "inputSchema": schema({"profile": PROFILE}),
    },
    {
        "name": "bj_profiles",
        "title": "列出已配置目标",
        "description": "列出 ~/.bj/config 里所有目标及其资产分类、节点、账号、工作目录。"
                       "用于确认该用哪个 profile，不连接堡垒机。",
        "inputSchema": schema({}),
    },
    {
        "name": "bj_exec",
        "title": "在集群执行单行命令",
        "description": "在远端登录节点执行一条 shell 命令，返回 stdout 与退出码。"
                       "只接受单行；多行逻辑先用 bj_put 上传脚本再 bj_run。"
                       "命令会在远端真实执行，涉及删除/覆盖的操作应先让用户确认。"
                       "会话断开会自动重连；远端正跑长任务时不会误杀会话。",
        "inputSchema": schema({
            "command": P("要执行的单行 shell 命令，如 'hostname; whoami' 或 'qstat -u $USER'"),
            "profile": PROFILE,
            "timeout": P("远端命令超时秒数，默认 120；长任务请加大", "integer"),
        }, ("command",)),
    },
    {
        "name": "bj_run",
        "title": "上传并执行脚本",
        "description": "把本地脚本上传到远端 ~/.bj_run/ 并执行，按扩展名自动选解释器"
                       "（.sh/.py/.r/.pl）。工作目录取 profile 的 path 或项目 AGENTS.md。",
        "inputSchema": schema({
            "script": P("本地脚本路径"),
            "args": {"type": "array", "items": {"type": "string"},
                     "description": "传给脚本的参数列表"},
            "profile": PROFILE,
            "timeout": P("超时秒数，默认 600", "integer"),
        }, ("script",)),
    },
    {
        "name": "bj_submit",
        "title": "投递 qsub 作业",
        "description": "上传脚本并 qsub 提交到 SGE，打印作业号。先用 dry_run=true 演一遍。"
                       "算力任务必须走这里，不能直接 ssh 到计算节点。",
        "inputSchema": schema({
            "script": P("本地作业脚本路径"),
            "dir": P("远端提交目录，默认取 profile 的 path"),
            "dry_run": P("true 时只打印将要执行的命令，不真正提交", "boolean"),
            "profile": PROFILE,
            "timeout": P("超时秒数，默认 120", "integer"),
        }, ("script",)),
    },
    {
        "name": "bj_jobs",
        "title": "查看 SGE 作业与节点",
        "description": "查询作业队列（qstat -u $USER）或节点状态（qhost）。"
                       "其它 SGE 操作（qdel、qalter 等）用 bj_exec。",
        "inputSchema": schema({
            "action": P("qstat（默认，看作业）或 qhost（看节点）"),
            "extra": P("追加给命令的额外参数，如 '-j 12345'"),
            "profile": PROFILE,
        }),
    },
    {
        "name": "bj_put",
        "title": "上传文件到集群",
        "description": "上传本地文件到远端，带 md5 校验，失败自动重试。",
        "inputSchema": schema({
            "local": P("本地文件路径"),
            "remote": P("远端目标路径"),
            "profile": PROFILE,
        }, ("local", "remote")),
    },
    {
        "name": "bj_get",
        "title": "从集群下载文件",
        "description": "把远端文件下载到本机，按长度校验。大文件建议先在远端切分。",
        "inputSchema": schema({
            "remote": P("远端文件路径"),
            "local": P("本地保存路径"),
            "profile": PROFILE,
        }, ("remote", "local")),
    },
    {
        "name": "bj_find",
        "title": "在集群查找文件",
        "description": "远端 find，按名字模糊匹配，最多返回 60 条，含时间、大小、路径。",
        "inputSchema": schema({
            "name": P("文件名模式，如 '*.R'"),
            "path": P("起始目录，默认 ~"),
            "profile": PROFILE,
        }, ("name",)),
    },
    {
        "name": "bj_serve",
        "title": "管理远端常驻服务",
        "description": "在登录节点启停常驻 HTTP 服务（nohup 托管）。start 返回可直连的 http://<addr>:<port>/。"
                       "本机与节点网段连通时可直接用浏览器访问；不要试图用 SSH 端口转发。",
        "inputSchema": schema({
            "action": P("start / stop / list / log"),
            "name": P("服务名（stop 与 log 必需，start 必需）"),
            "port": P("端口（start 必需）", "integer"),
            "command": P("启动命令；不填则默认 python3 -m http.server <port>"),
            "profile": PROFILE,
        }, ("action",)),
    },
    {
        "name": "bj_reconnect",
        "title": "强制重连堡垒机",
        "description": "强制断开并重新登录，同时刷新菜单名字→序号缓存。"
                       "仅在确认会话卡死、或菜单增删节点后使用；会中断远端前台进程。",
        "inputSchema": schema({"profile": PROFILE}),
    },
    {
        "name": "bj_probe",
        "title": "探测堡垒机菜单候选",
        "description": "首次配置时逐级列出菜单候选（返回 JSON）：0 资产分类 / 1 目标资产 / 2 登录账号。"
                       "只记名字，不要记序号 —— 序号会随节点增删变化。"
                       "注意：探测会占用一次会话，需串行执行。",
        "inputSchema": schema({
            "level": P("0/1/2 级菜单", "integer"),
            "class": P("已选定的资产分类名（level>=1 时用）"),
            "asset": P("已选定的目标资产名（level=2 时用）"),
            "profile": PROFILE,
        }),
    },
]


# ---------------------------------------------------------------- JSON-RPC

def send(msg):
    data = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.buffer.write(data.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def reply(req_id, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": req_id}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    send(msg)


ERR = {
    "parse": (-32700, "Parse error"),
    "request": (-32600, "Invalid Request"),
    "method": (-32601, "Method not found"),
    "params": (-32602, "Invalid params"),
    "internal": (-32603, "Internal error"),
}


def jerr(kind, message=None, data=None):
    code, default = ERR[kind]
    e = {"code": code, "message": message or default}
    if data is not None:
        e["data"] = data
    return e


def initialize(params):
    requested = (params or {}).get("protocolVersion") or DEFAULT_PROTOCOL
    version = requested if requested in PROTOCOLS else DEFAULT_PROTOCOL
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "bj-bastion", "title": "堡垒机集群操作",
                       "version": VERSION},
        "instructions": (
            "通过菜单式堡垒机操作集群。命令在远端登录节点真实执行，破坏性操作需用户确认。"
            "本 server 不管理密码：首次配置（bj setup / bj init / bj probe）由用户在终端完成，"
            "或交给 bastion-cluster skill 引导。同一堡垒机账号只允许一条会话，"
            "本 server 已用跨进程锁串行化所有调用，不要并行发起多个工具调用。"
            "算力任务用 bj_submit 投递 qsub，不要直连计算节点。"
        ),
    }


def call_tool(name, arguments):
    if name not in HANDLERS:
        return None, jerr("params", f"Unknown tool: {name}")
    args = arguments or {}
    t0 = time.time()
    try:
        LOCK.acquire()
    except TimeoutError as e:
        audit(name, args, 126, int((time.time() - t0) * 1000), str(e))
        return {
            "content": [{"type": "text", "text": str(e) + "；请稍后重试"}],
            "isError": True,
        }, None
    try:
        try:
            rc, out, err = HANDLERS[name](args)
        except (ValueError, TypeError) as e:
            audit(name, args, 2, int((time.time() - t0) * 1000), str(e))
            return {
                "content": [{"type": "text", "text": f"参数错误: {e}"}],
                "isError": True,
            }, None
        except Exception as e:  # noqa: BLE001 - 工具边界需要兜底
            log(f"tool {name} 异常: {e}")
            audit(name, args, 1, int((time.time() - t0) * 1000), str(e))
            return {
                "content": [{"type": "text", "text": f"工具执行异常: {e}"}],
                "isError": True,
            }, None
        return result(name, args, rc, out, err, t0), None
    finally:
        LOCK.release()


def handle(req):
    if not isinstance(req, dict):
        return jerr("request")
    method = req.get("method")
    req_id = req.get("id")
    is_notification = "id" not in req
    params = req.get("params") or {}

    if method in ("notifications/initialized", "notifications/cancelled",
                  "notifications/progress"):
        return None
    if method == "initialize":
        reply(req_id, initialize(params))
        return None
    if method == "ping":
        reply(req_id, {})
        return None
    if method == "tools/list":
        reply(req_id, {"tools": TOOLS})
        return None
    if method == "tools/call":
        name = params.get("name")
        res, err = call_tool(name, params.get("arguments"))
        if err:
            reply(req_id, error=err)
        else:
            reply(req_id, res)
        return None
    if method in ("resources/list", "prompts/list"):
        key = "resources" if method == "resources/list" else "prompts"
        reply(req_id, {key: []})
        return None
    if is_notification:
        return None
    reply(req_id, error=jerr("method", f"Method not found: {method}"))
    return None


def main():
    global BJ_SCRIPT
    try:
        BJ_SCRIPT = find_bj_script()
    except RuntimeError as e:
        log(str(e))
    log(f"启动 bj-mcp {VERSION}，bj={BJ_SCRIPT or '未找到'}，协议={DEFAULT_PROTOCOL}")
    for raw in sys.stdin.buffer:
        try:
            line = raw.decode("utf-8").strip()
            if not line:
                continue
            req = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            send({"jsonrpc": "2.0", "id": None,
                  "error": jerr("parse", str(e))})
            continue
        try:
            handle(req)
        except Exception as e:  # noqa: BLE001
            log(f"处理消息异常: {e}")
            rid = req.get("id") if isinstance(req, dict) else None
            if rid is not None:
                reply(rid, error=jerr("internal", str(e)))


if __name__ == "__main__":
    main()
