# Μητρώο ΤΠΕ Σχολείου (`mitroo-tpe`)

Τεχνική και διοικητική διαχείριση του εξοπλισμού ΤΠΕ μιας σχολικής μονάδας (Γυμνάσιο/Λύκειο).
Καθρεφτίζει το Κτηματολόγιο ΤΠΕ (απογραφές, αλλαγές, εκκρεμότητες) και εμβαθύνει στο Εργαστήριο Πληροφορικής.

**Κατάσταση:** docs v0.0.3 — προδιαγραφές, σχεδιασμός, προστασία ευαίσθητων. Ο κώδικας ξεκινά στο M1 (βλ. `docs/07_Roadmap.md`).

## Ξεκινήστε από
- `docs/ai/CONTEXT.md` — περίληψη μίας σελίδας
- `docs/01_SRS_Προδιαγραφές.md` — απαιτήσεις (FR-IDs)
- `docs/07_Roadmap.md` — εκδόσεις και tasks
- `CLAUDE.md` — κανόνες για ανάπτυξη με AI

## Δεδομένα εκκίνησης
Τα πραγματικά δεδομένα της σχολικής μονάδας **δεν ανεβαίνουν στο git**: ζουν στο `private/` (ignored).
- `data/sample/` — ανωνυμοποιημένο δείγμα με την ίδια δομή (233 είδη + 4 υποστοιχεία, κωδικοί ΚΤ-9nnnnn) για τεστ και ανάπτυξη.
- `private/seed/` — πραγματική απογραφή (μόνο τοπικά).
- Αναπαραγωγή: `pdftotext -layout inventory.pdf private/seed/layout.txt && python3 tools/parse_inventory.py private/seed/layout.txt private/seed/seed_inventory`
- Ανωνυμοποίηση: `python3 tools/make_sample.py`

## Ευαίσθητα στοιχεία
Ονόματα σχολείου/προσώπων, IP, email και πραγματικοί κωδικοί ΚΤ απορρίπτονται αυτόματα (`tools/check_sensitive.py`, pre-commit hook και GitHub Action). Ενεργοποίηση hook: `git config core.hooksPath .githooks`. Η λίστα όρων δεν βρίσκεται στο repo: τοπικά `private/forbidden_terms.txt`, στο GitHub το secret `SENSITIVE_TERMS`.
