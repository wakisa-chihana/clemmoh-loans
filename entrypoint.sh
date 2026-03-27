#!/bin/bash
set -e

echo "Waiting for database to be ready..."
MAX_RETRIES=30
RETRY=0
until pg_isready -h "${DATABASE_HOST:-localhost}" -p "${DATABASE_PORT:-5432}" -q; do
  RETRY=$((RETRY + 1))
  if [ "$RETRY" -ge "$MAX_RETRIES" ]; then
    echo "Database did not become ready after ${MAX_RETRIES} attempts. Exiting."
    exit 1
  fi
  echo "Database is not ready yet (attempt ${RETRY}/${MAX_RETRIES}) - waiting..."
  sleep 2
done
echo "Database is ready."

echo "Running Django migrations..."
python manage.py migrate --noinput

echo "Collecting static files..."
python manage.py collectstatic --noinput

echo "Starting application..."
exec "$@"
