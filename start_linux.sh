#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$DIR"

# 自动加载 ROS 2 环境（如果本机安装了 ROS 2）
for distro in jazzy humble iron rolling; do
  if [ -f "/opt/ros/${distro}/setup.bash" ]; then
    # shellcheck disable=SC1090
    source "/opt/ros/${distro}/setup.bash"
    break
  fi
done

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DISPLAY="${DISPLAY:-:0}"
if [ -z "${XAUTHORITY:-}" ]; then
  XW_AUTH="$(ls "$XDG_RUNTIME_DIR"/.mutter-Xwaylandauth.* 2>/dev/null | head -1 || true)"
  if [ -n "$XW_AUTH" ]; then
    export XAUTHORITY="$XW_AUTH"
  fi
fi

if [ -n "${ROBOBRIDGE_PYTHON:-}" ] && [ -x "$ROBOBRIDGE_PYTHON" ]; then
  PY="$ROBOBRIDGE_PYTHON"
elif [ -x "$DIR/.venv/bin/python" ]; then
  PY="$DIR/.venv/bin/python"
else
  python3 -m venv "$DIR/.venv"
  "$DIR/.venv/bin/python" -m pip install --upgrade pip
  "$DIR/.venv/bin/python" -m pip install -r "$DIR/requirements.txt"
  PY="$DIR/.venv/bin/python"
fi

# Check for port conflicts before launching
if command -v ss >/dev/null 2>&1; then
  if ss -tln 2>/dev/null | grep -qE ':(18765|18766)\b'; then
    echo "[RoboBridge] 警告: 检测到 18765 或 18766 端口已被占用（可能已有旧 RoboBridge 进程在后台运行）。"
    echo "[RoboBridge] 请先关闭旧进程（如: pkill -f 'python -m robobridge'）后再启动。"
  fi
fi

exec "$PY" -m robobridge "$@"
