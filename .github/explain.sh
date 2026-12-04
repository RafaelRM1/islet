#!/bin/bash
# Puts the end of each failed step's output on the run's public page. Full logs need a GitHub login.
for log in "$RUNNER_TEMP"/*.log; do
  [ -e "$log" ] || continue
  text=$(tr -d '\r\000' < "$log" | tail -c 3500 | sed 's/%/%25/g' | awk '{printf "%s%%0A", $0}')
  echo "::error title=$(basename "$log" .log)::$text"
done
