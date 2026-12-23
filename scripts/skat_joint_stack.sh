#!/usr/bin/env bash
# Start the joint drive of HopIn and Skat on one machine, behind HTTPS, and keep it up until it is stopped:
#
#   scripts/skat_joint_stack.sh [--smoke] <skat checkout> <scratch directory>
#
# Three hosts resolve to loopback and share the site drive.localhost: hopin.drive.localhost (this checkout's
# harness, signed-in people seeded), skat.drive.localhost (the checkout's real `skat serve` behind a TLS terminator,
# on its own throwaway Postgres and Redis) and auth.drive.localhost (the drive's own issuer). No real realm or live stack is
# touched. The URLs, the people's cookies (`hopin-people.json`) and the pids are written to the scratch directory;
# every secret is generated there and never printed. With --smoke the stack checks that the three hosts answer over
# HTTPS and that a HopIn page loads, then stops.
#
# The script runs itself under `probe-run`, which waits for the machine's load, with the 1800 s cap and a 30 s
# grace, which the teardown below (processes by pid, the container) stays within; its ports and container name are
# its own, so two drives can run side by side.
set -euo pipefail

CAP_SECONDS=1800
GRACE_SECONDS=30
READY_WAIT_SECONDS=120

if [ -z "${HOPIN_JOINT_CAPPED:-}" ]; then
    HOPIN_JOINT_CAPPED=1 exec probe-run -k "${GRACE_SECONDS}" "${CAP_SECONDS}" "$0" "$@"
fi

smoke=0
if [ "${1:-}" = "--smoke" ]; then
    smoke=1
    shift
fi
if [ "$#" -ne 2 ]; then
    echo "usage: $0 [--smoke] <skat checkout> <scratch directory>" >&2
    exit 2
fi
skat=$(realpath "$1")
scratch=$(realpath -m "$2")
hopin=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "${scratch}"
chmod 700 "${scratch}"
pids_file="${scratch}/pids"
: >"${pids_file}"
suffix="$$-${RANDOM}${RANDOM}" # probe-run starts a pid namespace, so the pid alone repeats across drives
container="hopin-joint-postgres-${suffix}"
redis_container="hopin-joint-redis-${suffix}"

teardown() {
    trap - EXIT TERM
    local pid
    while read -r pid; do
        kill "${pid}" 2>/dev/null || true
    done <"${pids_file}"
    docker rm --force --volumes "${container}" "${redis_container}" >/dev/null 2>&1 || true
    local waited=0
    while [ "${waited}" -lt "${GRACE_SECONDS}" ] && [ -s "${pids_file}" ]; do
        local alive=0
        while read -r pid; do kill -0 "${pid}" 2>/dev/null && alive=1; done <"${pids_file}"
        [ "${alive}" -eq 0 ] && break
        sleep 1
        waited=$((waited + 1))
    done
    while read -r pid; do kill -9 "${pid}" 2>/dev/null || true; done <"${pids_file}"
}
trap teardown EXIT TERM

start() { # start <name> <command...>: a child in the background, its pid kept for the teardown
    local name=$1
    shift
    "$@" >"${scratch}/${name}.log" 2>&1 &
    echo "$!" >>"${pids_file}"
}

free_port() {
    python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'
}

wait_for() { # wait_for <description> <command...>
    local description=$1 waited=0
    shift
    until "$@" >/dev/null 2>&1; do
        waited=$((waited + 1))
        if [ "${waited}" -ge "${READY_WAIT_SECONDS}" ]; then
            echo "${description} did not come up; see ${scratch}/*.log" >&2
            exit 1
        fi
        sleep 1
    done
}

skat_port=$(free_port)
skat_tls_port=$(free_port)
issuer_port=$(free_port)
skat_origin="https://skat.drive.localhost:${skat_tls_port}"
issuer_url="https://auth.drive.localhost:${issuer_port}/realms/drive"
hopin_python="${hopin}/.venv/bin/python"

# One certificate of a throwaway authority for the three hosts; Skat trusts the authority for its issuer calls through
# SSL_CERT_FILE.
PYTHONPATH="${hopin}" "${hopin_python}" - "${scratch}" <<'PY'
import sys
from pathlib import Path

from tests.support.served_certificate import ServedCertificate

ServedCertificate.write(Path(sys.argv[1]), ("hopin.drive.localhost", "skat.drive.localhost", "auth.drive.localhost"))
PY
drive_key="${scratch}/key.pem"
drive_certificate="${scratch}/certificate.pem"
drive_ca="${scratch}/authority.pem"

umask 077
python3 -c 'import secrets; print(secrets.token_urlsafe(32))' >"${scratch}/skat-client-secret"
python3 -c 'import secrets; print(secrets.token_urlsafe(48))' >"${scratch}/skat-session-secret"
python3 -c 'import secrets; print(secrets.token_urlsafe(24))' >"${scratch}/skat-database-password"
"${hopin_python}" - >"${scratch}/skat-web-push-key" <<'PY'
import sys

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

key = ec.generate_private_key(ec.SECP256R1())
sys.stdout.buffer.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
PY

# Both pages are built inside their own checkouts only: HopIn's harness refuses to start without its build.
(cd "${hopin}" && make frontend) >"${scratch}/hopin-install.log" 2>&1
(cd "${skat}" && uv sync --all-extras && make frontend) >"${scratch}/skat-install.log" 2>&1

redis_image=$(sed -n "s/^REDIS_IMAGE='\(.*\)'$/\1/p" "${skat}/scripts/test_stores.sh")
image=$(sed -n "s/^POSTGRES_IMAGE='\(.*\)'$/\1/p" "${skat}/scripts/test_stores.sh")
docker run --quiet --detach --name "${container}" \
    --env POSTGRES_HOST_AUTH_METHOD=trust \
    --publish 127.0.0.1::5432 \
    --tmpfs /var/lib/postgresql \
    "${image}" >/dev/null
wait_for "Postgres" docker exec "${container}" pg_isready --username postgres
postgres_port=$(docker port "${container}" 5432/tcp | head -n 1 | sed 's/.*://')
docker run --quiet --detach --name "${redis_container}" --publish 127.0.0.1::6379 --tmpfs /data \
    "${redis_image}" redis-server --save '' --appendonly no >/dev/null
wait_for "Redis" docker exec "${redis_container}" redis-cli ping
redis_port=$(docker port "${redis_container}" 6379/tcp | head -n 1 | sed 's/.*://')

rm -f "${scratch}/hopin-people.json"
stage_apps=$(SKAT_ORIGIN="${skat_origin}" python3 -c 'import json, os; print(json.dumps([{"name": "skat", "title": "Skat", "origin": os.environ["SKAT_ORIGIN"], "frame_path": "/t/{context}"}]))')
start hopin env PYTHONPATH="${hopin}" HOPIN_STAGE_APPS="${stage_apps}" "${hopin_python}" -m tests.e2e.support.drive_hopin "${scratch}" "${issuer_url}"
wait_for "HopIn" test -s "${scratch}/hopin-people.json"
hopin_origin=$("${hopin_python}" -c 'import json, sys; print(json.load(open(sys.argv[1]))["baseUrl"])' "${scratch}/hopin-people.json")

start issuer env PYTHONPATH="${hopin}" "${hopin_python}" -m tests.e2e.support.drive_issuer \
    --port "${issuer_port}" --certificate "${drive_certificate}" --key "${drive_key}" --issuer "${issuer_url}" \
    --client-secret-file "${scratch}/skat-client-secret"

mapfile -t realm_environment < <(PYTHONPATH="${hopin}" "${hopin_python}" -c '
from tests.e2e.support.drive_issuer import skat_realm_environment

print("\n".join(f"{name}={value}" for name, value in skat_realm_environment().items()))
')
skat_environment=(
    "${realm_environment[@]}"
    SKAT_DATABASE_URL="postgresql://postgres@127.0.0.1:${postgres_port}/postgres"
    SKAT_DATABASE_PASSWORD_FILE="${scratch}/skat-database-password"
    SKAT_REDIS_URL="redis://127.0.0.1:${redis_port}/0"
    SKAT_OIDC_ISSUER="${issuer_url}"
    SKAT_OIDC_CLIENT_SECRET_FILE="${scratch}/skat-client-secret"
    SKAT_PUBLIC_ORIGIN="${skat_origin}"
    SKAT_CALL_ORIGIN="${hopin_origin}"
    SKAT_SESSION_SECRET_FILE="${scratch}/skat-session-secret"
    SKAT_WEB_PUSH_KEY_FILE="${scratch}/skat-web-push-key"
    SKAT_HOST=127.0.0.1
    SKAT_TRUSTED_PROXIES=127.0.0.1 # the loopback terminator is the only client, so a driver's X-Forwarded-For tells people apart
    SKAT_PORT="${skat_port}"
    SSL_CERT_FILE="${drive_ca}"
)
(cd "${skat}" && env "${skat_environment[@]}" .venv/bin/skat migrate) >"${scratch}/skat-migrate.log" 2>&1
(cd "${skat}" && start skat env "${skat_environment[@]}" .venv/bin/skat serve)
start terminator "${hopin_python}" "${hopin}/tests/e2e/support/tls_terminator.py" \
    --listen-port "${skat_tls_port}" --target-port "${skat_port}" --certificate "${drive_certificate}" --key "${drive_key}"

hosts() { echo "hopin.drive.localhost:${hopin_origin##*:} skat.drive.localhost:${skat_tls_port} auth.drive.localhost:${issuer_port}"; }
answers() { # answers <host:port> <path>: the HTTP status over HTTPS, trusting only the drive authority
    curl --silent --output /dev/null --write-out '%{http_code}' --cacert "${drive_ca}" \
        --resolve "$1:127.0.0.1" "https://$1$2"
}
answers_with() { # answers_with <host:port> <path> <status>: the status is exactly the one given
    [ "$(answers "$1" "$2")" = "$3" ]
}
wait_for "the issuer" answers_with "auth.drive.localhost:${issuer_port}" /realms/drive/protocol/openid-connect/certs 200
wait_for "Skat behind its terminator" answers_with "skat.drive.localhost:${skat_tls_port}" /health 200
session=$("${hopin_python}" -c 'import json, sys; print(json.load(open(sys.argv[1]))["people"]["ada"][0]["value"])' "${scratch}/hopin-people.json")
page_status=$(curl --silent --output "${scratch}/hopin-page.html" --write-out '%{http_code}' --cacert "${drive_ca}" \
    --resolve "hopin.drive.localhost:${hopin_origin##*:}:127.0.0.1" --cookie "__Host-session_id=${session}" "${hopin_origin}/")

approve_page=$(curl --silent --cacert "${drive_ca}" --resolve "auth.drive.localhost:${issuer_port}:127.0.0.1" \
    "https://auth.drive.localhost:${issuer_port}/realms/drive/protocol/openid-connect/auth?client_id=skat")

cat >"${scratch}/ready.json" <<JSON
{"hopin": "${hopin_origin}", "skat": "${skat_origin}", "issuer": "${issuer_url}", "people": "${scratch}/hopin-people.json"}
JSON
echo "hosts: $(hosts)"
echo "issuer certs: $(answers "auth.drive.localhost:${issuer_port}" /realms/drive/protocol/openid-connect/certs)"
echo "skat health: $(answers "skat.drive.localhost:${skat_tls_port}" /health), table page: $(answers "skat.drive.localhost:${skat_tls_port}" /t/00000000000000000000000000000000)"
echo "issuer /auth: $(grep -o '<title>[^<]*' <<<"${approve_page}" | head -n 1) approve buttons: $(grep -o 'id="approve-' <<<"${approve_page}" | wc -l)"
echo "hopin page: ${page_status} $(grep -o '<title>[^<]*' "${scratch}/hopin-page.html" | head -n 1)"
echo "ready: ${scratch}/ready.json"
if [ "${smoke}" -eq 1 ]; then
    if [ "${page_status}" != 200 ] || ! grep -q 'id="approve-member"' <<<"${approve_page}"; then
        exit 1
    fi
    exit 0
fi
sleep infinity & # until the cap or a signal stops the stack
echo "$!" >>"${pids_file}"
wait "$!" # a foreground sleep would hold the TERM trap back until it ends
