#!/bin/sh
set -eu
appdir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -d "$appdir/runtime" ]; then
    export AIX_REMOTE_RUNTIME_DIR="$appdir/runtime"
fi
exec /usr/bin/python3 "$appdir/launch.py" "$@"
