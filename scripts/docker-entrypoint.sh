#!/bin/sh
set -eu

load_secret() {
  name="$1"
  eval "value=\${$name-}"
  eval "file=\${${name}_FILE-}"
  if [ -n "$value" ] && [ -n "$file" ]; then
    echo "$name and ${name}_FILE cannot both be set" >&2
    exit 64
  fi
  if [ -n "$file" ]; then
    if [ ! -r "$file" ]; then
      echo "${name}_FILE is not readable" >&2
      exit 64
    fi
    value="$(cat "$file")"
    [ -n "$value" ] || { echo "${name}_FILE is empty" >&2; exit 64; }
    export "$name=$value"
  fi
}

load_secret DATABASE_URL
load_secret AUDIT_IP_HMAC_KEY
load_secret AUTH_THROTTLE_HMAC_KEY
load_secret MFA_ENCRYPTION_KEY

exec "$@"
