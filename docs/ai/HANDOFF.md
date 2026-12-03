# HANDOFF — τελευταία συνομιλία

**Ημ/νία:** 2026-12-04 · **Έκδοση:** 0.1.0.dev0 · **Task:** M1-T04 (domain: κανονικοποίηση, model_key, κατηγοριοποίηση, συστατικά) ☑

## Έγινε
Όλα καθαρό `app/domain` (χωρίς DB/HTTP), `mypy --strict`, κάλυψη 98%.
- `text.py`: `clean`, `normalize_text` (docs/03 §4: κεφαλαία, κενά, `'''`/`''` → `"`), `strip_accents`, `fold_homoglyphs` (ελληνικά-όμοια-λατινικών σε κυρίως λατινικό κείμενο: «GALAXY ΤΑΒ Α Τ510» → «GALAXY TAB A T510»), `search_key`, **`sort_key`** (χωρίς τόνους, casefold, φυσική σειρά αριθμών: «ΑΙΘΟΥΣΑ 2» < «ΑΙΘΟΥΣΑ 10»).
- `codes.py`: `normalize_kt_code` (λατινικά/πεζά/κενά/παύλες → `ΚΤ-nnnnnn` με ελληνικά), `is_kt_code`, `normalize_local_code` (`τοπ-7` → `ΤΟΠ-0007`), `format_local_code`, `next_local_code`, `InvalidCodeError`. Η έξοδος ικανοποιεί το CHECK της βάσης (ADR-0009).
- `model_key.py`: `model_key(description, serial=None)` — κανονικοποίηση + homoglyphs + αφαίρεση σειριακών (`SN…`, `S/N: …` και το `serial_candidate`). Κωδικοί μοντέλων τύπου `SRW2008P` **δεν** αφαιρούνται.
- `categorize.py`: `CategoryRule`, `DEFAULT_RULES` (18 κανόνες, priority 10…180), `DEFAULT_CATEGORIES` (+ «Λοιπό»), `Categorizer`, `categorize(*texts, rules=None)`. Στο δείγμα: 233/233 κατηγοριοποιημένα, κανένα «Λοιπό».
  - **Διαφορές από το `tools/parse_inventory.py` (διορθώσεις):** «CYBER POWER VALUE 800ELCD» → UPS (όχι Οθόνη), «REEKIN 4-PORT USB HUB» → Αξεσουάρ (όχι Δικτυακός), «LG 32LG3000» → Τηλεόραση (όχι Οθόνη). Ο κανόνας του parser στο `tools/` δεν άλλαξε (θα μεταφερθεί στο M4-T02).
- `components.py`: `classify_component`, `parse_component` → `ParsedComponent(kind, text, data)` με `ram_gb/ram_type/mhz/form`, `vendor/family/model/ghz`, `disk_gb/approx/disk_type/interface/form`, `os_name/os_family/os_version/bits` (διορθώνει «PROFESIONAL/PROFFESIONAL», αφαιρεί «MICROSOFT»), `summarize()` → `MachineSummary` (σύνολο RAM/δίσκων, SSD, CPU, ΛΣ) για FR-TEC-07.
- Τεστ: `test_domain_text.py`, `test_domain_codes.py`, `test_domain_model_key.py`, `test_domain_categorize.py`, `test_domain_components.py` (81 νέα, με τα δεδομένα του `data/sample/`). Σύνολο 146, πράσινα σε 3.13 και 3.11.
- `tools/check.sh`: pytest με `--cov=app/domain --cov-fail-under=70` (NFR-08).

## Εξαρτήσεις
Καμία νέα (το `pytest-cov` ήταν ήδη στο `requirements-dev.txt`).

## Σημειώσεις για το M1-T05 (seed)
- Κωδικοί: `normalize_kt_code` για `code`, `subitems[].code` και `parent_kt_code` πριν από κάθε αποθήκευση.
- Κατηγορίες/κανόνες στη βάση από `DEFAULT_CATEGORIES` / `DEFAULT_RULES` (όχι από τον πίνακα `CATS` του parser — το 03 §5 το αναφέρει, αλλά οι κανόνες του domain είναι πλέον η πηγή). Κατηγοριοποίηση: `categorize(description, " ".join(extra))`.
- `asset.model_key = model_key(description_full, serial_candidate)`· `asset.serial = serial_candidate or None`.
- Συστατικά: `parse_component(text)` → `component.kind`, `parsed_json = data`, `origin='official'`, `ord` κατά σειρά. Τα υποστοιχεία (`subitems`) είναι **assets** με `parent_asset_id` (ADR-0004) — κατηγοριοποιούνται κι αυτά (π.χ. «TP-LINK TG-3269» → προς το παρόν «Λοιπό»· ίσως χρειαστεί κανόνας «Κάρτα δικτύου» / «Δίσκος»).
- Τα tablets έχουν προδιαγραφές μέσα στην περιγραφή («RAM:2 GB … FLASH:32 GB»), όχι σε συστατικά — δεν αναλύονται ακόμη.
- Ημερομηνία απογραφής στο JSON: `dd/mm/yyyy` → `date`.

## Επόμενο task
**M1-T05** `tools/seed_db.py`: εισαγωγή seed (`private/seed` στην παραγωγή, `data/sample` σε dev/τεστ) → snapshot final + assets· τεστ: μεγέθη ανά χώρο όπως στο 03 §5, 4 υποστοιχεία με parent.
