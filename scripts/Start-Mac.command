#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
for py in python3.12 python3.13 python3.14 python3.11 python3; do
    if command -v "$py" >/dev/null && "$py" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        exec "$py" -I -B mac_start.py
    fi
done
echo '请使用已安装的 Python 3.11 或更高版本。' >&2
exit 2
