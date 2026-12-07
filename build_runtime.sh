#!/bin/sh
# Builds the Linux x11 runtime (bin/runtime_linux_x11). Linux counterpart of build_runtime.bat.
# Uses the GCC that Install.sh put in gcc/, else the system gcc.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
CC=gcc/bin/x86_64-conda-linux-gnu-gcc
[ -x "$CC" ] || CC=gcc
PY=./python/bin/python3
[ -x "$PY" ] || PY=python3
exec "$PY" switchrecomp.py --build-runtime --target linux --backend x11 --cc "$CC"
