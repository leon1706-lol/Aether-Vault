#!/usr/bin/env sh
# Writes random passwords into .env and starts the stack. Safe to run again: set values are never replaced.
set -eu
cd "$(dirname "$0")"
umask 077
[ -f .env ] || cp .env.example .env
chmod 600 .env

fill() {  # NAME: a random value when the line is empty
  if grep -q "^$1=$" .env; then
    value="$(openssl rand -hex 32)"
    sed "s|^$1=$|$1=$value|" .env > .env.new && mv .env.new .env
  fi
}
for name in POSTGRES_PASSWORD AV_APP_PASSWORD AV_SECRET_KEY BACKUP_PASSPHRASE; do fill "$name"; done

compose() { docker compose -f docker-compose.cloud.yml "$@"; }
compose up -d --build --wait db redis
# The restricted role gets its random password before the registry's migrations would create it with the shipped one.
app_password="$(sed -n 's/^AV_APP_PASSWORD=//p' .env)"
compose exec -T db psql -q -v ON_ERROR_STOP=1 -U av_user -d aether_vault <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'av_app') THEN
    CREATE ROLE av_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END \$\$;
ALTER ROLE av_app PASSWORD '$app_password';
SQL
compose up -d --build
echo "Started. Next: docs/operations/cloud-launch.md"
