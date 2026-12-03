# HANDOFF — τελευταία συνομιλία

**Ημ/νία:** 2026-12-03 · **Έκδοση:** docs v0.0.3 · **Task:** M0 (προδιαγραφές + προστασία ευαίσθητων)

## Έγινε
- SRS (57 FR + 10 NFR), αρχιτεκτονική, μοντέλο δεδομένων, ροές απογραφής, αναφορές/οθόνες, roadmap M1–M9, ADR 0001–0008, κανόνες AI.
- Parser απογραφής (`tools/parse_inventory.py`) επαληθευμένος στην πραγματική απογραφή: 233 είδη + 4 υποστοιχεία = 237 κωδικοί.
- **Ευαίσθητα:** πραγματικά δεδομένα και στοιχεία εγκατάστασης μεταφέρθηκαν στο `private/` (ignored). Ανωνυμοποιημένο δείγμα: `data/sample/`, `tests/fixtures/inventory_sample_layout.txt` (`tools/make_sample.py`). Έλεγχος `tools/check_sensitive.py` + `.githooks/pre-commit` + `.github/workflows/checks.yml`.

## Αποφάσεις χρήστη (2026-12-03)
- CTID και IP: αποφασίστηκαν — βλ. `private/SITE.md` (η IP χρειάζεται επιβεβαίωση γραφής).
- Κατηγορίες εξοπλισμού: εγκρίθηκαν όπως στο 03.
- Σελίδα QR: **ανοιχτή στο LAN** χωρίς σύνδεση (`app.public_qr: true`) — μόνο ανάγνωση βασικών στοιχείων.
- Πρώτα έντυπα DOCX: **Π09 και Π05**.
- Αποθετήριο: GitHub `mk-ph-loc/mitroo-tpe`, **δημόσιο** → η λίστα απαγορευμένων όρων βγήκε από το repo (τοπικά `private/forbidden_terms.txt`, στο GitHub secret `SENSITIVE_TERMS`).

## Ανοιχτά
- Δημιουργία του κενού δημόσιου repo στο GitHub από τον χρήστη (το περιβάλλον AI δεν μπορεί να δημιουργήσει νέο repo).
- Ορισμός του secret `SENSITIVE_TERMS` στο GitHub (αλλιώς το Action αποτυγχάνει στα push).

## Επόμενο task
**M1-T01** Σκελετός repo + `/health` + `tools/check.sh` (με check_sensitive) + GitHub Action για pytest.
