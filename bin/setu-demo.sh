#!/usr/bin/env bash
# Multi-laptop Docker demo: start this laptop's registries and join them to the console.
# Linux and macOS. Windows has the same commands in bin\setu-demo.cmd.
#
#   bash bin/setu-demo.sh host insurance     # a registry laptop: start it, print its join code
#   bash bin/setu-demo.sh console            # the console laptop: start main (+ anpr theft), join everyone
#   bash bin/setu-demo.sh join               # console: attach laptops that were late
#   bash bin/setu-demo.sh status             # what is running, and which registries answer
#   bash bin/setu-demo.sh down               # stop everything; data volumes are kept
#
# Options: --project NAME   Compose project (default setu-demo; use a new name for a clean start)
#          --ip ADDR        this laptop's Wi-Fi address, if the detected one is wrong
#          --from FILE      a file of join codes to read, in addition to .demo/join*.txt
#          --rebuild        rebuild the image even if it looks current
#          --no-build       never build; use the image that exists
#
# It only automates the README runbook (docker compose up, write-token, connect). Nothing
# here reads a database credential, and write keys travel on stdin, never on a command line.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE_FILE="compose.demo.yaml"
IMAGE="setu-demo:local"
PROJECT="setu-demo"
SOURCES="anpr theft morth insurance rto"
LAN_IP=""
FROM_FILE=""
REBUILD=0
NO_BUILD=0
WORK=""

say()  { printf '==> %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*" >&2; }
die()  { printf 'setu-demo: %s\n' "$*" >&2; exit 1; }
cleanup() { if [ -n "$WORK" ]; then rm -f "$WORK"; fi; }
trap cleanup EXIT

port_of() {
  case "$1" in
    anpr) echo 7101 ;; insurance) echo 7102 ;; rto) echo 7103 ;;
    theft) echo 7104 ;; morth) echo 7105 ;; *) return 1 ;;
  esac
}
is_source() { port_of "$1" >/dev/null 2>&1; }

dc()  { docker compose -p "$PROJECT" -f "$COMPOSE_FILE" "$@"; }
dcm() { docker compose -p "$PROJECT" --env-file .demo/runtime.env -f "$COMPOSE_FILE" "$@"; }

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; }

COMMAND="${1:-help}"
if [ $# -gt 0 ]; then shift; fi
ROLES=""
while [ $# -gt 0 ]; do
  case "$1" in
    --project)  PROJECT="${2:?--project needs a name}"; shift 2 ;;
    --ip)       LAN_IP="${2:?--ip needs an address}"; shift 2 ;;
    --from)     FROM_FILE="${2:?--from needs a file}"; shift 2 ;;
    --rebuild)  REBUILD=1; shift ;;
    --no-build) NO_BUILD=1; shift ;;
    -h|--help)  COMMAND=help; shift ;;
    -*)         die "unknown option $1 (try: help)" ;;
    *)          ROLES="$ROLES $1"; shift ;;
  esac
done

# -- environment checks -------------------------------------------------------

need_docker() {
  command -v docker >/dev/null 2>&1 || die "docker is not installed (https://docs.docker.com/engine/install/)"
  docker info >/dev/null 2>&1 || die "docker is installed but not usable. Start Docker; on Linux also check you are in the docker group (sudo usermod -aG docker \$USER, then log in again)."
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is missing ('docker compose version' fails)"
}

is_private_ipv4() {
  printf '%s' "$1" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' || return 1
  case "$1" in
    10.*|192.168.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*) return 0 ;;
    100.6[4-9].*|100.[7-9][0-9].*|100.1[01][0-9].*|100.12[0-7].*) return 0 ;;  # VPN/Tailscale
  esac
  return 1
}

detect_ip() {
  if [ -n "$LAN_IP" ]; then
    is_private_ipv4 "$LAN_IP" || die "$LAN_IP is not a private LAN address"
    printf '%s' "$LAN_IP"; return
  fi
  local ip="" iface="" candidate
  case "$(uname -s)" in
    Darwin)
      iface="$(route -n get default 2>/dev/null | awk '/interface:/{print $2; exit}' || true)"
      for candidate in $iface en0 en1; do
        ip="$(ipconfig getifaddr "$candidate" 2>/dev/null || true)"
        if [ -n "$ip" ]; then break; fi
      done ;;
    *)
      ip="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n1 || true)"
      if [ -z "$ip" ]; then
        ip="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' | head -n1 || true)"
      fi ;;
  esac
  [ -n "$ip" ] || die "could not find this laptop's Wi-Fi address; pass it with --ip 10.x.x.x"
  is_private_ipv4 "$ip" || die "found $ip, which is not a private campus address; pass the right one with --ip"
  printf '%s' "$ip"
}

source_tag() {
  if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1; then
    local rev; rev="$(git -C "$ROOT" rev-parse HEAD)"
    if [ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]; then rev="$rev-dirty"; fi
    printf '%s' "$rev"
  fi
}

ensure_image() {
  local want have
  want="$(source_tag)"
  if docker image inspect "$IMAGE" >/dev/null 2>&1; then
    have="$(docker image inspect -f '{{ index .Config.Labels "setu.source" }}' "$IMAGE" 2>/dev/null || true)"
    if [ "$NO_BUILD" = 1 ]; then say "using the existing image $IMAGE"; return; fi
    if [ "$REBUILD" = 0 ] && [ -z "$want" ]; then say "using the existing image (no git here to compare)"; return; fi
    if [ "$REBUILD" = 0 ] && [ "$have" = "$want" ] && [ "${want%-dirty}" = "$want" ]; then
      say "image is current (code ${want:0:8})"; return
    fi
  elif [ "$NO_BUILD" = 1 ]; then
    die "no image $IMAGE and --no-build was given"
  fi
  say "building $IMAGE from this checkout (code ${want:0:8}); the first build takes several minutes"
  if [ -n "$want" ]; then
    docker build -t "$IMAGE" --label "setu.source=$want" .
  else
    docker build -t "$IMAGE" .
  fi
}

# Another Compose project (an old setu-demo, say) may already hold these ports.
check_clash() {
  local port line proj
  for port in "$@"; do
    line="$(docker ps --filter "publish=$port" --format '{{.Label "com.docker.compose.project"}} {{.Names}}' | head -n1 || true)"
    if [ -z "$line" ]; then continue; fi
    proj="${line%% *}"
    if [ "$proj" = "$PROJECT" ]; then continue; fi
    if [ -n "$proj" ]; then
      die "port $port is held by '${line#* }' from Compose project '$proj'. Stop it (its data is kept):
    docker compose -p $proj -f $COMPOSE_FILE --profile \"*\" down"
    fi
    die "port $port is held by container '${line#* }'. Stop it first."
  done
}

is_running() {
  [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" \
            --filter "label=com.docker.compose.service=$1" --filter status=running)" ]
}

write_key() {
  local key
  key="$(dc exec -T "$1" python -m manage.container write-token "$1" | tr -d '\r\n')"
  printf '%s' "$key" | grep -Eq '^[A-Za-z0-9_-]{43}$' || die "$1: did not return a write key (is it healthy? try: status)"
  printf '%s' "$key"
}

validate_roles() {
  local r
  for r in "$@"; do is_source "$r" || die "'$r' is not a registry; choose from: $SOURCES"; done
}

# -- host: a registry laptop --------------------------------------------------

cmd_host() {
  set -- $ROLES
  [ $# -gt 0 ] || die "name the registries this laptop hosts, e.g.:  bash bin/setu-demo.sh host insurance"
  validate_roles "$@"
  need_docker
  local ports="" r ip
  ip="$(detect_ip)"                      # cheap checks first: a typo should not cost a build
  for r in "$@"; do ports="$ports $(port_of "$r")"; done
  check_clash $ports
  ensure_image
  say "starting $* (databases start with them; first start can take several minutes)"
  dc up -d --wait "$@"
  mkdir -p .demo
  say "join codes for the console laptop (secret: send privately, do not post or screenshot)"
  echo
  local key code
  for r in "$@"; do
    key="$(write_key "$r")"
    code="SETU1:$r:$ip:$key"
    ( umask 077; printf '%s\n' "$code" > ".demo/join-$r.txt" )
    echo "  $code"
  done
  echo
  say "this laptop is $ip; also saved to .demo/join-<registry>.txt"
  say "If the console cannot reach it: same Wi-Fi? firewall? see docs/demo-day-setup.md"
}

# -- join: attach registries to a running console -----------------------------

parse_code() {  # stdin line -> "role ip key" or nothing
  local line re='^SETU1:([a-z]+):([0-9.]+):([A-Za-z0-9_-]{43})$'
  line="$(printf '%s' "$1" | tr -d '\r\357\273\277 ')"
  if [[ $line =~ $re ]]; then printf '%s %s %s\n' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" "${BASH_REMATCH[3]}"; fi
}

reachable() {
  if command -v curl >/dev/null 2>&1; then curl -fsS -m 5 -o /dev/null "http://$1:$2/health" 2>/dev/null
  elif command -v wget >/dev/null 2>&1; then wget -q -T 5 -O /dev/null "http://$1:$2/health" 2>/dev/null
  else return 0; fi
}

do_join() {
  is_running main || die "the console is not running; run: bash bin/setu-demo.sh console"
  WORK="$(mktemp)"
  local f line parsed r ip key
  # 1. codes from files (later wins), 2. registries this laptop runs (win over files),
  # 3. anything still missing is asked for, hidden.
  for f in .demo/join*.txt ${FROM_FILE:+"$FROM_FILE"}; do
    [ -f "$f" ] || continue
    while IFS= read -r line || [ -n "$line" ]; do
      parsed="$(parse_code "$line")"
      if [ -n "$parsed" ]; then echo "$parsed" >> "$WORK"; fi
    done < "$f"
  done
  local here; here="$(detect_ip)"
  for r in $SOURCES; do
    if is_running "$r"; then
      key="$(write_key "$r")"
      echo "$r $here $key" >> "$WORK"
    fi
  done
  for r in $SOURCES; do
    if ! grep -q "^$r " "$WORK" && [ -t 0 ]; then
      read -r -s -p "  join code for $r (Enter to skip): " line || true; echo
      parsed="$(parse_code "$line")"
      if [ -n "$parsed" ]; then echo "$parsed" >> "$WORK"; fi
    fi
  done

  local joined="" missing="" failed=""
  for r in $SOURCES; do
    line="$(grep "^$r " "$WORK" | tail -n1 || true)"
    if [ -z "$line" ]; then missing="$missing $r"; continue; fi
    set -- $line; ip="$2"; key="$3"
    if ! reachable "$ip" "$(port_of "$r")"; then
      warn "$r: no answer from $ip:$(port_of "$r"). Wrapper not started? Different Wi-Fi? College Wi-Fi blocking laptop-to-laptop traffic? Firewall? (docs/demo-day-setup.md)"
      failed="$failed $r"; continue
    fi
    say "attaching $r at $ip"
    if printf '%s\n' "$key" | dc exec -T main python -m manage.container connect "$r" "$ip" --key-stdin; then
      joined="$joined $r"
    else
      failed="$failed $r"
    fi
  done

  echo
  dc exec -T main python -m manage.container sources || true
  echo
  [ -z "$joined" ]  || say "attached:$joined"
  [ -z "$missing" ] || warn "no join code yet for:$missing  (run 'join' again once they have started)"
  [ -z "$failed" ]  || warn "could not attach:$failed  (fix, then run 'join' again)"
  if [ -n "$missing$failed" ]; then return 1; fi
  say "all five registries attached"
}

# -- console: the main laptop -------------------------------------------------

ensure_login() {
  if [ -f .demo/runtime.env ]; then return; fi
  mkdir -p .demo
  say "creating the operator login. The password is shown ONCE: note it now."
  docker run --rm --user "$(id -u):$(id -g)" -v "$ROOT/.demo:/output" "$IMAGE" configure --generate admin
  [ -f .demo/runtime.env ] || die "the login file was not created"
}

cmd_console() {
  set -- $ROLES
  [ $# -gt 0 ] || set -- anpr theft
  validate_roles "$@"
  need_docker
  detect_ip >/dev/null                   # cheap checks first: a typo should not cost a build
  local ports="7200" r
  for r in "$@"; do ports="$ports $(port_of "$r")"; done
  check_clash $ports
  ensure_image
  ensure_login
  say "starting main and $* (ANPR generates plate images on first start: allow a few minutes)"
  dcm up -d --wait main "$@"
  do_join || true
  echo
  say "console: http://127.0.0.1:7200   (user: admin)"
}

cmd_status() {
  need_docker
  dc ps || true
  if is_running main; then echo; dc exec -T main python -m manage.container sources || true; fi
}

cmd_down() {
  need_docker
  say "stopping project '$PROJECT' (volumes are kept; add nothing destructive)"
  dc --profile "*" down
}

case "$COMMAND" in
  host) cmd_host ;;
  console) cmd_console ;;
  join) need_docker; do_join ;;
  status) cmd_status ;;
  down) cmd_down ;;
  help|"") usage ;;
  *) die "unknown command '$COMMAND' (host, console, join, status, down)" ;;
esac
