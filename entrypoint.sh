#!/bin/sh

set -euo pipefail

log() {
  time="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  level="$1"
  msg="$2"
  shift 2

  printf 'time=%s level=%s msg="%s"' "$time" "$level" "$msg"

  for field in "$@"; do
    printf ' %s' "$field"
  done

  printf '\n'
}

log info "starting container"

default_uid="$(id restic -u)"
default_gid="$(id restic -g)"

if [ ! "${UID}" = "${default_uid}" ] && [ -n "${UID}" ]; then
  log info "changing uid" "from=${default_uid}" "to=${UID}"
  usermod -o -u "${UID}" restic
fi

if [ ! "${GID}" = "${default_gid}" ] && [ -n "${GID}" ]; then
  log info "changing gid" "from=${default_gid}" "to=${GID}"
  groupmod -o -g "${GID}" restic
fi

if [ ! "${UID}" = "${default_uid}" ] || [ ! "${GID}" = "${default_gid}" ]; then
  log info "changing ownership of directories" "from=${default_uid}:${default_gid}" "to=${UID}:${GID}"
  chown -R restic:restic \
    "${DOCKER_RESTIC_DATA_DIR}" \
    "${DOCKER_RESTIC_CONFIG_DIR}" \
    "${RESTIC_CACHE_DIR}"
fi

if capsh --has-b=cap_dac_read_search > /dev/null 2>&1; then
  log info "applying capability to restic" "capability=cap_dac_read_search"
  setcap 'cap_dac_read_search=+ep' /usr/bin/restic
fi

docker-restic profile ls | while IFS= read -r profile; do
  log info "checking restic status" "profile=${profile}"

  if docker-restic exec -p "${profile}" cat config > /dev/null; then
    log info "restic repository accessible" "profile=${profile}"
  else
    status=$?
    if [ "${status}" -eq 10 ]; then
      log warn "restic repository does not exist" "profile=${profile}"
      docker-restic exec -p "${profile}" init
    else
      log error "restic repository not accessible" "profile=${profile}" "error=${status}"
      exit "${status}"
    fi
  fi
done

log info "running container" $(id restic)
exec su-exec restic "$@"
