#!/bin/bash
# usage: g.sh <dir> <grep args...>
d="$1"; shift
cd "$d" && grep -rn "$@"
