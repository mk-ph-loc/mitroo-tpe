#!/usr/bin/env bash
# Εγκατάσταση/ενημέρωση του Μητρώου ΤΠΕ σε δικό του LXC — τρέχει στον Proxmox host ως root.
#
#   install-lxc.sh --auto    --ctid <N> --ip <IP/24> --gw <GW> mitroo-tpe-vX.Y.Z.zip
#   install-lxc.sh --install --ctid <N> --ip <IP/24> --gw <GW> [--seed seed.json] <zip>
#   install-lxc.sh --update  --ctid <N> <zip>
#   install-lxc.sh --pack    --ctid <N>          # vzdump αντίγραφο όλου του CT (προαιρετικό)
#
#   --auto: ενημέρωση αν υπάρχει το CT, αλλιώς εγκατάσταση.
#   Λοιπές επιλογές (προεπιλογή): --dns (=gw) --bridge (vmbr0) --storage (local-lvm)
#     --template-storage (local) --cores (1) --memory (768) --swap (256) --disk (8) --port (8000)
#     --reset-password (νέος τυχαίος κωδικός διαχειριστή)
#
# Οι πραγματικές τιμές (CTID, IP) δεν είναι στο git: τις δίνει το deploy-mitroo-tpe.ps1 από το
# deploy/site.local.ps1. Ο κωδικός διαχειριστή γράφεται στο /root/mitroo-tpe-ct<ID>-credentials.txt (0600).
set -Eeuo pipefail

APP="mitroo-tpe"
HOSTNAME_CT="mitroo-tpe"
MODE="" CTID="" IP="" GW="" DNS="" SEED="" ZIP="" RESET=0
BRIDGE="vmbr0" STORAGE="local-lvm" TSTORAGE="local"
CORES=1 MEMORY=768 SWAP=256 DISK=8 PORT=8000
TEMPLATE_PATTERN='^debian-12-standard_.*_amd64\.tar\.zst$'

log()  { printf '\033[1;34m▶ %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✔ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m⚠ %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m✖ %s\033[0m\n' "$*" >&2; exit 1; }
usage() { sed -n '2,16p' "$0"; exit "${1:-0}"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --auto) MODE=auto ;;
    --install) MODE=install ;;
    --update) MODE=update ;;
    --pack) MODE=pack ;;
    --ctid) CTID="$2"; shift ;;
    --ip) IP="$2"; shift ;;
    --gw) GW="$2"; shift ;;
    --dns) DNS="$2"; shift ;;
    --bridge) BRIDGE="$2"; shift ;;
    --storage) STORAGE="$2"; shift ;;
    --template-storage) TSTORAGE="$2"; shift ;;
    --cores) CORES="$2"; shift ;;
    --memory) MEMORY="$2"; shift ;;
    --swap) SWAP="$2"; shift ;;
    --disk) DISK="$2"; shift ;;
    --port) PORT="$2"; shift ;;
    --seed) SEED="$2"; shift ;;
    --reset-password) RESET=1 ;;
    -h|--help) usage 0 ;;
    -*) warn "Άγνωστη επιλογή: $1"; usage 2 ;;
    *) ZIP="$1" ;;
  esac
  shift
done

[[ $EUID -eq 0 ]] || die "Τρέξτε ως root στον Proxmox host."
command -v pct >/dev/null || die "Δεν βρέθηκε το pct — τρέχει σε Proxmox VE;"
[[ -n "$MODE" ]] || usage 2
[[ "$CTID" =~ ^[0-9]+$ && "$CTID" -ge 100 ]] || die "Δώστε --ctid (αριθμός ≥ 100)."

ct_exists() { pct status "$CTID" >/dev/null 2>&1; }
ct_ip() { pct exec "$CTID" -- hostname -I 2>/dev/null | awk '{print $1}'; }

pack() {
  ct_exists || die "Δεν υπάρχει CT ${CTID}."
  log "vzdump CT ${CTID} (snapshot, zstd)"
  vzdump "$CTID" --mode snapshot --compress zstd
}

if [[ "$MODE" == pack ]]; then pack; exit 0; fi

[[ -f "$ZIP" ]] || die "Δεν βρέθηκε το πακέτο: ${ZIP:-<κενό>}"
[[ -z "$SEED" || -f "$SEED" ]] || die "Δεν βρέθηκε το seed: $SEED"
ZIP="$(readlink -f "$ZIP")"
ZIP_NAME="$(basename "$ZIP")"
[[ "$ZIP_NAME" =~ ^${APP}-v[0-9]+\.[0-9]+\.[0-9]+(\.dev[0-9]+)?\.zip$ ]] \
  || die "Όνομα πακέτου: ${APP}-vX.Y.Z.zip (δόθηκε ${ZIP_NAME})"
VERSION="${ZIP_NAME#"${APP}-v"}"; VERSION="${VERSION%.zip}"

if [[ "$MODE" == auto ]]; then
  if ct_exists; then MODE=update; else MODE=install; fi
  log "Αυτόματη επιλογή: ${MODE}"
fi

# provision-inside.sh από το ίδιο το πακέτο (πάντα η έκδοση που εγκαθίσταται).
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
python3 -m zipfile -e "$ZIP" "$WORK"
PROVISION="${WORK}/${APP}/proxmox/provision-inside.sh"
[[ -f "$PROVISION" ]] || die "Το πακέτο δεν έχει ${APP}/proxmox/provision-inside.sh"

find_template() {
  local name
  name="$(pveam list "$TSTORAGE" 2>/dev/null | awk '{print $1}' | sed 's|.*/||' \
    | grep -E "$TEMPLATE_PATTERN" | sort -V | tail -n 1 || true)"
  if [[ -z "$name" ]]; then
    log "Λήψη προτύπου Debian 12"
    pveam update >/dev/null || warn "pveam update απέτυχε — δοκιμή με την τοπική λίστα"
    name="$(pveam available --section system | awk '{print $2}' \
      | grep -E "$TEMPLATE_PATTERN" | sort -V | tail -n 1 || true)"
    [[ -n "$name" ]] || die "Δεν βρέθηκε πρότυπο debian-12-standard."
    pveam download "$TSTORAGE" "$name"
  fi
  echo "${TSTORAGE}:vztmpl/${name}"
}

wait_network() {
  log "Αναμονή δικτύου στο CT ${CTID}"
  for _ in $(seq 1 60); do
    if pct exec "$CTID" -- getent hosts deb.debian.org >/dev/null 2>&1; then
      ok "Δίκτυο OK"
      return 0
    fi
    sleep 2
  done
  die "Το CT δεν έχει πρόσβαση στο δίκτυο/DNS (ελέγξτε IP, gateway, DNS)."
}

push_files() {
  pct push "$CTID" "$ZIP" "/root/${ZIP_NAME}"
  pct push "$CTID" "$PROVISION" /root/provision-inside.sh --perms 0755
  if [[ -n "$SEED" ]]; then
    pct push "$CTID" "$SEED" /root/seed.json --perms 0600
  fi
}

run_provision() {
  # Τρέχει το provision μέσα στο CT, δείχνει την έξοδο και κρατά τον κωδικό (ADMIN_PASSWORD=…).
  local logfile="${WORK}/provision.log" status
  set +e
  pct exec "$CTID" -- bash /root/provision-inside.sh "$@" 2>&1 | tee "$logfile" \
    | grep -v '^ADMIN_PASSWORD='
  status="${PIPESTATUS[0]}"
  set -e
  pct exec "$CTID" -- rm -f /root/seed.json "/root/${ZIP_NAME}" || true
  [[ "$status" -eq 0 ]] || die "Το provision απέτυχε (κωδικός ${status})."
  ADMIN_PASSWORD="$(sed -n 's/^ADMIN_PASSWORD=//p' "$logfile" | tail -n 1)"
}

health_from_host() {
  local host="$1" body
  for _ in $(seq 1 30); do
    body="$(curl -fsS "http://${host}:${PORT}/health" 2>/dev/null || true)"
    if [[ "$body" == *"\"version\":\"${VERSION}\""* ]]; then
      ok "http://${host}:${PORT}/health → ${body}"
      return 0
    fi
    sleep 2
  done
  die "Το /health από τον host δεν απάντησε σωστά: ${body:-καμία απάντηση}"
}

save_credentials() {
  local host="$1" file="/root/${APP}-ct${CTID}-credentials.txt"
  [[ -n "${ADMIN_PASSWORD:-}" ]] || return 0
  umask 077
  cat > "$file" <<EOF
Μητρώο ΤΠΕ (${APP}) — CT ${CTID}, έκδοση ${VERSION}, $(date '+%d/%m/%Y %H:%M')
Διεύθυνση:  http://${host}:${PORT}/
Χρήστης:    admin
Κωδικός:    ${ADMIN_PASSWORD}
Αλλαγή κωδικού: μενού «Αλλαγή κωδικού» ή μέσα στο CT:
  runuser -u mitroo -- env MITROO_CONFIG=/etc/${APP}/config.yaml /opt/${APP}/.venv/bin/python /opt/${APP}/tools/reset_password.py
EOF
  chmod 0600 "$file"
  ok "Στοιχεία σύνδεσης: ${file}"
  printf '\n  Διεύθυνση: http://%s:%s/\n  Χρήστης:   admin\n  Κωδικός:   %s\n\n' "$host" "$PORT" "$ADMIN_PASSWORD"
}

do_install() {
  ct_exists && die "Υπάρχει ήδη CT ${CTID} — χρησιμοποιήστε --update (ή --auto)."
  [[ "$IP" =~ ^[0-9.]+/[0-9]+$ ]] || die "Δώστε --ip σε μορφή IP/μάσκα (π.χ. 192.0.2.60/24)."
  [[ -n "$GW" ]] || die "Δώστε --gw."
  local template host="${IP%/*}"
  template="$(find_template)"
  log "Δημιουργία CT ${CTID} (${HOSTNAME_CT}, ${IP}, ${CORES} πυρήνας, ${MEMORY} MB, ${DISK} GB)"
  pct create "$CTID" "$template" \
    --hostname "$HOSTNAME_CT" \
    --cores "$CORES" --memory "$MEMORY" --swap "$SWAP" \
    --rootfs "${STORAGE}:${DISK}" \
    --net0 "name=eth0,bridge=${BRIDGE},ip=${IP},gw=${GW},firewall=0" \
    --nameserver "${DNS:-$GW}" \
    --unprivileged 1 --features nesting=1 \
    --onboot 1 --start 1 \
    --description "Μητρώο ΤΠΕ (${APP}) — http://${host}:${PORT}/"
  wait_network
  push_files
  local args=(--install --zip "/root/${ZIP_NAME}" --base-url "http://${host}:${PORT}" --port "$PORT")
  [[ -z "$SEED" ]] || args+=(--seed /root/seed.json)
  run_provision "${args[@]}"
  health_from_host "$host"
  save_credentials "$host"
  ok "Εγκαταστάθηκε ${APP} v${VERSION} στο CT ${CTID}"
  echo "  Συμπληρώστε τα στοιχεία της μονάδας: pct exec ${CTID} -- nano /etc/${APP}/config.yaml"
}

do_update() {
  ct_exists || die "Δεν υπάρχει CT ${CTID} — χρησιμοποιήστε --install (ή --auto)."
  if [[ "$(pct status "$CTID" | awk '{print $2}')" != running ]]; then
    log "Εκκίνηση CT ${CTID}"
    pct start "$CTID"
  fi
  wait_network
  push_files
  local args=(--update --zip "/root/${ZIP_NAME}" --port "$PORT")
  [[ $RESET -eq 0 ]] || args+=(--reset-password)
  run_provision "${args[@]}"
  local host
  host="$(ct_ip)"
  health_from_host "${host:-127.0.0.1}"
  save_credentials "${host:-?}"
  ok "Ενημερώθηκε ${APP} σε v${VERSION} (CT ${CTID})"
}

case "$MODE" in
  install) do_install ;;
  update) do_update ;;
esac
