#!/usr/bin/env bash
#
# Upgrade test of the versions in keycloak/images/requirements.txt, with the
# freva test realm and the same stack as in production: Caddy in front of
# Keycloak on HTTPS, with PostgreSQL behind it.
#
#   1. start the versions pinned on main, add a user, log in
#   2. start the new versions on the same database, log in again, also as the
#      user added before
#
# Usage:
#   keycloak/tests/run.sh
#
# Needs curl, jq and openssl. Environment:
#   CONTAINER_CMD   docker or podman (default: docker if installed)
#   OLD_PINS        file with the versions to start from
#                   (default: the one on origin/main)
#   PORT            local port for Caddy (default: 18443)
#   KEEP=1          leave the containers running for debugging
#
# Not covered: the login theme of production (freva-auth-themes.jar).
set -o nounset -o pipefail -o errexit

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname "$(dirname "$HERE")")"
PINS=keycloak/images/requirements.txt
PORT="${PORT:-18443}"
BASE="https://localhost:$PORT"
REALM="$BASE/realms/freva"

if [ -z "${CONTAINER_CMD:-}" ]; then
    CONTAINER_CMD=podman
    command -v docker >/dev/null 2>&1 && CONTAINER_CMD=docker
fi
# shellcheck source=../../tests/lib.sh
source "$REPO_DIR/tests/lib.sh"
it_init "" keycloak-it

TMP="$(mktemp -d)"
trap '_it_cleanup; [ "${KEEP:-}" = 1 ] || rm -rf "$TMP"' EXIT

fail() {
    echo "FAILED: $*" >&2
    exit 1
}

version_of() { # name file
    sed -nE "s/^$1=([^[:space:]#]+).*/\1/p" "$2"
}

start_stack() { # pins-file
    local postgres keycloak caddy image
    postgres="docker.io/library/postgres:$(version_of postgresql "$1")"
    keycloak="quay.io/keycloak/keycloak:$(version_of keycloak "$1")"
    caddy="docker.io/library/caddy:$(version_of caddy "$1")"
    for image in "$postgres" "$keycloak" "$caddy"; do
        echo "$image"
        $E pull -q "$image" >/dev/null
    done

    run_bg postgres keycloak-db \
        -e POSTGRES_DB=keycloak -e POSTGRES_USER=keycloak -e POSTGRES_PASSWORD=secret \
        -v "$PREFIX-db:/var/lib/postgresql" \
        -- "$postgres"
    # Over TCP: the server that runs the init scripts only has a socket.
    for attempt in $(seq 60); do
        $E exec "$PREFIX-postgres" pg_isready -q -h 127.0.0.1 -U keycloak -d keycloak && break
        [ "$attempt" -lt 60 ] || fail "PostgreSQL is not ready"
        sleep 2
    done

    # The options are those of production.
    run_bg keycloak keycloak \
        -e KC_DB=postgres \
        -e KC_DB_URL=jdbc:postgresql://keycloak-db:5432/keycloak \
        -e KC_DB_USERNAME=keycloak -e KC_DB_PASSWORD=secret \
        -e KC_HEALTH_ENABLED=true \
        -e KC_HOSTNAME="$BASE" \
        -e KC_PROXY_HEADERS=xforwarded \
        -e KC_BOOTSTRAP_ADMIN_USERNAME=keycloak -e KC_BOOTSTRAP_ADMIN_PASSWORD=secret \
        -v "$TMP/certs:/certs:ro,z" \
        -v "$REPO_DIR/keycloak/import:/opt/keycloak/data/import:ro,z" \
        -- "$keycloak" start --http-enabled=false --https-port=8443 \
        --https-certificate-file=/certs/cert.pem \
        --https-certificate-key-file=/certs/key.pem \
        --log-level=WARN --import-realm \
        --features=token-exchange,docker,admin-api,par,web-authn,login,admin,scripts
    run_bg caddy caddy \
        -p "127.0.0.1:$PORT:443" \
        -v "$TMP/certs:/certs:ro,z" \
        -v "$HERE/Caddyfile:/etc/caddy/Caddyfile:ro,z" \
        -- "$caddy"

    for attempt in $(seq 150); do
        if web -o /dev/null -f "$REALM/.well-known/openid-configuration" 2>/dev/null; then
            echo "Keycloak answers"
            return
        fi
        [ "$($E inspect -f '{{.State.Running}}' "$PREFIX-keycloak")" = true ] ||
            fail "Keycloak stopped while starting, see its log below"
        [ "$attempt" -lt 150 ] || fail "Keycloak is not ready after 5 minutes"
        sleep 2
    done
}

stop_stack() {
    stop_container caddy
    stop_container keycloak
    stop_container postgres
}

web() { curl -sS -m 20 --noproxy localhost --cacert "$TMP/certs/cert.pem" "$@"; }

# Log in with a password, then ask who that is.
check_token() { # user password
    local token name
    token=$(web "$REALM/protocol/openid-connect/token" -d grant_type=password \
        -d client_id=freva -d scope=openid -d "username=$1" -d "password=$2" |
        jq -r '.access_token // empty')
    [ -n "$token" ] || fail "$1 gets no token"
    name=$(web -H "Authorization: Bearer $token" "$REALM/protocol/openid-connect/userinfo" |
        jq -r '.preferred_username // empty')
    [ "$name" = "$1" ] || fail "userinfo says '$name', not '$1'"
    echo "ok: token and userinfo of $1"
}

# Log in through the login page, as a browser does.
check_browser() { # user password
    local jar="$TMP/cookies" action location
    rm -f "$jar"
    # The challenge is the example of RFC 7636.
    action=$(web -f -c "$jar" -G "$REALM/protocol/openid-connect/auth" \
        --data-urlencode client_id=account-console \
        --data-urlencode "redirect_uri=$REALM/account/" \
        --data-urlencode response_type=code --data-urlencode scope=openid \
        --data-urlencode code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM \
        --data-urlencode code_challenge_method=S256 |
        grep -oE 'action="[^"]+"' | head -n1 | sed 's/^action="//; s/"$//; s/&amp;/\&/g') ||
        fail "no login page"
    location=$(web -b "$jar" -c "$jar" -o /dev/null -w '%{redirect_url}' "$action" \
        --data-urlencode "username=$1" --data-urlencode "password=$2")
    [[ "$location" == "$REALM/account/"*code=* ]] || fail "login page sends $1 to '$location'"
    echo "ok: login page for $1"
}

verify() {
    local issuer
    issuer=$(web -f "$REALM/.well-known/openid-configuration" | jq -r .issuer)
    [ "$issuer" = "$REALM" ] || fail "issuer is '$issuer', not '$REALM'"
    echo "ok: issuer"
    check_token johndoe johndoe123
    check_browser johndoe johndoe123
}

add_user() { # user password
    local token
    token=$(web -f "$BASE/realms/master/protocol/openid-connect/token" -d grant_type=password \
        -d client_id=admin-cli -d username=keycloak -d password=secret | jq -r .access_token)
    jq -n --arg user "$1" --arg password "$2" '{username: $user, enabled: true,
        email: "\($user)@example.com", firstName: "Test", lastName: "User",
        attributes: {home: ["/home/\($user)"]}, # required by the freva realm
        credentials: [{type: "password", value: $password}]}' |
        web -f -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
            -d @- "$BASE/admin/realms/freva/users"
    echo "added user $1"
}

mkdir "$TMP/certs"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=localhost \
    -addext subjectAltName=DNS:localhost \
    -keyout "$TMP/certs/key.pem" -out "$TMP/certs/cert.pem" 2>/dev/null
# Keycloak does not run as root in its container.
chmod 755 "$TMP" "$TMP/certs"
chmod 644 "$TMP/certs/key.pem"

NEW_PINS="$REPO_DIR/$PINS"
if [ -z "${OLD_PINS:-}" ]; then
    OLD_PINS="$TMP/old-pins"
    # Not there yet on main: start from the new versions.
    git -C "$REPO_DIR" show "origin/main:$PINS" >"$OLD_PINS" 2>/dev/null ||
        cp "$NEW_PINS" "$OLD_PINS"
fi

it_network
it_volume db

log "Starting the versions of main"
start_stack "$OLD_PINS"
verify
add_user before-upgrade upgrade123
check_token before-upgrade upgrade123
stop_stack

log "Upgrading"
start_stack "$NEW_PINS"
verify
check_token before-upgrade upgrade123
check_browser before-upgrade upgrade123

log "All checks passed"
