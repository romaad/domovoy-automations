#!/bin/sh
set -eu
cd "$(dirname "$0")"
set -- -f "$PWD/compose.upstream.yml" -f "$HOME/.config/domovoy/compose.network.yml" "$@"
if [ -f "$HOME/.config/domovoy/upstream.env" ]; then
    set -- --env-file "$HOME/.config/domovoy/upstream.env" "$@"
fi
if [ -f "$PWD/.env" ]; then
    set -- --env-file "$PWD/.env" "$@"
fi
exec docker compose -p domovoy-upstream --project-directory "$PWD" "$@"
