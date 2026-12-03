#!/bin/sh

set -- env PYTHONPATH=/usr/local/lib/docker-restic \
  python /usr/local/lib/docker-restic/cli/main.py "$@"

if [ "$(id -u)" -eq 0 ]; then
  exec su-exec restic "$@"
else
  exec "$@"
fi
