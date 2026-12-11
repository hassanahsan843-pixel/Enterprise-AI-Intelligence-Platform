#!/bin/sh
# Restore a dump into a NEW database, so a restore never overwrites live data.
# Usage: restore.sh <file> <new database name>
set -eu
docker compose exec -T postgres sh -c "createdb -U \"\$POSTGRES_USER\" '$2'"
docker compose exec -T postgres sh -c "pg_restore --exit-on-error -U \"\$POSTGRES_USER\" -d '$2'" < "$1"
echo "restored into $2"
