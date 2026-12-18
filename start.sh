#!/usr/bin/env bash
# Start Postgres (local to the container), load the demo data, then the API, which also serves the web UI.
# Database passwords are random per start and never leave the container.
set -euo pipefail

export PGDATA=/tmp/pgdata PGHOST=127.0.0.1 PGPORT=5432 PGUSER=finsight PGDATABASE=finsight
export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432 POSTGRES_USER=finsight POSTGRES_DB=finsight
export POSTGRES_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
export QUANT_DB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
export PGPASSWORD="$POSTGRES_PASSWORD"
export OLLAMA_HOST=http://127.0.0.1:9      # no local LLM in the demo: calls fail fast and fall back to Gemini/Groq

pwfile="$(mktemp)"; printf '%s' "$POSTGRES_PASSWORD" > "$pwfile"
initdb -U finsight --auth=scram-sha-256 --pwfile="$pwfile" -D "$PGDATA" >/dev/null
rm -f "$pwfile"
# Small settings so Postgres fits a 512 MB free instance (Render) next to the API.
pg_ctl -D "$PGDATA" -o "-c listen_addresses=127.0.0.1 -k /tmp -c shared_buffers=32MB -c max_connections=20 -c work_mem=4MB" \
       -l /tmp/postgres.log -w start
createdb finsight

python -m finsight.demo_data load demo_data
psql -q -c "ALTER ROLE finsight_quant_login PASSWORD '${QUANT_DB_PASSWORD}'"

# One process: the API on the host's port (Render sets PORT; Hugging Face uses 7860); "/" redirects to /ui/.
exec uvicorn finsight.api.app:app --host 0.0.0.0 --port "${PORT:-7860}" --proxy-headers --forwarded-allow-ips="*"
