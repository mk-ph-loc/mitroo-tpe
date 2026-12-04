# Changelog
Μορφή: [Keep a Changelog](https://keepachangelog.com/) · Εκδόσεις: [SemVer](https://semver.org/)

## [Unreleased]
### Added
- Αναφορές (M3-T01, FR-REP-01/03): ενότητα «Αναφορές» στο μενού με κατάλογο R01–R14 (διαθέσιμες/έρχονται)· **R01 Εξοπλισμός ανά χώρο** και **R02 ανά κατηγορία** με επιλογή πολλών χώρων/κατηγοριών/καταστάσεων, υποστοιχεία, σύνοψη με καταστάσεις ανά ομάδα, εκτύπωση και εξαγωγή XLSX (φύλλα αναφοράς, «Σύνοψη», «Κριτήρια») / CSV. `app/services/reports.py`, `app/web/reports.py`· 7 τεστ.
- R03 Εξοπλισμός ανά μοντέλο (M3-T02): ομάδες «N× ΜΟΝΤΕΛΟ», οι μεγαλύτερες πρώτες· R04 Πίνακας χώρος × κατηγορία από το τρέχον μητρώο ή από οριστική απογραφή (κατηγορίες από τους κανόνες), με σύνολα γραμμών/στηλών, κάθετες κεφαλίδες, εξαγωγή XLSX/CSV· 4 τεστ.
- R07 Απαρχαιωμένα / πλάνο αναβάθμισης (M3-T03): κανόνες **ρυθμιζόμενοι** από το UI (`/reports/r07/rules` — κατηγορίες, απαρχαιωμένα ΛΣ, ελάχιστη RAM/δίσκος, παλιοί επεξεργαστές, μέγιστη ηλικία, επαναφορά προεπιλογών· αποθήκευση στο `setting` με audit)· ομάδες «Προς αντικατάσταση» (παλιός επεξεργαστής/ηλικία), «Προς αναβάθμιση» (ΛΣ/RAM/δίσκος), «Χωρίς στοιχεία συστατικών»· λόγοι και πρόταση ανά μηχάνημα· εξαγωγή XLSX/CSV. `app/domain/obsolescence.py`· 11 τεστ. Στο δείγμα: 51 προς αντικατάσταση, 2 προς αναβάθμιση.
- Δυναμική αναφορά (M3-T04, FR-REP-02): `/reports/custom` — τα φίλτρα της λίστας, επιλογή από 22 στήλες (και δίκτυο, CPU/RAM/δίσκος, εγγύηση, ετικέτες, σημειώσεις), ομαδοποίηση, ταξινόμηση· εκτύπωση και XLSX/CSV με τις επιλεγμένες στήλες· **αποθήκευση ως «αγαπημένη»** με όνομα (έως 50, στο `setting`, με audit) και λίστα στις «Αναφορές» με διαγραφή. `app/services/custom_report.py`· 7 τεστ.
### Changed
- Έκδοση ανάπτυξης 0.3.0.dev0.
- mypy (strict) και για `app/services`, `app/exporters` (όχι μόνο `app/domain`).

## [0.2.0] – 2026-12-04
M2 — Επεξεργασία & δελτίο: τοπικά πεδία, μετακινήσεις/καταστάσεις (και μαζικά), νέο είδος/τοπικά,
συστατικά, συνημμένα/φωτογραφίες, δελτίο μηχανήματος A4, ετικέτες QR. Κάθε αλλαγή με ιστορικό και audit.
### Added
- Επεξεργασία τοπικών πεδίων (M2-T01, FR-AST-05, FR-SYS-05): `/assets/{κωδικός}/edit` — σειριακός, κατηγορία, έτος απόκτησης, χρηματοδότηση, εγγύηση, hostname, IP, MAC, θύρα switch, ετικέτες, σημειώσεις· έλεγχοι και κανονικοποίηση (MAC `AA:BB:…`, IP, hostname RFC 1123, ηη/μμ/εεεε, ετικέτες χωρίς διπλές), μοναδικά MAC/hostname, προστασία από ταυτόχρονη επεξεργασία (409)· κάθε αποθήκευση με αλλαγές γράφει ένα event `edited` και ένα `audit_log` (παλιά → νέα)· το ιστορικό της καρτέλας δείχνει τις αλλαγές.
- `app/domain/fields.py`, `app/services/asset_edit.py`· 24 τεστ.
- Μετακίνηση και αλλαγή κατάστασης (M2-T02, FR-AST-06/07/09): από την καρτέλα («Μετακίνηση / κατάσταση», με σημείωση) και **μαζικά** από τη λίστα (επιλογή γραμμών ή «όλα τα αποτελέσματα του φίλτρου», με επιβεβαίωση)· τα υποστοιχεία ακολουθούν τον γονέα· ένα event `moved`/`status` και ένα `audit_log` ανά είδος· «Αποσύρθηκε» ορίζει `retired_at`· όριο 1.000 ειδών ανά ενέργεια· ιστορικό «Χώρος: Α → Β», «Κατάσταση: Χ → Ψ».
- Νέο είδος (M2-T03, FR-AST-08): `/assets/new` — με κωδικό ΚΤ (νέα παραλαβή) ή **τοπικό** με τον επόμενο `ΤΟΠ-nnnn`· αυτόματη κατηγορία από τους κανόνες της βάσης, `model_key`/σειριακός από την περιγραφή, προαιρετικός γονέας (υποστοιχείο, ένα επίπεδο, παίρνει τον χώρο του γονέα)· event `created`. Σύνδεση τοπικού με ΚΤ από την καρτέλα (κρατά τον τοπικό κωδικό, event `kt_linked`)· ορισμός/αφαίρεση γονικού είδους (μετακίνηση μαζί με τον γονέα)· η περιγραφή τοπικών ειδών επεξεργάζεται. `app/services/asset_create.py`· 18 τεστ.
- Συστατικά (M2-T04): στην καρτέλα προσθήκη τοπικού συστατικού (είδος αυτόματα ή επιλογή, ανάλυση RAM/CPU/δίσκου/ΛΣ), αλλαγή τοπικών, αφαίρεση και επίσημων που αντικαταστάθηκαν (π.χ. αναβάθμιση RAM — η απογραφή κρατά την επίσημη εικόνα)· η σύνοψη μηχανήματος ακολουθεί· event `edited` (`component`) και `audit_log` (`component`). `app/services/components.py`, `domain.components.parse_as`· 7 τεστ.
- Συνημμένα & φωτογραφίες (M2-T05, FR-AST-10, ADR-0013): στην καρτέλα ανέβασμα έως 10 αρχείων JPEG/PNG/PDF (όριο `uploads.max_mb`) με λεζάντα, γκαλερί φωτογραφιών, λίστα εγγράφων, προβολή/λήψη, διαγραφή· τύπος από το περιεχόμενο (όχι από την επέκταση), αφαίρεση EXIF/GPS/σχολίων από φωτογραφίες (κρατιέται ο προσανατολισμός), τυχαία ονόματα αρχείων 0640, απόρριψη διπλότυπων· event + `audit_log`· τα αρχεία μπαίνουν στο backup. `app/domain/uploads.py`, `app/services/attachments.py`, `app/web/attachments.py`· 20 τεστ.
- Δελτίο μηχανήματος A4 (M2-T06, FR-REP-04): `/assets/{κωδικός}/card` — κεφαλίδα σχολείου (από `school:` του config), στοιχεία, QR, συστατικά με σύνοψη, δίκτυο, χώρος για λογισμικό/βλάβες/σημειώσεις, τελευταία 15 γεγονότα, υπογραφή ελέγχου· εμφάνιση σελίδας στην οθόνη και `print.css` για εκτύπωση/PDF· κουμπί «Δελτίο A4» στην καρτέλα. QR σε SVG (`app/services/qr.py`, χωρίς Pillow, χωρίς inline στυλ) προς το σταθερό `<base_url>/qr/<κωδικός>` (προσωρινά → καρτέλα). Νέα εξάρτηση `qrcode`· 7 τεστ.
- Ετικέτες QR (M2-T07, FR-AST-11/09): `/assets/labels` — φύλλα A4 αυτοκόλλητων (24 = 3×8 70×37, 21 = 3×7, 14 = 2×7, 40 = 4×10), παράλειψη θέσεων για μισοχρησιμοποιημένο φύλλο, QR + κωδικός + περιγραφή + χώρος· από «Μαζικές ενέργειες → Ετικέτες QR» (επιλεγμένα ή όλο το φίλτρο) και από την καρτέλα· εκτύπωση χωρίς περιθώρια (`@page labels`).
- Σελίδα προορισμού QR (M2-T07, FR-AUTH-04): `/qr/{κωδικός}` — με σύνδεση → καρτέλα· χωρίς σύνδεση (όταν `app.public_qr`) → δημόσια σελίδα με κωδικό, περιγραφή, κατηγορία, χώρο, κατάσταση (χωρίς σειριακό/δίκτυο/σημειώσεις/ιστορικό) και σύνδεσμο σύνδεσης· άγνωστος κωδικός → 404. `app/services/labels.py`· 12 τεστ.
- Μηνύματα μίας εμφάνισης μετά από ενέργεια (flash στο session)· `static/js/app.js` (επιλογή όλων, μετρητής επιλεγμένων, επιβεβαίωση — όλα λειτουργούν και χωρίς JS)· `app/services/asset_actions.py`· 12 τεστ.
### Migrations
- `0002` πίνακας `attachment` (συνημμένα ειδών).
### Changed
- Έκδοση ανάπτυξης 0.2.0.dev0.

## [0.1.0] – 2026-12-04
Πρώτη εγκαταστάσιμη έκδοση (M1 — Θεμέλια): μητρώο **ανάγνωσης** της απογραφής εκκίνησης.
Σύνδεση διαχειριστή, λίστα ειδών με αναζήτηση/φίλτρα/ομαδοποίηση, καρτέλα είδους, εξαγωγή XLSX/CSV,
εγκατάσταση/ενημέρωση σε Proxmox LXC με ημερήσια αντίγραφα ασφαλείας.
### Migrations
- `0001` αρχικό σχήμα πυρήνα (νέα εγκατάσταση).
### Added
- Σκελετός εφαρμογής (M1-T01): `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `app/__init__.py` (έκδοση 0.1.0.dev0), app factory `app.main:create_app` με `GET /health` → `{"ok": true, "version": …}`, κενά πακέτα `app/web`, `app/services`, `app/domain`.
- Τεστ pytest για `/health` και έκδοση (FR-AUTH-04, FR-SYS-07).
- `tools/check.sh`: check_sensitive, ruff check, ruff format --check, mypy (domain), pytest.
- GitHub Action: job `tests` σε Python 3.11 και 3.13 (`tools/check.sh`).
- Ρυθμίσεις (M1-T02): `app/config.py` με pydantic-settings από YAML, υπερισχύ μεταβλητών `MITROO_<ΕΝΟΤΗΤΑ>__<ΚΛΕΙΔΙ>`, εύρεση αρχείου (`MITROO_CONFIG` → `./config.yaml` → `/etc/mitroo-tpe/config.yaml`), απόρριψη άγνωστων κλειδιών, έλεγχος secret στην παραγωγή, ελληνικά μηνύματα σφάλματος.
- Logging (M1-T02): `app/log.py` — stderr (journald) και προαιρετικό αρχείο με εναλλαγή, ενότητα `logging:` στο config.
- `config.dev.yaml` για ανάπτυξη (διαδρομές στο ignored `var/`).
- Βάση δεδομένων (M1-T03): models πυρήνα (`app/db/models.py`: setting, location, category, category_rule, asset, component, snapshot, snapshot_item, event, audit_log), engine SQLite με WAL/foreign keys/busy timeout (`app/db/session.py`), τύπος `UTCDateTime`, λεξιλόγια με ελληνικές ετικέτες (`app/domain/enums.py`).
- Alembic: `alembic.ini`, `migrations/` και αρχική migration `0001` με CHECK κωδικών (`ΚΤ-nnnnnn`, `ΤΟΠ-nnnn`, τουλάχιστον ένας) και triggers αμεταβλητότητας οριστικών απογραφών (ADR-0009).
- 45 τεστ σχήματος/περιορισμών (upgrade/downgrade, migrations ≡ models, PRAGMA, UNIQUE, CHECK, FK, triggers, UTC).
- Domain (M1-T04): `text` (κανονικοποίηση, homoglyphs, `search_key`, ελληνικό `sort_key` με φυσική σειρά αριθμών), `codes` (κανονικοποίηση `ΚΤ-nnnnnn`/`ΤΟΠ-nnnn`, επόμενος τοπικός κωδικός), `model_key` (χωρίς σειριακούς), `categorize` (προεπιλεγμένοι κανόνες με προτεραιότητα, επεξεργάσιμοι), `components` (RAM/CPU/δίσκος/ΛΣ/κάρτες σε δομημένα στοιχεία, σύνοψη μηχανήματος).
- Seed (M1-T05): `app/services/seed.py` + `tools/seed_db.py` (`--sample` / `--source`, `--db`, `--config`) — χώροι (+ 2 κενοί), κατηγορίες/κανόνες, οριστική απογραφή 233 + 4 υποστοιχεία, assets με συστατικά, events `imported`, audit· μία συναλλαγή, άρνηση σε μη κενή βάση.
- `app/services/schema.py`: `upgrade_schema()` (alembic upgrade head από κώδικα, FR-SYS-03).
- Domain: κατηγορία «Εξάρτημα Η/Υ» για υποστοιχεία (κάρτες, δίσκοι, μνήμες) και `extract_serial()` για σειριακούς μέσα στην περιγραφή.
- Σύνδεση διαχειριστή (M1-T06, ADR-0010): argon2 hash στη βάση, `/login`, `/logout`, `/settings/password`, session cookie (HttpOnly, SameSite=Lax) με αποσύνδεση λόγω αδράνειας, default-deny προστασία σελίδων, CSRF (φόρμα/`X-CSRF-Token`), ασφαλές `next`, περιορισμός αποτυχημένων προσπαθειών, ακύρωση άλλων συνεδριών σε αλλαγή κωδικού· `tools/reset_password.py` (`--generate`).
- Βασικά templates (`base.html`, σύνδεση, αλλαγή κωδικού, προσωρινή αρχική).
- `tools/check.sh`: έλεγχος κάλυψης `app/domain` ≥ 70% (NFR-08).
- Βάση UI (M1-T07, ADR-0011): `base.html` με κύριο μενού 9 ενοτήτων (ενεργή ενότητα, ανενεργές με την έκδοση που έρχονται), αναζήτηση στην κεφαλίδα (→ `/assets?q=`), responsive μενού χωρίς JS, φόρμα αποσύνδεσης, `hx-headers` με CSRF για HTMX.
- `static/`: `css/app.css`, `css/print.css` (A4, κρύβει μενού/κουμπιά, επανάληψη κεφαλίδων πινάκων), `js/htmx.min.js` 2.0.11 τοπικά (`VENDOR.md` με SHA-256), favicon· `/favicon.ico`.
- Headers ασφαλείας σε κάθε απάντηση: CSP `default-src 'self'`, `nosniff`, `Referrer-Policy`, `X-Frame-Options`.
- Φίλτρα templates `date`/`datetime` (`dd/mm/yyyy`, ζώνη `app.timezone`).
- Προσωρινή σελίδα `/assets` (δέχεται την αναζήτηση· η λίστα έρχεται στο M1-T08).
- Τεστ (50): κανένα `http(s)://`/`//` σε templates και CSS, μόνο τοπικά URL στις σελίδες, όχι inline script/style, CSP παντού, μενού, αναζήτηση/escaping, εκτύπωση, ημερομηνίες.
- Λίστα ειδών (M1-T08, FR-AST-01..03): `/assets` με αναζήτηση (κωδικός, περιγραφή, σειριακός, hostname, σημειώσεις — χωρίς τόνους/πεζά-κεφαλαία, ΚΤ = KT), φίλτρα (χώρος, κατηγορία, κατάσταση, ΛΣ, μοντέλο, απογραφή εισαγωγής, μόνο τοπικά, με υποστοιχεία), ομαδοποίηση με μέτρηση («22× …») ανά χώρο/κατηγορία/μοντέλο/κατάσταση/ΛΣ, ταξινόμηση, σελιδοποίηση 25/50/100/200· ζωντανό φιλτράρισμα με HTMX (fragment `partials/asset_results.html`, καθαρό URL), λειτουργεί και χωρίς JS. Αναζήτηση με σκέτο κωδικό → καρτέλα.
- Καρτέλα είδους (M1-T08, FR-AST-04): `/assets/{κωδικός}` — επίσημα στοιχεία από την απογραφή (ανάγνωση), τοπικά στοιχεία, συστατικά με σύνοψη, δίκτυο, υποστοιχεία/γονικό, ιστορικό, εμφανίσεις σε απογραφές· ενότητες Λογισμικό/Βλάβες/Συνημμένα ως «έρχεται». Μη κανονικός κωδικός στο URL → 301, άγνωστος → 404.
- `app/services/assets.py` (`list_assets`, `all_rows`, `filter_options`, `get_asset_detail`)· domain: `text.match_key`/`matches`, `components.os_label`.
- Τεστ (M1-T08, 44): κριτήρια αποδοχής (233 είδη, εργαστήριο → 58), φίλτρα, αναζήτηση, ομαδοποίηση, σελιδοποίηση, ταξινόμηση, HTMX fragment/ιστορικό, καρτέλα, 1.000 είδη (NFR-03).
- Εξαγωγή λίστας ειδών (M1-T09, FR-REP-03, ADR-0012): `/assets.xlsx` και `/assets.csv` με τα ίδια φίλτρα/ταξινόμηση/στήλες με την οθόνη, όλες οι σελίδες· XLSX με πάγωμα κεφαλίδας, αυτόματο φίλτρο, φύλλο ομάδων και φύλλο «Κριτήρια»· CSV UTF-8 με BOM και «;» για το ελληνικό Excel· προστασία από formula/CSV injection. Κουμπιά «Εξαγωγή: XLSX · CSV» πάνω από τα αποτελέσματα.
- `app/exporters/` (`table.py`, `xlsx.py`, `csv_export.py`) — κοινοί εξαγωγείς πινάκων για όλες τις λίστες/αναφορές· νέα εξάρτηση `openpyxl`.
- Τεστ (M1-T09, 20): στήλες αρχείου = στήλες οθόνης, ίδια σειρά, φίλτρα/κριτήρια, υποστοιχεία, ομάδες, μορφή CSV, injection, κεφαλίδες HTTP, σύνδεσμοι.
- Ανάπτυξη σε LXC (M1-T10): `proxmox/install-lxc.sh` (Proxmox host: `--auto|--install|--update|--pack`, Debian 12 unprivileged με nesting, στατική IP, health check από τον host, αρχείο credentials 0600), `proxmox/provision-inside.sh` (χρήστης `mitroo`, venv, `/etc/mitroo-tpe/config.yaml` 0640 μόνο αν λείπει με τυχαίο secret, migrations, προαιρετικό seed, τυχαίος κωδικός διαχειριστή, systemd με sandbox και `MemoryMax`, cron backup)· ενημέρωση με backup πριν, προετοιμασία νέου κώδικα δίπλα, migrations, `/health` και **αυτόματη επαναφορά** κώδικα και βάσης σε αποτυχία.
- `deploy/deploy-mitroo-tpe.ps1` (Windows PowerShell 5.1, UTF-8 με BOM): έλεγχος πακέτου, προαιρετικό tag στο GitHub (`-PushTag`), προαιρετικό mirror Gitea, scp + ssh `install-lxc.sh --auto`· `-Seed`, `-SkipServer`, `-SkipGitea`, `-ResetPassword`. Τιμές σχολείου από `site.local.ps1` (ignored)· νέο πρότυπο `deploy/site.example.ps1`.
- `tools/make_release.py` (zip με `mitroo-tpe/` στη ρίζα, μόνο αρχεία του git, έλεγχος ευαίσθητων, δικαιώματα εκτέλεσης, `--smoke`), `tools/migrate.py`, `tools/backup.py` (`create|prune|list|verify|restore`)· `app/services/backup.py` (online backup SQLite, tar αρχείων, manifest με sha256, διατήρηση ημερήσιων/εβδομαδιαίων/με ετικέτα, επαναφορά).
- Τεστ (M1-T10, 27): backup/διατήρηση/επαναφορά/CLI, migrate, πακέτο (ρίζα, εξαιρέσεις, δικαιώματα), scripts (bash -n, shellcheck, sandbox), PowerShell με BOM, όχι force push, μόνο διευθύνσεις-παραδείγματα.
### Fixed
- Κατηγοριοποίηση σε σχέση με το πρωτότυπο parser: UPS «…800ELCD» δεν είναι οθόνη, «USB HUB» είναι αξεσουάρ, η LG 32LG3000 είναι τηλεόραση.
### Changed
- Τα fixtures web (`client`, `app_settings`, `clock`, `seeded`, `seeded_settings`, `web`, `web_db`) στο `tests/conftest.py` και τα βοηθητικά (`login`, `csrf`, `location_id`, `SAMPLE`, `LAB`) στο `tests/web_helpers.py`.
- Η στήλη «Ποσ.» της λίστας ειδών λέγεται «Ποσότητα» (ίδια με την εξαγωγή).
- Η εφαρμογή ξεκινά ως factory: `uvicorn --factory app.main:create_app` (οι ρυθμίσεις φορτώνονται στην εκκίνηση, όχι στο import).
- `config.example.yaml`: νέα κλειδιά `app.env`, `app.timezone`, ενότητα `logging`.

## [docs-0.0.3] – 2026-12-03
### Changed
- Το αποθετήριο γίνεται δημόσιο: η λίστα απαγορευμένων όρων αφαιρέθηκε από το repo (ούτε hash)· πηγές πλέον `private/forbidden_terms.txt` και GitHub secret `SENSITIVE_TERMS`. Νέες επιλογές `--export-secret`.

## [docs-0.0.2] – 2026-12-03
### Added
- Πολιτική ευαίσθητων στοιχείων (ADR-0008): `private/` (ignored), `tools/check_sensitive.py` με hashed όρους, pre-commit hook, GitHub Action.
- Ανωνυμοποιημένο δείγμα απογραφής (`data/sample/`, `tests/fixtures/`) με `tools/make_sample.py`.
- `config.example.yaml`, `deploy/site.example.ps1`.
### Changed
- Τα έγγραφα δεν περιέχουν πλέον επωνυμία, ονόματα, IP ή πραγματικούς κωδικούς ΚΤ.
- Αποφάσεις: QR ανοιχτό στο LAN, πρώτα έντυπα Π09/Π05, GitHub ως κύριο αποθετήριο.

## [docs-0.0.1] – 2026-12-03
### Added
- Προδιαγραφές (SRS) με FR-IDs, αρχιτεκτονική, μοντέλο δεδομένων, ροές απογραφής, αναφορές/οθόνες, roadmap M1–M9.
- ADR-0001…0007.
- Κανόνες ανάπτυξης με AI: CLAUDE.md, docs/ai/CONTEXT.md, HANDOFF.md, PROMPTS.md.
- Parser εκτύπωσης Κτηματολογίου ΤΠΕ και seed απογραφής 847/13-12-2024.
