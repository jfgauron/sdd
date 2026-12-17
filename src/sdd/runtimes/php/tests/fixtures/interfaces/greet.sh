#!/bin/sh
# The program of tool.spec.yaml.
[ $# -eq 1 ] || { echo "usage: greet.sh NAME" >&2; exit 2; }
[ "$1" != bad ] || { printf BAD_WORD >&2; exit 1; }
[ "$ROLE" != guest ] || { printf NOT_ALLOWED >&2; exit 1; }
[ "$1" != crash ] || exit 3
[ -z "$LOG" ] || { mkdir -p log && echo "$1" > "log/$1.txt"; }
[ "$1" != late ] || { printf NOT_ALLOWED >&2; exit 1; }
echo "${GREETING:-Hello}, $1!"
