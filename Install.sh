#!/bin/sh
# SwitchRecomp: downloads what's missing into this folder (no admin rights, nothing goes on the system): SDL2 for the
# tool and GCC (makes recompiled games faster), with tool/get_deps.py. Linux counterpart of Install.bat.
# Python comes from the system: python3 is in almost every distro, otherwise install it with the package manager.
#   ./Install.sh            everything that's missing
#   ./Install.sh sdl|gcc    only that
cd "$(dirname "$(readlink -f "$0")")" || exit 1
PY=""
for p in ./python/bin/python3 python3; do
  if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; then PY=$p; break; fi
done
if [ -z "$PY" ]; then
  echo "Python 3.8 or newer is missing. Install python3 with your distro's package manager, then run Install.sh again."
  exit 1
fi
"$PY" -u -I tool/get_deps.py "$@" || { echo; echo "Something failed. Check the internet connection and run Install.sh again."; exit 1; }
