#!/bin/sh
# Installs Islet for the current user. No root needed. See README.md for what it changes.
cd "$(dirname "$0")" && exec /usr/bin/python3 -m islet install "$@"
