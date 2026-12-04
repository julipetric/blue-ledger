#!/usr/bin/env sh
# Provision the hosted service's data stores on Vercel and apply the database schema.
#
# Needs: the Vercel CLI, logged in and linked to the project (`vercel link`), and the
# marketplace terms of Supabase and Upstash accepted once in the browser (the CLI prints the
# links when they are missing). Safe to re-run: an existing resource is reused.
#
# Steps:
#   1. Supabase (Postgres + Auth) and Upstash Redis through the Vercel marketplace; each
#      connects to the project and adds its environment variables (POSTGRES_URL,
#      POSTGRES_URL_NON_POOLING, SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_JWT_SECRET,
#      KV_URL, REDIS_URL, ...), which scripts/config.py reads.
#   2. The migrations in supabase/migrations/, applied over the direct (non-pooling)
#      connection. The pulled environment lives in a temporary file outside the repository
#      and is deleted on exit. Running this script is the consent the Supabase CLI asks for
#      before it changes a hosted database, so the push passes --yes.
#   3. A production deployment, so the functions start with the new variables.
#
# Usage:
#   sh scripts/provision.sh [--no-deploy]
set -eu

cd "$(dirname "$0")/.."

# The Vercel CLI prints its tables on stderr.
has_resource() {
    vercel integration list 2>&1 | grep -q "^$1 "
}

add_resource() {
    integration=$1
    name=$2
    if has_resource "$name"; then
        echo "[OK] $name already provisioned"
        return
    fi
    if ! vercel integration add "$integration" --name "$name" --no-env-pull; then
        echo "[STOP] $integration needs its marketplace terms accepted in the browser; re-run afterwards." >&2
        exit 1
    fi
}

add_resource supabase blue-ledger-db
add_resource upstash/upstash-kv blue-ledger-kv

env_file=$(mktemp)
trap 'rm -f "$env_file"' EXIT
vercel env pull --environment production --yes "$env_file" >/dev/null

db_url=$(sed -n 's/^POSTGRES_URL_NON_POOLING="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$env_file")
if [ -z "$db_url" ]; then
    echo "[STOP] POSTGRES_URL_NON_POOLING is not set on the project" >&2
    exit 1
fi
npx --yes supabase db push --remote="$db_url" --yes
echo "[OK] schema applied"

if [ "${1:-}" != "--no-deploy" ]; then
    vercel deploy --prod
fi
