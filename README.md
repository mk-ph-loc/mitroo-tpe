# Μητρώο ΤΠΕ Σχολείου (`mitroo-tpe`)

Τεχνική και διοικητική διαχείριση του εξοπλισμού ΤΠΕ μιας σχολικής μονάδας (Γυμνάσιο/Λύκειο).
Καθρεφτίζει το Κτηματολόγιο ΤΠΕ (απογραφές, αλλαγές, εκκρεμότητες) και εμβαθύνει στο Εργαστήριο Πληροφορικής.

**Κατάσταση:** 0.1.0.dev0 — σκελετός εφαρμογής (M1-T01). Πρόοδος: `docs/07_Roadmap.md`.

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

## Δεδομένα εκκίνησης
Τα πραγματικά δεδομένα της σχολικής μονάδας **δεν ανεβαίνουν στο git**: ζουν στο `private/` (ignored).
- `data/sample/` — ανωνυμοποιημένο δείγμα με την ίδια δομή (233 είδη + 4 υποστοιχεία, κωδικοί ΚΤ-9nnnnn) για τεστ και ανάπτυξη.
- `private/seed/` — πραγματική απογραφή (μόνο τοπικά).
- Αναπαραγωγή: `pdftotext -layout inventory.pdf private/seed/layout.txt && python3 tools/parse_inventory.py private/seed/layout.txt private/seed/seed_inventory`
- Ανωνυμοποίηση: `python3 tools/make_sample.py`

## Ευαίσθητα στοιχεία
Ονόματα σχολείου/προσώπων, IP, email και πραγματικοί κωδικοί ΚΤ απορρίπτονται αυτόματα (`tools/check_sensitive.py`, pre-commit hook και GitHub Action). Ενεργοποίηση hook: `git config core.hooksPath .githooks`. Η λίστα όρων δεν βρίσκεται στο repo: τοπικά `private/forbidden_terms.txt`, στο GitHub το secret `SENSITIVE_TERMS`.
