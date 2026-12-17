#!/bin/sh
# One encrypted database dump and object archive a day in /backups; `backup.sh now` makes one and exits.
set -eu
umask 077

encrypt() { openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:BACKUP_PASSPHRASE; }

backup_once() {
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  pg_dump -h db -U av_user -d aether_vault --format=custom -f /tmp/db.dump
  encrypt < /tmp/db.dump > "/backups/$stamp.db.dump.enc"
  rm -f /tmp/db.dump
  tar -C /vault -cf - . | gzip | encrypt > "/backups/$stamp.objects.tar.gz.enc"
  find /backups -name '*.enc' -mtime +"${BACKUP_KEEP_DAYS:-30}" -delete
  echo "backup $stamp written"
}

if [ "${1:-}" = now ]; then
  backup_once
  exit 0
fi
while true; do
  backup_once || echo "backup failed" >&2
  sleep 86400
done
