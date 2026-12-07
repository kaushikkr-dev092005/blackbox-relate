#!/usr/bin/env sh
# Thin wrapper; the logic is in verify_all.py so it behaves the same on Windows, macOS and Linux.
exec python3 "$(dirname "$0")/verify_all.py" "$@"
