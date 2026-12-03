# HANDOFF — τελευταία συνομιλία

**Ημ/νία:** 2026-12-04 · **Έκδοση:** 0.1.0 · **Task:** M1-T11 (release v0.1.0) ☑ · M1-T10 ◐ (εκκρεμεί η πρώτη εκτέλεση στο πραγματικό CT από τον χρήστη)

## Release v0.1.0 (M1-T11)
- `app/__init__.py` → `0.1.0`· CHANGELOG: νέα ενότητα `## [0.1.0] – 2026-12-04` (σύνοψη + Migrations `0001`), κενό `[Unreleased]` από πάνω.
- `python3 tools/make_release.py --smoke` → `mitroo-tpe-v0.1.0.zip` (97 αρχεία, 194 KB)· smoke ✔ (migrations, `/health`, backup από το αποσυμπιεσμένο zip). Το zip στάλθηκε στον χρήστη μαζί με το `deploy-mitroo-tpe.ps1`.
- **Tag `v0.1.0`:** το βάζει ο χρήστης από τον υπολογιστή του (`.\deploy-mitroo-tpe.ps1 .\mitroo-tpe-v0.1.0.zip -PushTag -SkipServer`, με `$REPO_DIR` στο site.local.ps1) — το Claude δεν σπρώχνει tags.
- Επόμενη ανάπτυξη (M2): πρώτα `__version__ = "0.2.0.dev0"`.

# M1-T10 (ανάπτυξη σε LXC)

## Έγινε
- **`proxmox/install-lxc.sh`** (Proxmox host, root): `--auto|--install|--update|--pack`, `--ctid --ip --gw [--dns --bridge --storage --template-storage --cores --memory --swap --disk --port --seed --reset-password] <zip>`. Install: πρότυπο debian-12-standard (λήψη αν λείπει), `pct create` unprivileged + `nesting=1`, `onboot`, 1 πυρήνας/768 MB/256 swap/8 GB, αναμονή DNS, `pct push` zip + provision (από το ίδιο το zip) + seed, provision, `/health` από τον host, `/root/mitroo-tpe-ct<ID>-credentials.txt` (0600). Update: start αν είναι σταματημένο, push, provision `--update`, health. Pack: `vzdump` snapshot.
- **`proxmox/provision-inside.sh`** (μέσα στο CT): apt (python3-venv, poppler-utils, sqlite3, curl, cron, tzdata), ζώνη Europe/Athens, χρήστης `mitroo`, φάκελοι 0750, κώδικας+venv στο `/opt/mitroo-tpe.new` (η υπηρεσία συνεχίζει) → αλλαγή, `config.yaml` **μόνο αν λείπει** (τυχαίο secret 48, `env: prod`, `base_url`, κενά στοιχεία σχολείου, 0640 root:mitroo), migrations (`tools/migrate.py`), seed (`--seed`), κωδικός (`reset_password.py --generate` → γραμμή `ADMIN_PASSWORD=` που την πιάνει ο installer και δεν τη δείχνει δύο φορές), systemd unit (`python -m uvicorn` — όχι το script του venv, γιατί το venv μετακινείται· sandbox NoNewPrivileges/PrivateTmp/ProtectSystem=strict/ProtectHome/ReadWritePaths, `MemoryMax=600M`, `--no-server-header`), `/etc/cron.d/mitroo-tpe` (02:30 `backup.py create --prune`). **Update:** backup `pre-vX.Y.Z` → προετοιμασία → stop → αλλαγή → migrate → start → health· αποτυχία → `/opt/mitroo-tpe.failed`, επιστροφή `.prev`, restore του pre-backup, start, exit 1. `--no-apt`, `--no-systemd` για δοκιμές.
- **`deploy/deploy-mitroo-tpe.ps1`** (UTF-8 BOM, CRLF, PS 5.1): φορτώνει `site.local.ps1` (δίπλα στο script / τρέχων φάκελος / `-SiteFile`), ελέγχει όνομα/ρίζα/έκδοση του zip, εξάγει το `install-lxc.sh`, `-PushTag` (tag `vX.Y.Z` από τον κλώνο `$REPO_DIR`, ποτέ σε dev, ποτέ force, ποτέ αν υπάρχει), mirror Gitea αν `$GITEA_URL` (clone/robocopy /MIR /XD .git/commit/tag/push), scp + `ssh -t … install-lxc.sh --auto …` και διαγραφή του seed από τον host. Αποτυχίες tag/Gitea δεν σταματούν το install (exit 1 στο τέλος). Native εντολές: `Invoke-Native` (git, stderr δεν τερματίζει) και `Invoke-Interactive` (ssh/scp, `| Out-Host`).
- **`deploy/site.example.ps1`**: CTID, CT_IP, CT_GW, CT_DNS, PVE_HOST, PVE_STORAGE, PVE_BRIDGE, REPO_DIR, GITEA_URL (διευθύνσεις RFC 5737).
- **Python:** `app/services/backup.py` (online backup με το API του SQLite — πιάνει και το WAL, `integrity_check`, `files.tar.gz`, `manifest.json` με sha256/έκδοση/revision, ατομικό `.tmp-*` → rename, διατήρηση 14 ημερήσια / 8 εβδομαδιαία / 5 με ετικέτα, `verify_backup`, `restore_backup` με `.before-restore`, ασφαλές extract και σε Python 3.11.2 του Debian 12), `tools/backup.py`, `tools/migrate.py`, `tools/make_release.py` (`git ls-files --cached --others --exclude-standard` χωρίς tests/CI, check_sensitive στα αρχεία του πακέτου, δικαιώματα 755 για `proxmox/*.sh`/`tools/*`, έλεγχος ρίζας/απαγορευμένων, `--smoke`: migrate + uvicorn + `/health` + backup από το αποσυμπιεσμένο zip).
- **Δοκιμές σε αυτό το περιβάλλον (Ubuntu 24.04 container, όχι Proxmox):** `make_release --allow-dev --smoke` ✔· `provision-inside.sh --install --no-apt --no-systemd --seed <δείγμα>` ✔ (233 είδη, κωδικός, δικαιώματα αρχείων)· εκκίνηση με την εντολή του unit ως `mitroo` → `/health`, σύνδεση με τον παραγόμενο κωδικό, λίστα ✔· backup ως `mitroo` (εντολή cron) ✔· `--update` σε dev1 ✔ (backup pre-v…, `.prev`)· `--update` σε πακέτο με σκόπιμα χαλασμένη migration → **επαναφορά κώδικα και βάσης** ✔· `systemd-analyze verify` του unit ✔· shellcheck ✔.
- Σφάλμα που βρέθηκε: το `.before-restore` με απλή αντιγραφή αρχείου έχανε τις αλλαγές του WAL → τώρα με backup API. Επίσης `with sqlite3.connect()` δεν κλείνει τη σύνδεση → helper `_db()`.
- Τεστ: `tests/test_backup.py` (12), `tests/test_release.py` (15). Σύνολο **383**, `tools/check.sh` πράσινο (ruff και για τα νέα εργαλεία).
- README (ενότητα εγκατάστασης), 08 §5–6, CHANGELOG, Roadmap ◐.

## ΔΕΝ δοκιμάστηκε (χρειάζεται τον χρήστη)
- Proxmox (`pct`, `pveam`, `vzdump`), systemd/cron μέσα σε unprivileged LXC (ιδίως `ProtectSystem=strict`/`PrivateTmp` — απαιτούν `nesting=1`, που ορίζεται), apt στο Debian 12, PowerShell στα Windows (δεν υπήρχε `pwsh`).
- Αν το systemd αρνηθεί το sandbox μέσα στο CT: σχολιάστε `PrivateTmp`/`ProtectSystem` στο unit και ενημερώστε (θα γίνει διόρθωση στο script).

## Εξαρτήσεις
- Καμία νέα για την εφαρμογή. Dev-only (προαιρετικά): `shellcheck-py` για το τεστ shellcheck (αλλιώς skip).

## Επόμενο
- **M1-T11** Release v0.1.0 (έκδοση 0.1.0, CHANGELOG, zip). Το tag το βάζει ο χρήστης (`-PushTag`).
- Μετά την πρώτη εγκατάσταση: ☑ στο M1-T10 και οπτικός έλεγχος UI (M1-T07..T09).
