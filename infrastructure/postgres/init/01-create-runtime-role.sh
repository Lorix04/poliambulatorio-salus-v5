#!/usr/bin/env bash
set -Eeuo pipefail

if [[ -n "${SALUS_RUNTIME_PASSWORD_FILE:-}" ]]; then
  [[ -r "$SALUS_RUNTIME_PASSWORD_FILE" ]] || { echo "runtime password file is not readable" >&2; exit 1; }
  SALUS_RUNTIME_PASSWORD="$(<"$SALUS_RUNTIME_PASSWORD_FILE")"
fi
[[ -n "${SALUS_RUNTIME_PASSWORD:-}" ]] || { echo "runtime password is required" >&2; exit 1; }

psql --set=ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set=database_name="$POSTGRES_DB" \
  --set=owner_user="$POSTGRES_USER" \
  --set=runtime_user="$SALUS_RUNTIME_USER" \
  --set=runtime_password="$SALUS_RUNTIME_PASSWORD" <<'SQL'
CREATE ROLE :"runtime_user"
  LOGIN
  PASSWORD :'runtime_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

GRANT CONNECT ON DATABASE :"database_name" TO :"runtime_user";
GRANT USAGE ON SCHEMA public TO :"runtime_user";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"runtime_user";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO :"runtime_user";

ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_user" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"runtime_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_user" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO :"runtime_user";
SQL
