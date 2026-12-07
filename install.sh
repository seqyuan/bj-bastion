#!/usr/bin/env bash
# bj 安装脚本：把 bj 和 login.exp 放到固定位置
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="${BJ_BIN_DIR:-$HOME/.local/bin}"
CONF_DIR="$HOME/.bj"

mkdir -p "$BIN_DIR" "$CONF_DIR"

install -m 755 "$HERE/bj"        "$BIN_DIR/bj"
install -m 755 "$HERE/bj_mcp.py" "$BIN_DIR/bj-mcp"
install -m 755 "$HERE/login.exp" "$CONF_DIR/login.exp"

if [ -f "$CONF_DIR/config" ]; then
    echo "已存在 $CONF_DIR/config，保留不动"
else
    install -m 600 "$HERE/config.example" "$CONF_DIR/config"
    echo "已生成 $CONF_DIR/config，请按实际环境修改"
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "提示：$BIN_DIR 不在 PATH 里，请自行加入" ;;
esac

echo
echo "安装完成。下一步："
echo "  1. 在 ~/.ssh/config 里配好堡垒机别名（对应 config 里的 host）"
echo "  2. bj init                  # 交互式输入密码，存入系统凭据库"
echo "  3. bj probe 0               # 探测第一级菜单候选"
echo "  4. bj up                    # 登录"
echo
echo "可选：把 bj 挂成 MCP server（给 Cursor / Claude Desktop 等客户端用）"
echo "  $BIN_DIR/bj-mcp              # 零第三方依赖，配置见仓库 MCP.md"
