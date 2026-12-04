#!/bin/bash
# Installs Islet, checks it and uninstalls it. It changes this user's agents, so it only runs on a
# throwaway machine.
set -ex
[ "$CI" = true ] || { echo "This changes your own settings. It is meant for CI only."; exit 1; }
cd "$(dirname "$0")/.."
mkdir -p ~/.claude
echo '{"theme": "dark"}' > ~/.claude/settings.json
./install.sh --yes --no-autostart
grep -q islet-hook.py ~/.claude/settings.json
test -x ~/.local/bin/islet
~/.local/bin/islet doctor
~/.local/bin/islet uninstall --yes
/usr/bin/python3 -c 'import json, os; assert json.load(open(os.path.expanduser("~/.claude/settings.json"))) == {"theme": "dark"}'
test ! -e ~/.local/bin/islet
test ! -e ~/.codex/hooks.json
test ! -e ~/.config/opencode/plugins/islet.js
