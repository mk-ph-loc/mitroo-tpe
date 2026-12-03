#!/usr/bin/env bash
# Εγκατάσταση/ενημέρωση του Μητρώου ΤΠΕ ΜΕΣΑ στο LXC (Debian 12). Το καλεί το install-lxc.sh.
#
#   provision-inside.sh --install --zip /root/mitroo-tpe-vX.Y.Z.zip --base-url http://<IP>:8000 [--seed seed.json]
#   provision-inside.sh --update  --zip /root/mitroo-tpe-vX.Y.Z.zip
#   Επιλογές: --port 8000 · --no-apt (χωρίς apt) · --no-systemd (χωρίς systemd/cron, για δοκιμές)
#             --reset-password (νέος τυχαίος κωδικός διαχειριστή)
#
# Η ενημέρωση: backup (pre-vX.Y.Z) → νέος κώδικας/venv δίπλα → stop → αλλαγή → migrations →
# start → /health· αν αποτύχει, επιστρέφει τον παλιό κώδικα και τη βάση του backup.
# Δεν πειράζει ποτέ config ή δεδομένα. Ο κωδικός τυπώνεται ως γραμμή «ADMIN_PASSWORD=…».
set -Eeuo pipefail

APP="mitroo-tpe"
APP_USER="mitroo"
SERVICE="mitroo-tpe"
OPT="/opt/${APP}"
ETC="/etc/${APP}"
CONFIG="${ETC}/config.yaml"
DATA="/var/lib/${APP}"
BACKUPS="/var/backups/${APP}"
PORT="8000"
TIMEZONE="Europe/Athens"
BACKUP_CRON="30 2 * * *"   # ημερήσιο backup 02:30
APT_PACKAGES=(python3 python3-venv python3-pip poppler-utils sqlite3 ca-certificates curl cron tzdata)

MODE="" ZIP="" BASE_URL="" SEED="" DO_APT=1 DO_SYSTEMD=1 RESET_PASSWORD=0

log()  { printf '\033[1;34m▶ %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m✔ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m⚠ %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m✖ %s\033[0m\n' "$*" >&2; exit 1; }

usage() { sed -n '2,12p' "$0"; exit "${1:-0}"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --install) MODE=install ;;
    --update) MODE=update ;;
    --zip) ZIP="$2"; shift ;;
    --base-url) BASE_URL="$2"; shift ;;
    --seed) SEED="$2"; shift ;;
    --port) PORT="$2"; shift ;;
    --no-apt) DO_APT=0 ;;
    --no-systemd) DO_SYSTEMD=0 ;;
    --reset-password) RESET_PASSWORD=1 ;;
    -h|--help) usage 0 ;;
    *) warn "Άγνωστη επιλογή: $1"; usage 2 ;;
  esac
  shift
done

[[ $EUID -eq 0 ]] || die "Τρέξτε ως root."
[[ -n "$MODE" ]] || usage 2
[[ -f "$ZIP" ]] || die "Δεν βρέθηκε το πακέτο: ${ZIP:-<κενό>}"
[[ "$PORT" =~ ^[0-9]+$ ]] || die "Μη έγκυρη θύρα: $PORT"
[[ -z "$SEED" || -f "$SEED" ]] || die "Δεν βρέθηκε το seed: $SEED"

as_app() { runuser -u "$APP_USER" -- env MITROO_CONFIG="$CONFIG" "$@"; }
py_app() { as_app "${OPT}/.venv/bin/python" "$@"; }

zip_version() {
  # Έκδοση από το app/__init__.py μέσα στο zip (χωρίς αποσυμπίεση).
  python3 - "$1" <<'PY'
import re, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as zf:
    text = zf.read("mitroo-tpe/app/__init__.py").decode("utf-8")
print(re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1))
PY
}

installed_version() {
  [[ -f "${OPT}/app/__init__.py" ]] || return 0
  sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "${OPT}/app/__init__.py"
}

install_packages() {
  [[ $DO_APT -eq 1 ]] || { warn "Παράλειψη apt (--no-apt)"; return; }
  log "Πακέτα συστήματος: ${APT_PACKAGES[*]}"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y -q --no-install-recommends "${APT_PACKAGES[@]}"
  ln -sf "/usr/share/zoneinfo/${TIMEZONE}" /etc/localtime
  echo "$TIMEZONE" > /etc/timezone
}

ensure_user_and_dirs() {
  if ! id "$APP_USER" >/dev/null 2>&1; then
    log "Χρήστης συστήματος ${APP_USER}"
    useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$APP_USER"
  fi
  install -d -m 0750 -o "$APP_USER" -g "$APP_USER" "$DATA" "${DATA}/files" "$BACKUPS"
  install -d -m 0750 -o root -g "$APP_USER" "$ETC"
}

# Νέος κώδικας + venv στο ${OPT}.new (η υπηρεσία συνεχίζει να τρέχει στο μεταξύ).
prepare_code() {
  local stage="${OPT}.new" tmp
  rm -rf "$stage"
  tmp="$(mktemp -d)"
  log "Αποσυμπίεση $(basename "$ZIP")"
  python3 -m zipfile -e "$ZIP" "$tmp"
  [[ -d "${tmp}/${APP}" ]] || die "Το zip δεν έχει φάκελο ${APP}/ στη ρίζα."
  mv "${tmp}/${APP}" "$stage"
  rm -rf "$tmp"
  find "$stage/proxmox" "$stage/tools" -name '*.sh' -exec chmod 0755 {} + 2>/dev/null || true
  chmod 0755 "$stage"/tools/*.py
  log "Python venv και εξαρτήσεις (μπορεί να πάρει 1–2 λεπτά)"
  python3 -m venv "${stage}/.venv"
  "${stage}/.venv/bin/python" -m pip install -q --disable-pip-version-check --upgrade pip
  "${stage}/.venv/bin/python" -m pip install -q --disable-pip-version-check -r "${stage}/requirements.txt"
  chown -R root:root "$stage"
  chmod -R go-w "$stage"
}

swap_code() {
  rm -rf "${OPT}.prev"
  [[ -d "$OPT" ]] && mv "$OPT" "${OPT}.prev"
  mv "${OPT}.new" "$OPT"
}

write_config() {
  if [[ -f "$CONFIG" ]]; then
    ok "Υπάρχον ${CONFIG} — δεν αλλάζει"
    return
  fi
  [[ -n "$BASE_URL" ]] || die "Πρώτη εγκατάσταση: δώστε --base-url http://<IP>:${PORT}"
  local secret
  secret="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  log "Νέο ${CONFIG}"
  umask 027
  cat > "$CONFIG" <<EOF
# Μητρώο ΤΠΕ — ρυθμίσεις παραγωγής (δημιουργήθηκε $(date '+%d/%m/%Y %H:%M')).
# Συμπληρώστε τα στοιχεία της σχολικής μονάδας και: systemctl restart ${SERVICE}
app:
  env: prod
  secret_key: "${secret}"
  session_minutes: 120
  base_url: "${BASE_URL}"
  timezone: ${TIMEZONE}
  public_qr: true
admin:
  username: admin
  password_hash: ""        # ο κωδικός ζει στη βάση· αλλαγή: UI ή tools/reset_password.py
paths:
  db: ${DATA}/mitroo.db
  files: ${DATA}/files
  backups: ${BACKUPS}
school:
  name: ""
  dde: ""
  principal: ""
  lab_manager: ""
backup: { keep_daily: 14, keep_weekly: 8 }
uploads: { max_mb: 15 }
logging:
  level: INFO
EOF
  chown root:"$APP_USER" "$CONFIG"
  chmod 0640 "$CONFIG"
}

migrate() {
  log "Migrations βάσης"
  py_app "${OPT}/tools/migrate.py"
}

seed_if_requested() {
  [[ -n "$SEED" ]] || return 0
  local tmp
  tmp="$(mktemp -d)"
  install -m 0644 "$SEED" "${tmp}/seed.json"
  chmod 0755 "$tmp"
  log "Αρχική απογραφή από $(basename "$SEED")"
  if ! py_app "${OPT}/tools/seed_db.py" --source "${tmp}/seed.json"; then
    rm -rf "$tmp"
    die "Η εισαγωγή του seed απέτυχε (η βάση έχει ήδη δεδομένα;)"
  fi
  rm -rf "$tmp"
}

set_admin_password() {
  local out password
  log "Κωδικός διαχειριστή"
  out="$(py_app "${OPT}/tools/reset_password.py" --generate)"
  password="$(sed -n 's/^ *Κωδικός: //p' <<<"$out")"
  [[ -n "$password" ]] || die "Δεν ορίστηκε κωδικός διαχειριστή."
  echo "ADMIN_PASSWORD=${password}"
}

write_systemd() {
  [[ $DO_SYSTEMD -eq 1 ]] || { warn "Παράλειψη systemd/cron (--no-systemd)"; return; }
  cat > "/etc/systemd/system/${SERVICE}.service" <<EOF
[Unit]
Description=Μητρώο ΤΠΕ (${APP})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${APP_USER}
Group=${APP_USER}
WorkingDirectory=${OPT}
Environment=MITROO_CONFIG=${CONFIG}
Environment=PYTHONUNBUFFERED=1
ExecStart=${OPT}/.venv/bin/python -m uvicorn --factory app.main:create_app --host 0.0.0.0 --port ${PORT} --workers 1 --no-server-header
Restart=on-failure
RestartSec=3
MemoryMax=600M
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=${DATA} ${BACKUPS}

[Install]
WantedBy=multi-user.target
EOF
  cat > "/etc/cron.d/${SERVICE}" <<EOF
# Ημερήσιο αντίγραφο ασφαλείας του Μητρώου ΤΠΕ (docs/08 §6)
SHELL=/bin/sh
${BACKUP_CRON} ${APP_USER} MITROO_CONFIG=${CONFIG} ${OPT}/.venv/bin/python ${OPT}/tools/backup.py create --prune >/dev/null
EOF
  chmod 0644 "/etc/cron.d/${SERVICE}"
  systemctl daemon-reload
  systemctl enable "$SERVICE" >/dev/null 2>&1
}

svc() {
  [[ $DO_SYSTEMD -eq 1 ]] || return 0
  systemctl "$1" "$SERVICE"
}

health() {
  # health <αναμενόμενη έκδοση>: έως ~45 δευτερόλεπτα
  local expected="$1" body
  [[ $DO_SYSTEMD -eq 1 ]] || return 0
  for _ in $(seq 1 45); do
    body="$(curl -fsS "http://127.0.0.1:${PORT}/health" 2>/dev/null || true)"
    if [[ "$body" == *"\"version\":\"${expected}\""* ]]; then
      ok "/health → ${body}"
      return 0
    fi
    sleep 1
  done
  warn "/health → ${body:-καμία απάντηση}"
  journalctl -u "$SERVICE" -n 30 --no-pager >&2 || true
  return 1
}

do_install() {
  local version
  version="$(zip_version "$ZIP")"
  [[ ! -d "$OPT" || $RESET_PASSWORD -eq 1 ]] || warn "Υπάρχει ήδη ${OPT} — για ενημέρωση χρησιμοποιήστε --update."
  log "Εγκατάσταση ${APP} v${version}"
  install_packages
  ensure_user_and_dirs
  prepare_code
  swap_code
  write_config
  migrate
  seed_if_requested
  set_admin_password
  write_systemd
  svc restart
  health "$version" || die "Η υπηρεσία δεν απάντησε σωστά."
  ok "Εγκαταστάθηκε ${APP} v${version}"
}

do_update() {
  local new old label
  [[ -d "$OPT" && -f "$CONFIG" ]] || die "Δεν υπάρχει εγκατάσταση — χρησιμοποιήστε --install."
  new="$(zip_version "$ZIP")"
  old="$(installed_version)"
  log "Ενημέρωση ${APP} v${old:-?} → v${new}"
  ensure_user_and_dirs
  label="pre-v${new}"
  if [[ -f "${DATA}/mitroo.db" ]]; then
    log "Αντίγραφο ασφαλείας πριν από την ενημέρωση (${label})"
    py_app "${OPT}/tools/backup.py" create --label "$label"
  fi
  prepare_code
  svc stop
  swap_code
  if migrate && write_systemd && svc start && health "$new"; then
    [[ $RESET_PASSWORD -eq 0 ]] || set_admin_password
    ok "Ενημερώθηκε ${APP} v${old:-?} → v${new}"
    return 0
  fi
  rollback "$label"
}

rollback() {
  local label="$1" latest
  warn "Αποτυχία — επαναφορά της προηγούμενης έκδοσης"
  svc stop || true
  [[ -d "${OPT}.prev" ]] || die "Δεν υπάρχει ${OPT}.prev για επαναφορά."
  rm -rf "${OPT}.failed"
  mv "$OPT" "${OPT}.failed"
  mv "${OPT}.prev" "$OPT"
  latest="$(find "$BACKUPS" -maxdepth 1 -type d -name "*_${label}" | sort | tail -n 1)"
  if [[ -n "$latest" ]]; then
    py_app "${OPT}/tools/backup.py" restore "$latest" --yes
  fi
  write_systemd
  svc start || true
  die "Η ενημέρωση απέτυχε· επανήλθε η v$(installed_version) (ο νέος κώδικας: ${OPT}.failed)."
}

case "$MODE" in
  install) do_install ;;
  update) do_update ;;
esac
