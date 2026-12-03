# CLAUDE.md — Κανόνες για ανάπτυξη με AI στο `mitroo-tpe`

Απαντάς στα **ελληνικά**. Ο κώδικας και τα ονόματα μεταβλητών είναι **αγγλικά**· τα κείμενα UI είναι ελληνικά.

## Διάβασε πρώτα
1. `docs/ai/CONTEXT.md` — τι είναι το έργο (1 σελίδα)
2. `docs/ai/HANDOFF.md` — πού μείναμε
3. Την κάρτα του task στο `docs/07_Roadmap.md` και τα FR που αναφέρει στο `docs/01_SRS_Προδιαγραφές.md`
4. Μόνο όταν χρειάζεται: `02` αρχιτεκτονική, `03` μοντέλο δεδομένων, `04` ροές, `05` αναφορές/οθόνες, `adr/`

## Στοίβα (μην αλλάζει χωρίς ADR)
Python 3.11+ · FastAPI · Jinja2 · HTMX (τοπικό `static/js/htmx.min.js`) · SQLAlchemy 2.0 typed · Alembic · SQLite WAL · openpyxl · docxtpl · qrcode · argon2-cffi · pydantic-settings · pytest · ruff · mypy (domain). Συστήματος: poppler-utils.

## Δομή και εξαρτήσεις
`app/web` → `app/services` → `app/domain` (καθαρό, χωρίς DB/HTTP). Οι `services` χρησιμοποιούν `app/db`, `app/importers`, `app/exporters`. Ένα router ανά ενότητα μενού. Τα templates στο `app/templates/<ενότητα>/`, τα fragments HTMX στο `partials/`.

## Συμβάσεις
- Έκδοση μόνο στο `app/__init__.py`.
- Ρυθμίσεις μόνο από `config.yaml`. Τίποτα hardcoded (IP, διαδρομές, κωδικοί).
- Κάθε αλλαγή σε asset → `event` + `audit_log` μέσω του service (ποτέ απευθείας από router).
- Οι απογραφές με `state=final` είναι **αμετάβλητες**.
- Οι εκκρεμότητες Κτηματολογίου **υπολογίζονται** (diff)· αποθηκεύεται μόνο το `pending_ack`.
- Ημερομηνίες: αποθήκευση ISO/UTC, εμφάνιση `dd/mm/yyyy`, ζώνη Europe/Athens.
- Ελληνική ταξινόμηση με συνάρτηση `domain.text.sort_key` (αφαίρεση τόνων, casefold).
- Κάθε τεστ αναφέρει FR-ID στο docstring, όπου υπάρχει.
- Commits: `feat(scope): περιγραφή [M1-T03]` (Conventional Commits). Το hook `.githooks/pre-commit` πρέπει να είναι ενεργό (`git config core.hooksPath .githooks`).

## Definition of Done
Τεστ γραμμένα · `tools/check.sh` πράσινο · migration αν άλλαξε το σχήμα · CHANGELOG (Unreleased) · ☑ στο Roadmap · νέο `docs/ai/HANDOFF.md` · ADR αν πάρθηκε απόφαση.

## Απαγορεύσεις
- Καμία εξωτερική κλήση/CDN/γραμματοσειρά από internet.
- Καμία αλλαγή σε υπάρχουσα migration.
- Καμία προσθήκη εξάρτησης χωρίς αιτιολόγηση στο HANDOFF.
- **Κανένα ευαίσθητο στοιχείο στο git:** επωνυμία σχολείου, ονόματα προσώπων, IP/host του δικτύου, email, πραγματικοί κωδικοί ΚΤ, σειριακοί. Πραγματικά δεδομένα → `private/` ή `config.yaml` (ignored). Στα τεστ μόνο `data/sample/` και `tests/fixtures/` (ανωνυμοποιημένα, ΚΤ-9nnnnn). Πριν από κάθε commit: `python3 tools/check_sensitive.py`.
- Μην ξαναγράφεις αρχεία που δεν αφορούν το task.

## Ανάπτυξη/εγκατάσταση
Ακολουθεί το proxmox-lxc-app-kit: CT και IP από `private/SITE.md`, hostname `mitroo-tpe`, `/opt/mitroo-tpe`, `/etc/mitroo-tpe/config.yaml`, `/var/lib/mitroo-tpe`, `/var/backups/mitroo-tpe`, service `mitroo-tpe`, θύρα 8000, `/health`. Zip με φάκελο `mitroo-tpe/` στη ρίζα· `deploy-mitroo-tpe.ps1` σε UTF-8 με BOM· ποτέ force push.
