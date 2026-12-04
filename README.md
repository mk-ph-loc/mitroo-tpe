# Μητρώο ΤΠΕ Σχολείου (`mitroo-tpe`)

Τεχνική και διοικητική διαχείριση του εξοπλισμού ΤΠΕ μιας σχολικής μονάδας (Γυμνάσιο/Λύκειο).
Καθρεφτίζει το Κτηματολόγιο ΤΠΕ (απογραφές, αλλαγές, εκκρεμότητες) και εμβαθύνει στο Εργαστήριο Πληροφορικής.

**Κατάσταση:** 0.3.0 — μητρώο με επεξεργασία και αναφορές (R01–R04, R07, δυναμική): λίστα/φίλτρα/καρτέλα, εξαγωγή XLSX/CSV, επεξεργασία, μετακινήσεις/καταστάσεις (και μαζικά), νέα/τοπικά είδη, συστατικά, συνημμένα, δελτίο A4, ετικέτες QR· εγκατάσταση σε LXC. Πρόοδος: `docs/07_Roadmap.md`.

## Ξεκινήστε από
- `docs/ai/CONTEXT.md` — περίληψη μίας σελίδας
- `docs/01_SRS_Προδιαγραφές.md` — απαιτήσεις (FR-IDs)
- `docs/07_Roadmap.md` — εκδόσεις και tasks
- `CLAUDE.md` — κανόνες για ανάπτυξη με AI

## Ανάπτυξη (τοπικά)
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
git config core.hooksPath .githooks
tools/check.sh                                   # ευαίσθητα, ruff, mypy, pytest
MITROO_CONFIG=config.dev.yaml .venv/bin/python tools/seed_db.py --sample   # σχήμα + δείγμα απογραφής (var/mitroo.db)
MITROO_CONFIG=config.dev.yaml .venv/bin/python tools/reset_password.py     # κωδικός διαχειριστή (χρήστης: admin)
MITROO_CONFIG=config.dev.yaml .venv/bin/uvicorn --factory app.main:create_app --reload   # http://127.0.0.1:8000/health
```

Ρυθμίσεις: `config.dev.yaml` για ανάπτυξη· στην παραγωγή `/etc/mitroo-tpe/config.yaml` (πρότυπο: `config.example.yaml`). Κάθε κλειδί αντικαθίσταται από `MITROO_<ΕΝΟΤΗΤΑ>__<ΚΛΕΙΔΙ>`.

## Εγκατάσταση στον Proxmox (LXC)
Από τα Windows, με ένα πακέτο έκδοσης και το `deploy/deploy-mitroo-tpe.ps1` (UTF-8 με BOM):
```powershell
# μία φορά: αντιγράψτε deploy\site.example.ps1 → site.local.ps1 (δίπλα στο script) και συμπληρώστε CTID/IP/Proxmox
cd $env:USERPROFILE\Downloads
Unblock-File .\deploy-mitroo-tpe.ps1
.\deploy-mitroo-tpe.ps1 .\mitroo-tpe-vX.Y.Z.zip                       # νέο CT ή ενημέρωση
.\deploy-mitroo-tpe.ps1 .\mitroo-tpe-vX.Y.Z.zip -Seed .\seed_inventory.json   # πρώτη εγκατάσταση με την απογραφή
.\deploy-mitroo-tpe.ps1 .\mitroo-tpe-vX.Y.Z.zip -PushTag -SkipServer   # μόνο tag vX.Y.Z στο GitHub
```
Προαπαιτούμενα: Git και OpenSSH στα Windows (`winget install --id Git.Git -e`), πρόσβαση SSH ως root στον Proxmox.
Ο κωδικός SSH ζητείται δύο φορές (scp και ssh). Ο κωδικός διαχειριστή της εφαρμογής εμφανίζεται στο τέλος και
γράφεται στο `/root/mitroo-tpe-ct<ID>-credentials.txt` του Proxmox.

- Πακέτο: `python3 tools/make_release.py [--smoke]` → `mitroo-tpe-vX.Y.Z.zip` (φάκελος `mitroo-tpe/` στη ρίζα, μόνο αρχεία του git).
- Στον Proxmox: `proxmox/install-lxc.sh --auto|--install|--update|--pack` · μέσα στο CT: `proxmox/provision-inside.sh`.
- Ενημέρωση: backup `pre-vX.Y.Z` → νέος κώδικας → migrations → `/health`· σε αποτυχία αυτόματη επαναφορά κώδικα και βάσης.
- Αντίγραφα: ημερήσια 02:30 (cron) στο `/var/backups/mitroo-tpe/` — `tools/backup.py create|list|verify|restore`.

## Δεδομένα εκκίνησης
Τα πραγματικά δεδομένα της σχολικής μονάδας **δεν ανεβαίνουν στο git**: ζουν στο `private/` (ignored).
- `data/sample/` — ανωνυμοποιημένο δείγμα με την ίδια δομή (233 είδη + 4 υποστοιχεία, κωδικοί ΚΤ-9nnnnn) για τεστ και ανάπτυξη.
- `private/seed/` — πραγματική απογραφή (μόνο τοπικά).
- Αναπαραγωγή: `pdftotext -layout inventory.pdf private/seed/layout.txt && python3 tools/parse_inventory.py private/seed/layout.txt private/seed/seed_inventory`
- Ανωνυμοποίηση: `python3 tools/make_sample.py`

## Ευαίσθητα στοιχεία
Ονόματα σχολείου/προσώπων, IP, email και πραγματικοί κωδικοί ΚΤ απορρίπτονται αυτόματα (`tools/check_sensitive.py`, pre-commit hook και GitHub Action). Ενεργοποίηση hook: `git config core.hooksPath .githooks`. Η λίστα όρων δεν βρίσκεται στο repo: τοπικά `private/forbidden_terms.txt`, στο GitHub το secret `SENSITIVE_TERMS`.
