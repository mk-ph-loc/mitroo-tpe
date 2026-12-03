# HANDOFF — τελευταία συνομιλία

**Ημ/νία:** 2026-12-04 · **Έκδοση:** 0.1.0.dev0 · **Task:** M1-T05 (`tools/seed_db.py`: seed → snapshot final + assets) ☑

## Έγινε
- `app/services/seed.py` — `seed_inventory(session, source, extra_locations=…) -> SeedReport`. Δεν κάνει commit· ο καλών τυλίγει σε `session.begin()` (όλα ή τίποτα).
  1. Χώροι με τη σειρά εμφάνισης (`official_name` κεφαλαία **χωρίς τόνους**, `sort` 10, 20, …) + κενοί «ΕΡΓΑΣΤΗΡΙΟ ΠΛΗΡ/ΚΗΣ 2», «ΒΙΒΛΙΟΘΗΚΗ» (`DEFAULT_EXTRA_LOCATIONS`).
  2. Κατηγορίες/κανόνες από `DEFAULT_CATEGORIES` / `DEFAULT_RULES`.
  3. Snapshot `preview` → 237 `snapshot_item` (233 + 4 με `parent_kt_code`, `row_hash` sha1) → `final` + `finalized_at` (από εκεί τα triggers το κλειδώνουν).
  4. 237 assets (`status=unknown`, `first/last_seen_snapshot_id`, `model_key`, `serial` από `serial_candidate` ή από την περιγραφή), 4 υποστοιχεία με `parent_asset_id` στον χώρο του γονέα, 314 συστατικά με `parse_component`, 237 events `imported`/`import`, 1 `audit_log` (`snapshot`/`seed`).
  - Κωδικοί πάντα από `normalize_kt_code` (και των υποστοιχείων). `SeedError` για: μη κενή βάση, λάθος JSON/μορφή, άκυρο κωδικό, διπλό κωδικό, άκυρη ημερομηνία, κενό seed.
- `app/services/schema.py` — `alembic_config(db_path)`, `upgrade_schema(db_path)` (FR-SYS-03· το `conftest.py` το χρησιμοποιεί πλέον κι αυτό).
- `tools/seed_db.py` — `--sample` | `--source FILE`, `--db`, `--config`· εφαρμόζει migrations, κάνει seed, τυπώνει σύνοψη ανά χώρο/κατηγορία. Exit 0 / 1 (SeedError) / 2 (ρυθμίσεις).
- Domain: νέα κατηγορία **«Εξάρτημα Η/Υ»** (τελευταίος κανόνας, priority 190: κάρτες δικτύου, δίσκοι, μνήμες, GPU) για τα υποστοιχεία· `extract_serial()` στο `model_key.py`.
- Docs: 03 §5 (κανόνες από domain, σειριακός, εκτέλεση), README (`seed_db.py --sample`), CHANGELOG, Roadmap ☑, CONTEXT.
- Τεστ: `tests/test_seed.py` (19 + παραμετρικά) — μεγέθη ανά χώρο 83/58/58/14/7/7/6 = 233, 9 χώροι, 4 υποστοιχεία με parent, απογραφή final αμετάβλητη, 314 συστατικά, events/audit, κανονικοποίηση λατινικών KT, ατομικότητα σε λάθος seed, CLI από άκρη σε άκρη. Σύνολο 173, πράσινα σε 3.13 και 3.11. Το ruff ελέγχει και το `tools/seed_db.py`.

## Αποτέλεσμα στο δείγμα (ανά κατηγορία)
Φορητός 36 · Οθόνη 32 · Σταθμός εργασίας 31 · Tablet 30 · Ρομποτική 20 · Ηχεία 16 · Πληκτρολόγιο 12 · Δικτυακός 11 · Ποντίκι 10 · Βιντεοπροβολέας 8 · Εκτυπωτής 8 · Διαδραστικό 5 · Mini PC 5 · Εξάρτημα 4 · Αξεσουάρ 3 · UPS 3 · Server 1 · Σαρωτής 1 · Τηλεόραση 1.

## Για τον χρήστη (πραγματικά δεδομένα — μόνο τοπικά)
`python3 tools/seed_db.py --source private/seed/seed_inventory.json --db /tmp/dokimi.db` για επαλήθευση στην πραγματική απογραφή 847 (αναμένονται τα ίδια μεγέθη ανά χώρο). Στο LXC θα γίνει στο M1-T10.

## Σημειώσεις
- Είδη που αποσύρονται δεν διαγράφονται (FK `event.asset_id` χωρίς cascade).
- Για άλλες εισαγωγές (M4) ο ίδιος κανόνας: γραμμές σε `preview`, μετά `final` + `finalized_at` στο ίδιο flush.
- Η εφαρμογή ακόμη δεν ανοίγει τη βάση (θα χρειαστεί στο M1-T06/T08).
- Παραμένει η `DeprecationWarning` της Starlette για `httpx` → `httpx2`.

## Εξαρτήσεις
Καμία νέα.

## Επόμενο task
**M1-T06** Auth μοναδικού διαχειριστή (argon2, session, CSRF, αδράνεια) + `tools/reset_password.py`· τεστ login/logout/προστασίας σελίδων (FR-AUTH-01..04, NFR-06).
