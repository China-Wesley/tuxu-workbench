#!/bin/sh
set -eu
cd "$(dirname "$0")"

for candidate in "${TUXU_PYTHON:-}" python3.12 python3.11 python3 python3.13 python3.14; do
    if [ -n "$candidate" ] && command -v "$candidate" >/dev/null 2>&1 &&
        "$candidate" -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 14))'; then
        exec "$candidate" -B tools/start_workbench.py "$@"
    fi
    if [ -n "${TUXU_PYTHON:-}" ]; then break; fi
done
echo "请先安装 Python 3.11–3.14（推荐 3.11 或 3.12），或用 TUXU_PYTHON 指定其可执行文件。" >&2
exit 1
