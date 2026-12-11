#!/bin/sh
# Dump the database of the compose stack. Usage: backup.sh <file>
set -eu
docker compose exec -T postgres sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$1"
echo "wrote $1 ($(wc -c < "$1") bytes)"
