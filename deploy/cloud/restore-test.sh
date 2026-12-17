#!/usr/bin/env sh
# Restores the newest backup into a throwaway database. Only a success is recorded for `av owner launch-check`.
set -eu
cd "$(dirname "$0")"
compose() { docker compose -f docker-compose.cloud.yml "$@"; }

compose run --rm backup now
compose run --rm --entrypoint sh backup -ec '
  dump="$(ls -1 /backups/*.db.dump.enc | tail -n 1)"
  objects="$(ls -1 /backups/*.objects.tar.gz.enc | tail -n 1)"
  openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_PASSPHRASE < "$dump" > /tmp/db.dump
  dropdb -h db -U av_user --if-exists restore_test
  createdb -h db -U av_user restore_test
  pg_restore -h db -U av_user -d restore_test --exit-on-error /tmp/db.dump
  psql -h db -U av_user -d restore_test -tAc "select version_num from alembic_version"
  dropdb -h db -U av_user restore_test
  openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_PASSPHRASE < "$objects" | gzip -d | tar -tf - > /dev/null
'
compose exec -T engine touch /data/restore-tested
echo "Restore test passed."
