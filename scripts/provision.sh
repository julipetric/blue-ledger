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
#   3. A login password for the `bl_api` role, the restricted role the API connects as (it has
#      no BYPASSRLS and only data privileges on the service's tables). The password comes from
#      BL_API_DB_PASSWORD, at least 24 characters from letters, digits and `_.~-` so it can sit in a URL; the
#      script prints the DATABASE_URL to set on the project. DATABASE_ADMIN_URL, the owner
#      role's connection string (used only by account deletion and the expiry job), is the
#      project's POSTGRES_URL_NON_POOLING.
#   4. A production deployment, so the functions start with the new variables.
#
# Usage:
#   BL_API_DB_PASSWORD=<password> sh scripts/provision.sh [--no-deploy]
set -eu

cd "$(dirname "$0")/.."

case "${BL_API_DB_PASSWORD:-}" in
    "" | *[!A-Za-z0-9_.~-]*)
        echo "[STOP] set BL_API_DB_PASSWORD to the bl_api login password (at least 24 characters; letters, digits and _.~- only)" >&2
        exit 1
        ;;
esac
if [ "${#BL_API_DB_PASSWORD}" -lt 24 ]; then
    echo "[STOP] BL_API_DB_PASSWORD must be at least 24 characters" >&2
    exit 1
fi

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

# The migrations create bl_api without login; the password is set here, outside version
# control. The statement takes the password through the environment, never the command line.
DB_URL="$db_url" uv run python - <<'PY'
import os

import psycopg
from psycopg import sql

from backend.db import libpq_url

with psycopg.connect(libpq_url(os.environ["DB_URL"]), autocommit=True) as conn:
    conn.execute(sql.SQL("alter role bl_api login password {}").format(sql.Literal(os.environ["BL_API_DB_PASSWORD"])))
PY
echo "[OK] bl_api can log in"

# The API connects through the pooled URL; its user carries the project suffix
# (postgres.<ref> -> bl_api.<ref>).
pooled_url=$(sed -n 's/^POSTGRES_URL="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' "$env_file")
if [ -n "$pooled_url" ]; then
    api_url=$(printf '%s' "$pooled_url" | sed "s#^\(postgres\(ql\)\{0,1\}://\)postgres\(\.[^:@]*\)\{0,1\}:[^@]*@#\1bl_api\3:$BL_API_DB_PASSWORD@#")
    echo "Set these on the project (production), then redeploy:"
    echo "  DATABASE_URL=$api_url"
    echo "  DATABASE_ADMIN_URL=<POSTGRES_URL_NON_POOLING>"
fi

if [ "${1:-}" != "--no-deploy" ]; then
    vercel deploy --prod
fi
