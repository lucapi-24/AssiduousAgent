#!/usr/bin/env bash
# Checks a running site from outside: smoke-test.sh https://plan.example.com [curl options]
# A login with a wrong password must answer 401, which takes Caddy, the web app, the API and the
# database to answer; 5xx means that one of them is down.
set -euo pipefail

SITE="${1:?usage: smoke-test.sh https://host [curl options]}"
shift

for attempt in $(seq 1 12); do
  page="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$@" "$SITE/login" || true)"
  login="$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$@" -X POST "$SITE/api/session" \
    -H "Origin: $SITE" -H 'Content-Type: application/json' \
    -d '{"email":"smoke-test@example.com","password":"not-a-real-password"}' || true)"
  echo "attempt $attempt: login page $page, rejected login $login"
  if [[ "$page" == 200 && "$login" == 401 ]]; then
    exit 0
  fi
  sleep 10 # the first start waits for the certificate
done
echo "$SITE is not answering as expected" >&2
exit 1
