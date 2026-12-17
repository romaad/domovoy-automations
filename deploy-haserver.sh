#!/bin/sh
set -eu
cd "$HOME/code/domovoy-automations"
exec docker compose -p domovoy-upstream --project-directory "$PWD" \
    --env-file "$PWD/.env" --env-file "$HOME/.config/domovoy/upstream.env" \
    -f "$PWD/compose.upstream.yml" -f "$HOME/.config/domovoy/compose.network.yml" "$@"
