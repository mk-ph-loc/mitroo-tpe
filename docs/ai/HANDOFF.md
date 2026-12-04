# HANDOFF — τελευταία συνομιλία

**Ημ/νία:** 2026-12-04 · **Έκδοση:** 0.6.0.dev0 (τελευταία release 0.5.0) · **Task:** M6-T02 ☑ · M1-T10 ◐ (εκκρεμεί η πρώτη εκτέλεση στο πραγματικό CT από τον χρήστη)

## M6-T01 — βλάβες/αιτήματα (FR-TEC-01)
- **Migration `0007`**: `ticket` (asset_id/seat_id/location_id όλα NULL + SET NULL, title ≤200, description, status, priority, handler — CHECK από τα enums, external_ref ≤100, opened_at, resolved_at, **cost_cents** ≥0, resolution, updated_at· index status+opened_at) και `ticket_note` (ticket_id CASCADE, ts, text, status_from/status_to). docs/03 ενημερώθηκε (`cost` → `cost_cents`).
- Enums `TicketStatus` (open, in_progress, resolved, cancelled), `TicketPriority` (low…urgent), `TicketHandler` (self, keplinet, helpdesk, vendor, municipality) με ετικέτες· Jinja globals `ticket_status_label/priority/handler`, φίλτρο `money`.
- `app/domain/tickets.py`: `TRANSITIONS` (open → in_progress|resolved|cancelled, in_progress → open|resolved|cancelled, resolved/cancelled → open), `can_transition`, `action_label`, `ACTIVE`/`CLOSED`, `parse_cost` («45,50», «1.234,56», «12.50», «€ 30» → λεπτά· όριο 1.000.000 €), `format_cost` («1.234,56 €»), `cost_input`.
- `app/services/tickets.py`: `Target(asset, seat, location)` + `label`· `resolve_target(asset_code|seat_id|location_id)` (από είδος κρατά και χώρο/θέση εκείνης της στιγμής)· `parse_fields` → `TicketError(message, field)`· `create_ticket` (audit `ticket/create`, event `ticket` `{ticket, action: opened, title}` στο είδος, προαιρετικά `asset_status` μέσω `asset_actions.change_status` με σημείωση «Βλάβη #n»)· `update_ticket` → ετικέτες αλλαγμένων (audit μόνο αυτών)· `change_status(ticket, new, form)` (σημείωση `ticket_note` με from/to, επίλυση: resolution + cost, `resolved_at` σε resolved/cancelled, καθαρίζει σε επανάνοιγμα· event `ticket` `{action: status, from, to}`· προαιρετικά `asset_status`)· `add_note`· `TicketFilters(statuses, location_id, handler, q)` + `from_query` (`scope` = active|all|<status>)· `list_tickets` (ενεργές πρώτα, κατά προτεραιότητα· q αριθμός = #id ή αρ. αιτήματος, αλλιώς κείμενο χωρίς τόνους)· `status_counts`, `open_count`, `asset_tickets`, `location_open_tickets`, `total_cost`.
- **Η κατάσταση του είδους αλλάζει μόνο αν το επιλέξει ο χρήστης** (προτείνεται «Με βλάβη» στο άνοιγμα από είδος και «Λειτουργικό» στην επίλυση) — έτσι δεν δημιουργούνται κατά λάθος εκκρεμότητες Κτηματολογίου.
- Web `app/web/tech.py` (μενού «Τεχνικά» ενεργό): `/tech` → `/tech/tickets`· `/tech/tickets` (λίστα + φίλτρα + μετρητές)· `GET/POST /tech/tickets/new` (`?asset=`, `?seat=`, `?location=`· 422 με σφάλμα πεδίου, 404 για άγνωστο στόχο)· `GET/POST /tech/tickets/{id}` (καρτέλα, επεξεργασία)· `POST …/status` (`new` + note/resolution/cost/asset_status) → `#xronologio`· `POST …/notes`. Templates `tech/tickets|ticket_new|ticket_detail|_fields|_macros|not_found.html`. Οι ενέργειες είναι `<details>` με φόρμα (χωρίς JS).
- Ενσωματώσεις: καρτέλα είδους — ενότητα «Βλάβες (n)» + «Νέα βλάβη»· δελτίο A4 — πίνακας βλαβών (έως 10)· ιστορικό — `describe_event` για `ticket`· σελίδα χώρου — «Ενεργές βλάβες», «+ Βλάβη χώρου», «+ Βλάβη θέσης Θn» στη γραμμή θέσης· αρχική — «Ενεργές βλάβες: n»· `locations.is_in_use` μετρά και βλάβες (χώρος με βλάβες δεν διαγράφεται).
- Τεστ: `tests/test_tickets.py` (23). Σύνολο **744**. Καμία νέα εξάρτηση. Οπτικός έλεγχος σε headless Chrome (καρτέλα βλάβης, λίστα).

## M6-T02 — Βιβλίο Συμβάντων (FR-TEC-02, R09)
- **Χωρίς migration.** `app/services/event_log.py`: `KINDS` (ticket, moved, status, created, edited, campaign, import, other — ετικέτες), `DEFAULT_KINDS` (όλα εκτός `import` — εκατοντάδες γραμμές ανά οριστικοποίηση), `event_kind(event)` (τύπος `ticket` → `None`· `origin=import` → import· found/missing → campaign· kt_linked/note → edited· loan/disposed → other), `school_year_start(today)` (1/9).
- `LogFilters(date_from, date_to, location_id, kinds, q, newest_first, errors)` + `from_query(params, today)`: χωρίς `from` → αρχή σχολικού έτους, `from=` κενό → χωρίς όριο· άκυρη ημερομηνία ή λήξη πριν από έναρξη → `errors[from|to]` (η σελίδα δίνει 422 με `aria-invalid`)· `bounds(tz)` = [00:00 τοπικά του `from`, 00:00 της επόμενης από το `to`) σε UTC· `query_string()` (για XLSX/CSV), `period_label()`.
- `build_log(session, filters, tz)` → `EventLog(filters, entries, counts, location)` (+ `shown` ≤ `DISPLAY_LIMIT`=2000, `truncated`, `criteria()`). `LogEntry(ts, kind, title, detail, asset, ticket, location, seat, origin, location_ids)` (+ `code`, `what`, `location_name`, `kind_label`).
  - Events: **τα `ticket` events παραλείπονται** (η βλάβη έρχεται από `ticket`/`ticket_note` — αλλιώς διπλές γραμμές). Τίτλος = ετικέτα τύπου, λεπτομέρειες = `assets.describe_event`, προέλευση = ετικέτα origin.
  - **Χώρος τη στιγμή του γεγονότος**: `_moves` φέρνει όλες τις μετακινήσεις των ειδών (όχι μόνο της περιόδου) και `_location_at` = «από» της πρώτης μετακίνησης μετά το γεγονός, αλλιώς ο τρέχων. Μετακίνηση: χώρος = νέος, το φίλτρο χώρου την πιάνει και στον παλιό. Η θέση (seat) δείχνεται μόνο όταν ο χώρος είναι ο σημερινός (δεν υπάρχει ιστορικό θέσεων).
  - Βλάβες: γραμμή «Βλάβη #n — άνοιγμα» (τίτλος, περιγραφή, αρ. αιτήματος) + μία ανά `ticket_note` («Βλάβη #n — Ανοιχτή → Επιλύθηκε» ή «— σημείωση»· στην επίλυση και το κόστος). Χώρος = της βλάβης, προέλευση = φορέας.
  - Αναζήτηση χωρίς τόνους σε κωδικό, περιγραφή, αρ. αιτήματος, τίτλο, λεπτομέρειες, χώρο.
- `export_log(log, generated_at, tz)` → φύλλα «Βιβλίο Συμβάντων» (Ημερομηνία με ώρα, Τύπος, Συμβάν, Κωδικός, Αφορά, Χώρος, Λεπτομέρειες, Προέλευση / φορέας), «Ανά τύπο», «Κριτήρια». `exporters/xlsx.py`: στήλη `date` με datetime που έχει ώρα → `DD/MM/YYYY HH:MM`.
- Web (router `tech`): `GET /tech/log`, `/tech/log.xlsx`, `/tech/log.csv` (ίδια φίλτρα: `from`, `to`, `loc`, `kind` πολλαπλό, `q`, `order=desc`). Template `tech/log.html`: φίλτρα + γρήγορες περίοδοι (σχολικό έτος, 30 ημέρες, όλα — κρατούν τον χώρο), σύνοψη ανά τύπο, πίνακας με γραμμή-κεφαλίδα ανά ημέρα (`tr.log-day`), κεφαλίδα εκτύπωσης (σχολείο, κριτήρια) και γραμμή υπογραφής (`.log-sign`, μόνο στην εκτύπωση). Κουμπί «Βιβλίο Συμβάντων» στη λίστα βλαβών· R09 → `/tech/log` στον κατάλογο.
- Οπτικός έλεγχος σε headless Chrome (σελίδα + PDF A4), κανένα σφάλμα console.
- Τεστ: `tests/test_event_log.py` (4). Σύνολο **750**. Καμία νέα εξάρτηση.

## Επόμενο: M6-T03
- Πρόγραμμα συντήρησης (FR-TEC-03, Π12): επαναλαμβανόμενες εργασίες με επόμενη ημερομηνία, ολοκλήρωση + σημείωση, υπενθυμίσεις στην αρχική. Οι ολοκληρώσεις να μπουν στο Βιβλίο Συμβάντων ως νέο `KINDS["maintenance"]`.
- Π05 «Αίτημα τεχνικής υποστήριξης» (ticket + asset) έρχεται με τη μηχανή DOCX (M7-T04).

## Release v0.5.0
- `__version__ = "0.5.0"`, CHANGELOG `## [0.5.0] – 2026-12-04` (σχήμα `0004 → 0006`). Πακέτο `mitroo-tpe-v0.5.0.zip` (168 αρχεία, 382 KB) με smoke ✔ (commit `chore(release): v0.5.0`).
- Δοκιμή σε container (Ubuntu, `--no-apt --no-systemd`, εκκίνηση με την εντολή του unit ως `mitroo`): install v0.4.0 (πακέτο από το commit της 0.4.0, seed) + καμπάνια → update v0.5.0 (backup `pre-v0.5.0`, migrate `0004 → 0006`), σύνδεση με τον κωδικό της 0.4.0, `/`, `/about`, είδη, απογραφές, εκκρεμότητες, χρονολόγιο, καμπάνιες (η παλιά ανοίγει), R01/R05/R12, χώροι ✔ (55–215 ms)· ανέβασμα SVG σχεδίου (`mitroo:mitroo 0640` στο `/var/lib/mitroo-tpe/files/plans/…`), θέσεις, σύρσιμο, αποθήκευση, χάρτης με το σημάδι ✔, κανένα σφάλμα console.
- Σημ. δοκιμών Playwright: σε παράθυρο 1280×720 τα «Εκτός σχεδίου» είναι κάτω από την ορατή περιοχή — το ποντίκι δεν φτάνει εκεί (όχι σφάλμα της εφαρμογής)· χρησιμοποιήστε ύψος ≥ 1000.
- **Tag `v0.5.0` από τον χρήστη** (`.\deploy-mitroo-tpe.ps1 .\mitroo-tpe-v0.5.0.zip -PushTag`). Στο GitHub δεν υπάρχουν tags ακόμη — αν ο χρήστης σπρώχνει μόνο στο Gitea, για τη δοκιμή αναβάθμισης χτίζεται το παλιό πακέτο από το commit `chore(release): vX.Y.Z` (`git worktree add`).
- Επόμενη ανάπτυξη: `0.6.0.dev0` (M6 — τεχνική διαχείριση).

## M5-T04 — χάρτης θέσεων + εκτύπωση (FR-LOC-05)
- `plan_positions.floor_map(session, location)` → `FloorMap(location, plan, width, height, pins, seats, unseated)` (+ `radius` = 1,6% της μεγαλύτερης πλευράς, `font`, `code_font`, `unplaced`). `MapPin(marker, cx, cy, codes, more)` σε **απόλυτες μονάδες του σχεδίου** (viewBox)· κωδικοί μόνο για θέσεις, έως `MAX_PIN_CODES`=3 + «+n». `MapRow(marker, assets)`. Το σχέδιο διαβάζεται με `plans.get_plan` (όχι `location.plan` — μένει παλιό στην ίδια συνεδρία μετά από `save_plan`).
- Web: `GET /locations/{id}/map` (`?codes=0` χωρίς κωδικούς στο σχέδιο) → `print/floor_map.html`· κουμπί «Χάρτης θέσεων» στη σελίδα του χώρου. Χωρίς σχέδιο: μόνο ο πίνακας.
- Λύση χωρίς JS/inline style: **ένα inline `<svg viewBox="0 0 W H">`** με το σχέδιο ως `<image href="/plans/…">` (CSP `img-src 'self'`) και τα σημάδια ως `<rect>`/`<text>` με χαρακτηριστικά (όχι `style`). Πάχη γραμμών ως χαρακτηριστικά ανάλογα της ακτίνας — όχι στο CSS, γιατί το CSS υπερισχύει των presentation attributes. Χωρίς `xmlns` στο inline SVG (το τεστ «κανένα εξωτερικό URL» το πιάνει).
- Εκτύπωση: `@page floormap { size: A4 landscape }` + `.floor-map-sheet { page: floormap }` (named pages, ίδιοι browsers με τις ετικέτες), ο πίνακας στην κανονική A4 κατακόρυφη σελίδα. Δοκιμή σε headless Chrome (PDF): σελίδα 1 οριζόντια με 9 θέσεις + είδος, σελίδες 2–3 ο πίνακας, χωρίς σφάλματα.
- Τεστ: +2 στο `tests/test_plan_positions.py`. Σύνολο **709**. Καμία νέα εξάρτηση.

## M5-T03 — τοποθέτηση στο σχεδιάγραμμα (FR-LOC-03)
- **Χωρίς migration** — χρησιμοποιούνται τα υπάρχοντα `seat.plan_x/plan_y` (0005) και `asset.plan_x/plan_y` (0001).
- `app/domain/plans.py`: `parse_coord` (0–1, κόμμα ή τελεία, κενό → None, στρογγυλοποίηση `COORD_DECIMALS`=4, απορρίπτει nan/inf), `format_coord`, `aspect_changed(old, new, ASPECT_TOLERANCE=0.02)`.
- `app/services/plan_positions.py`: `Marker(key, kind, id, label, detail, x, y)` (+ `title`, `placed`, `x_text/y_text`)· `markers(session, location)` = θέσεις (σειρά τους) + **κύρια είδη χωρίς θέση** (τα είδη μιας θέσης ακολουθούν τη θέση)· `save_positions(session, location, form)` — πεδία `x_<key>`/`y_<key>`, `key` = `seat-<id>` | `asset-<id>`· άγνωστα κλειδιά αγνοούνται, σημάδι που λείπει από τη φόρμα μένει ως έχει, κενά = εκτός σχεδίου, μισό ζεύγος → `LocationError`· **πρώτα επικύρωση όλων, μετά αλλαγές**. Είδος: event `edited` `{"fields": {"plan": ["x, y"|None, …]}}` + audit `asset/update`· θέση: audit `seat/update` `{"label", "plan": [x, y]}`. `clear_positions`, `placed_count`. `FIELD_LABELS["plan"]` = «Θέση στο σχέδιο».
- Web: `POST /locations/{id}/positions` (`action=save|clear`) → 303 `#topothetisi`. Στο ανέβασμα σχεδίου χώρου: αν άλλαξε η αναλογία πλευρών **και** υπάρχουν τοποθετημένα σημάδια → flash `error` με προειδοποίηση (δεν αποθηκεύεται κάπου — μόνο τη στιγμή της αντικατάστασης).
- Template: ενότητα `#topothetisi` (μόνο με σχέδιο και σημάδια): φόρμα με πίνακα συντεταγμένων (`<details data-plan-coords open>` — λειτουργεί χωρίς JS), κρυφά `data-plan-canvas`/`data-plan-tray`/`data-plan-help` που εμφανίζει το JS. `{% block scripts %}` φορτώνει το `static/js/plan-editor.js` μόνο σε αυτή τη σελίδα.
- `plan-editor.js`: δημιουργεί κουμπιά-σημάδια από τις γραμμές `tr[data-marker]`, θέση με CSSOM (`el.style.left/top` σε %, επιτρέπεται από το CSP), σύρσιμο με pointer events (**τα move/up στο document** — όταν το σημάδι περνά από τα «Εκτός σχεδίου» στο σχέδιο αλλάζει γονέα και χάνεται το pointer capture), επιλογή + κλικ στην εικόνα, βέλη (0,005 / Shift 0,05), Delete = εκτός σχεδίου, Esc, ένδειξη μη αποθηκευμένων + `beforeunload`. Η αποθήκευση είναι η κανονική υποβολή της φόρμας.
- CSS: `.plan-canvas`, `.plan-marker` (θέσεις μπλε στρογγυλά, είδη καφέ), `.marker-chip`, `.plan-tray`· `[hidden]` ρητά για canvas/tray (το `display` τους υπερισχύει του UA).
- Δοκιμή σε headless Chrome (Playwright, εκτός repo): σύρσιμο από «Εκτός σχεδίου» → (0.25, 0.5) ακριβώς, κλικ, Shift+↓, αποθήκευση, επαναφόρτωση στην ίδια θέση, κανένα σφάλμα console.
- Τεστ: `tests/test_plan_positions.py` (5)· `test_ui_base` σερβίρει το νέο JS. Σύνολο **705**. Καμία νέα εξάρτηση.

## M5-T02 — σχεδιαγράμματα χώρων/κτιρίου (FR-LOC-02, ADR-0014)
- **Migration `0006`**: πίνακας `floor_plan` (location_id UQ NULL — NULL = γενικό κτιρίου, original_name, stored_name UQ, content_type, size_bytes, sha256, width/height > 0, created_at). Το αρχικό σχέδιο `location.plan_attachment_id` **εγκαταλείφθηκε** (ο `attachment` έχει `asset_id NOT NULL`)· ενημερώθηκε το docs/03. `Location.plan` με `cascade="all, delete-orphan"` — χωρίς αυτό το ORM θα έκανε NULL το location_id στη διαγραφή χώρου (= θα «γινόταν» σχέδιο κτιρίου).
- `app/domain/plans.py` (μόνο stdlib): `prepare_plan(data)` → `PreparedPlan(content, content_type, extension, width, height, is_svg)`· PNG/JPEG με τον καθαρισμό του ADR-0013 + `png_size`/`jpeg_size` (SOFn)· `sanitize_svg` (BOM/κενά πριν τη δήλωση, απόρριψη ENTITY και DOCTYPE με `[`, απλός DOCTYPE αφαιρείται, λευκή λίστα `ALLOWED_ELEMENTS`/`ALLOWED_ATTRIBUTES`, `href` μόνο `#` σε `HREF_ELEMENTS`, `safe_css`, viewBox από width/height), σταθερό σε δεύτερο πέρασμα. `looks_like_svg`.
- `app/services/plans.py`: `get_plan(session, location|None)`, `get_plan_by_id`, `save_plan(...)` → `(plan, old_path)` (αντικατάσταση: delete+flush πριν από το insert λόγω UQ· ίδιο sha256 → `UploadError`), `delete_plan` → path, `file_path` (`paths.files/plans/<ab>/<uuid><ext>`, 0640), `max_bytes`. Audit `floor_plan` create/update/delete. Τα αρχεία σβήνονται **μετά** το commit (`attachments.discard_file`).
- Web (στον router `locations`): `POST /locations/building-plan` και `/locations/building-plan/delete` (**δηλωμένα πριν** από το `/locations/{location_id}`), `POST /locations/{id}/plan`, `…/plan/delete`, `GET /plans/{id}` (`?download=1`· για SVG CSP `PLAN_SVG_CSP` = `default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox` — το middleware κάνει `setdefault`, άρα κερδίζει το δικό μας). Η διαγραφή χώρου σβήνει και το αρχείο του σχεδίου. Templates: ενότητα `#sxediagramma` στη σελίδα χώρου (`<img>` με `?v=<sha>`), γενικό σχέδιο και στήλη «Σχέδιο ✓» στο `/locations`. CSS `.floor-plan`.
- Τεστ: `tests/test_plans.py` (16· καθαρισμός με κακόβουλο SVG, XXE/billion laughs, CSS, τύποι, service, migration, web/CSP/login/CSRF). Σύνολο **700**.
- Η κάτοψη του εργαστηρίου (SVG, Θ1–Θ9, Θ1 = LTSP server) **δεν μπαίνει στο git** — βρίσκεται στα έγγραφα του Claude Project (`katopsi-ergastiriou.svg`) και ανεβαίνει από το UI. Δοκιμάστηκε: ο καθαρισμός την αφήνει οπτικά ίδια (0 διαφορετικά pixel).
- Καμία νέα εξάρτηση.

## M5-T01 — CRUD χώρων και θέσεων εργαστηρίου (FR-LOC-01/04)
- **Migration `0005`**: πίνακας `seat` (location_id CASCADE, label ≤20, sort, plan_x/plan_y για το M5-T03, notes· UQ location+label) και `asset.seat_id` (SET NULL)· το `asset` ξαναχτίζεται σε batch mode (τεστ ότι κρατά δεδομένα και το CHECK κωδικού). `location.plan_attachment_id` μένει για το M5-T02.
- `app/services/locations.py`: `list_locations` → `LocationRow(location, assets, seats)`, `get_location`, `create_location`/`update_location` (όνομα Κτηματολογίου μοναδικό χωρίς πεζά-κεφαλαία, `sort` προεπιλογή max+10, `active`· επιστρέφει αλλαγές, audit `location`), `is_in_use`/`delete_location` (μόνο χωρίς είδη και ιστορικό καμπανιών), `parse_labels` («Θ1-Θ12», «1-12», λίστα με κόμμα· σκέτος αριθμός → «Θn»), `add_seats` (≤ `MAX_SEATS`=200, υπάρχουσες αγνοούνται), `get_seat`, `update_seat`, `delete_seat` (αποδεσμεύει τα είδη), `assign_seat` (ίδιος χώρος, **υποστοιχεία ακολουθούν**, event `edited` `{"fields": {"seat": [παλιά, νέα ετικέτα]}}` + audit), `location_assets` (κύρια, ανά θέση). `LocationError(message, field)`.
- `app/web/locations.py` (μενού «Χώροι» ενεργό): `/locations` (κατάλογος + νέος, 422 με σφάλμα πεδίου), `/locations/{id}` (GET/POST στοιχεία, ενεργός), `…/delete`, `…/seats` (προσθήκη), `…/seats/{seat}` (`action=save|delete`), `…/assign` (`seat_<asset id>`). Templates `locations/index|detail|_fields|not_found.html`. Η θέση φαίνεται στην καρτέλα και στο δελτίο είδους· `FIELD_LABELS` έχει seat/quantity/kt_code.
- Τεστ: `tests/test_locations.py` (10). Σύνολο **686**.

## Release v0.4.0
- `__version__ = "0.4.0"`, CHANGELOG `## [0.4.0] – 2026-12-04` (σχήμα `0002 → 0004`). Πακέτο `mitroo-tpe-v0.4.0.zip` (154 αρχεία, 343 KB) με smoke ✔.
- Δοκιμή σε container: install v0.3.0 (seed) → update v0.4.0 (backup `pre-v0.4.0`, migrate 0002→0004), σύνδεση, `/`, απογραφές, εκκρεμότητες, χρονολόγιο, καμπάνιες, R05/R12, XLSX ✔ (15–180 ms)· ανέβασμα του fixture PDF (force), προεπισκόπηση, οριστικοποίηση ✔· νέα καμπάνια + λίστα χώρου ✔.
- Tag `v0.4.0` από τον χρήστη. Επόμενη ανάπτυξη: `0.5.0.dev0` (M5 — χώροι & σχεδιαγράμματα).

## M4-T08 — χρονολόγιο απογραφών (FR-INV-10)
- `inventory_reports.timeline(session)` → `Timeline(points, locations, categories)` (`TimelinePoint`: snapshot, items = κύρια, lines, quantity, by_location, by_category με `db_categorizer`, campaigns που συνδέθηκαν)· `delta(n)`, `series(attr, key)`· `export_timeline` (φύλλα «Χρονολόγιο», «Ανά χώρο», «Ανά κατηγορία»).
- Web `/inventory/timeline` (+ `.xlsx/.csv`) στον `inventory_reports` router· ▲/▼ μεταβολές (`.up/.down`), σύνδεσμος R05 ανάμεσα σε διαδοχικές απογραφές. Κουμπιά στη σελίδα «Απογραφές»: εκκρεμότητες, καμπάνιες, χρονολόγιο, σύγκριση.
- Τεστ: +2 στο `tests/test_inventory_reports.py`. Σύνολο **668**.

## M4-T07 — αναφορές R05 / R12 / R13 (+ R06 στον κατάλογο)
- `app/services/inventory_reports.py`: `compare_snapshots(a_id, b_id)` → `SnapshotComparison` (σύγκριση κατάστασης μόνο αν **και οι δύο** έχουν στήλη· `LookupError`), `export_comparison` (φύλλα «Διαφορές», «Σύνοψη» + κριτήρια)· `check_sheets(location_ids)` → `CheckSheet(location, assets)` (ενεργοί χώροι, μη αποσυρμένα, ταξινόμηση κατηγορία → γονέας → υποστοιχεία)· `campaign_report(campaign)` → `CampaignReport` (checks, progress_rows, added = είδη με created_at ≥ έναρξη, status_changes, `of_result`), `export_campaign` (φύλλα «Έλεγχοι», «Ανά χώρο»), `RESULT_ORDER`.
- `app/web/inventory_reports.py` (**included πριν** από campaigns/reports): `/reports/r05` (`a`,`b`· προεπιλογή οι δύο τελευταίες οριστικές), `.xlsx/.csv`· `/reports/r12?loc=…` (`print/checksheet.html`, ένα φύλλο A4 ανά χώρο με ☐ ✔/✖, 5 κενές γραμμές, υπογραφή· `print.css` αλλαγή σελίδας ανά χώρο)· `/campaigns/{id}/report` + `.xlsx/.csv` (`campaigns/report.html`). Κατάλογος αναφορών: R05, R06 (→ `/inventory/pending`), R12, R13 (→ `/campaigns`) ενεργά.
- Τεστ: `tests/test_inventory_reports.py` (8). Σύνολο **664**.

## M4-T06 — καμπάνια φυσικής απογραφής (FR-INV-07/08, docs/04 Ροή Β, NFR-05)
- **Migration `0004`**: `campaign` (name, state open|closed, started_at, closed_at, linked_snapshot_id, notes), `campaign_check` (campaign_id CASCADE, asset_id, expected_location_id, result unchecked|found|missing|elsewhere, found_location_id, observed_status, comment, checked_at· UQ campaign+asset). Enums `CampaignState`, `CheckResult`. Το τεστ «Σχετικά» διαβάζει πλέον το HEAD δυναμικά.
- `app/services/campaigns.py`: `create_campaign(name, notes, location_ids)` (ένα check ανά μη αποσυρμένο είδος· **μία ανοιχτή καμπάνια τη φορά**), `progress` → `Progress/LocationProgress` (ανά αναμενόμενο χώρο, `NO_LOCATION=0`), `location_checks` (γονικά πριν από υποστοιχεία), `record_check` (elsewhere στον ίδιο χώρο → found· unchecked καθαρίζει checked_at), `scan_found(code|URL QR, location)` (ποσοστιαία αποκωδικοποίηση, είδος εκτός λίστας → προστίθεται), `add_unlisted` (νέο είδος μέσω `create_asset` + found), `close_campaign(unchecked_missing)` → `CloseReport` (events `origin=campaign`: found / missing + status / moved / status· missing που βρέθηκε → unknown), `link_snapshot` (μόνο κλειστή, μόνο οριστική, None = αποσύνδεση), `final_snapshots`. Audit `campaign` create/close/link.
- `describe_event`: found/missing «Καμπάνια «…»», και σημείωση καμπάνιας σε moved/status.
- `app/web/campaigns.py`: `/campaigns` (ιστορικό + νέα με επιλογή χώρων), `/campaigns/{id}` (πρόοδος ανά χώρο με `<meter>`, κλείσιμο ή σύνδεση), `/campaigns/{id}/loc/{loc}` (`?show=todo`· κάρτες με ✔/✖, `<details>` για άλλο χώρο/κατάσταση/σχόλιο, σάρωση, «δεν υπάρχει στη λίστα»), `POST …/checks/{check}`, `…/loc/{loc}/scan`, `…/unlisted`, `…/close`, `…/link`. Χωρίς JS. Jinja globals `campaign_state_label`, `result_label`. CSS `.check-list/.check-item.r-*`.
- Τεστ: `tests/test_campaigns.py` (11), `tests/test_ui_campaigns.py` (6). Σύνολο **650**.
- Η αναφορά καμπάνιας (R13 HTML/XLSX) είναι στο M4-T07.

## M4-T05 — εκκρεμότητες Κτηματολογίου + pending_ack + XLSX (FR-INV-06, docs/04 Ροή Γ, ADR-0003)
- **Migration `0003`**: πίνακας `pending_ack` (kt_code = ΚΤ ή τοπικός κωδικός, kind ∈ `PendingKind`, to_value, acked_at, note· UQ(kt_code, kind, to_value)). Τα τεστ σχήματος δεν έχουν πια σταθερό «0002».
- `PendingKind` (moved, status, new_kt, local, disposed, missing). **Διόρθωση:** οι ετικέτες των enum κλειδώνονται πλέον με (κλάση, τιμή) — τα StrEnum με ίδια τιμή (EventType.STATUS / PendingKind.STATUS) συγκρούονταν στο dict.
- `app/services/pending.py`: `compute_pending(session)` → `PendingList(snapshot, items)` σε σχέση με την τελευταία οριστική (`PendingItem`: kind, code, description, location, from_value, to_value = κλειδί ack, to_label, ack). Κανόνες: τοπικό μη αποσυρμένο → local· ΚΤ εκτός απογραφής (όχι disposed/missing) → new_kt· στην απογραφή: disposed/missing → αντίστοιχη ομάδα, αλλιώς χώρος ≠ (normalize_text) → moved, κατάσταση ≠ της απογραφής και ≠ unknown → status. `acknowledge(keys, note)` (μόνο τρέχουσες, χωρίς διπλά, audit), `unacknowledge`, `parse_key("κωδ|ομάδα|τιμή")`, `export_pending(..., include_acked, format_dt)` (φύλλο «Εκκρεμότητες» + ένα ανά ομάδα + κριτήρια), `ACTIONS` (τι γίνεται στο Κτηματολόγιο).
- Νέα μετακίνηση μετά από «Περάστηκε» → νέα τιμή → ξαναεμφανίζεται. Νέα οριστική απογραφή με τις αλλαγές → εξαφανίζονται.
- `app/web/pending.py` (**included πριν** από τον router απογραφών): `GET /inventory/pending` (`?all=1` και όσα περάστηκαν), `.xlsx`, `.csv`, `POST …/ack` (πολλαπλά `key`, `note`), `POST …/unack` (`unkey` — κουμπί με `formaction` μέσα στη φόρμα της ομάδας). Template `inventory/pending.html` (σύνοψη ανά ομάδα, επιλογή όλων, εκτύπωση). `app.js`: οι φόρμες `data-bulk` δέχονται `data-select-name`.
- Αρχική: αριθμός ανοιχτών εκκρεμοτήτων (`Dashboard.pending_open`)· σύνδεσμος από τη σελίδα «Απογραφές».
- Τεστ: `tests/test_pending.py` (9), `tests/test_ui_pending.py` (6). Σύνολο **625**.

## M4-T04 — προεπισκόπηση / οριστικοποίηση / συγχρονισμός (docs/04 Ροή Α, FR-INV-02..04)
- `app/services/inventory.py`: `snapshot_rows`, `registry_rows` (είδη με ΚΤ εκτός `GONE` = disposed/missing· επίσημα στοιχεία μόνο), `latest_final`, `compare(session, snapshot)` → `Comparison` (against_previous + previous, against_registry, local_assets χωρίς ΚΤ, compare_status = υπάρχει στήλη κατάστασης), `find_duplicates`, `create_preview(parsed, source, filename, content, note, force)` (ίδιος αριθμός ή sha256 → `DuplicateImportError`· διπλός κωδικός στο αρχείο → `InventoryError`· υποστοιχεία ως δικές τους γραμμές με `parent_kt_code`· audit `snapshot/preview` με `quality` + `unparsed`), `discard_preview` (μόνο preview), `SyncOptions` (add, move, describe, quantity, status, reparent, removed = missing|disposed|ignore, `links` νέος ΚΤ → id τοπικού), `finalize` → `SyncReport(counts, new_locations)`: state=final **πρώτα** (μετά αμετάβλητο από triggers), μετά συγχρονισμός με events `origin=import` και `snapshot_id` στο data· νέοι χώροι δημιουργούνται· missing/disposed που ξαναεμφανίζεται → `unknown` («reappeared»)· τα τοπικά πεδία/συστατικά δεν αγγίζονται (αντικαθίστανται μόνο τα `origin=official` συστατικά), `registry_status`, `preview_info`, `list_snapshots`.
- `app/web/inventory.py` (μενού «Απογραφές» ενεργό): `GET /inventory` (ιστορικό + φόρμα), `POST /inventory/upload` (PDF από magic → απευθείας preview· CSV/XLSX → απαιτούν αριθμό/ημερομηνία, αποθήκευση `paths.files/imports/<token>.bin|.json`, καθαρισμός > 24 ώρες), `GET/POST /inventory/map/{token}` (αντιστοίχιση με `guess_mapping`, `action=cancel`), `GET /inventory/{id}` (ποιότητα, διαφορές έναντι προηγούμενης και μητρώου, τοπικά, φόρμα συγχρονισμού με σύνδεση νέων ΚΤ σε τοπικά), `POST …/discard`, `POST …/finalize`. Templates `inventory/index|map|detail|not_found.html`.
- Διπλότυπο: η σελίδα ξαναδείχνει τη φόρμα με «Εισαγωγή παρ' όλα αυτά» (`force=1`, το αρχείο ξαναεπιλέγεται). Το fixture PDF έχει αριθμό 999 = ίδιος με το seed του δείγματος.
- Τεστ: `tests/test_inventory_service.py` (17), `tests/test_ui_inventory.py` (14), βοηθητικά `tests/inventory_helpers.py` (`sample_items`, `parsed_from`, `changed_sample`). Σύνολο **608**.
- Δεν υπολογίζονται ακόμη εκκρεμότητες (M4-T05).

## M4-T03 — importer CSV/XLSX (FR-INV-02)
- `app/importers/tabular.py`: `Table(headers, rows)`, `read_csv` (utf-8-sig → cp1253, Sniffer `;,\t`), `read_xlsx` (read_only, data_only, ακέραια float → «1»), `read_table(filename, data)`, `FIELDS` (συνώνυμα — συγκρίνονται με `search_key` και στις δύο πλευρές· **προσοχή στο τελικό ς → σ**), `FIELD_LABELS`, `REQUIRED` (code, description, location), `guess_mapping`, `parse_mapping(form, width)` (`map_<πεδίο>`), `parse_table(table, mapping, inventory_no, date, school)` → `ParsedInventory` (ίδιο με τον PDF importer· προβλήματα ανά γραμμή στο `quality.unparsed_lines`· `codes_in_text` = γραμμές με κωδικό).
- mypy strict και στο `app.importers`.
- Τεστ: `tests/test_importer_tabular.py` (9, μαζί με round-trip της εξαγωγής XLSX/CSV της εφαρμογής: 237 γραμμές). Σύνολο **569**.

## M4-T02 — importer PDF Κτηματολογίου (FR-INV-02)
- `app/importers/pdf_ktimatologio.py`: `parse_layout(text)` → `ParsedInventory` (inventory_no, inventory_date, school = πρώτη γραμμή «… στις …» πριν από χώρο/είδη, items: `ParsedItem` code/description/quantity/location/**status_text/comment_text** (στήλες μετά την ποσότητα, χωρισμένες με ≥2 κενά)/components/subitems (`#ΚΤ-…,`)/extra, `serial_candidate`, `description_full`· `quality`: codes_in_text (μοναδικοί `ΚΤ-\d{6}`), codes_parsed, unparsed_lines, per_location, without_location, `complete`, `lines()`), `to_seed()` (δομή του seed + status_text/comment_text), `pdf_to_layout(bytes)` (pdftotext σε προσωρινό φάκελο, timeout 60 s), `parse_pdf`, `ParseError`.
- `tools/parse_inventory.py`: CLI (PDF ή layout.txt → `<prefix>.json/.csv`, κατηγορία με τους προεπιλεγμένους κανόνες· exit 0/1/3).
- Fixture `tests/fixtures/inventory_sample_small.pdf` (21 κωδικοί από το ανωνυμοποιημένο δείγμα + γραμμή με κατάσταση, φτιαγμένο με LibreOffice). `.gitignore`: `!tests/fixtures/*.pdf`. CI: poppler-utils, ο έλεγχος «κανένα PDF» εξαιρεί τα fixtures, ο έλεγχος parser διαβάζει «233 είδη, 237 κωδικοί».
- **Δεν δοκιμάστηκε** σε πραγματικό PDF του inventory.sch.gr μετά τη μεταφορά (μόνο στο layout του δείγματος και σε PDF από LibreOffice). Με το πραγματικό 847: `python3 tools/parse_inventory.py <pdf> /tmp/x` → πρέπει «237 = 237 ✔».
- Τεστ: `tests/test_importer_pdf.py` (10). Σύνολο **560**.

## M4-T01 — μηχανή σύγκρισης (`app/domain/diff.py`)
- `Row(code, description, location, quantity, status, components, parent)` + `normalized()`· `normalize_status` (κείμενο Κτηματολογίου → τιμή μητρώου μέσω `_KT_STATUS`· κενό ≡ unknown· άγνωστο → `search_key`)· `ChangeKind` (added, removed, moved, status, described, quantity, reparented + `label`), `KIND_ORDER`· `Change` (kinds, before/after κανονικοποιημένα, `location` = νέος ή παλιός, `components_added/removed`)· `DiffResult` (`of_kind`, `counts`, `by_location`, `unchanged`, `total_a/b`)· `diff(a, b, compare_status=True)` — διπλός κωδικός → `ValueError`.
- Τα **τοπικά** (χωρίς ΚΤ) δεν μπαίνουν στη σύγκριση — ο καλών τα δείχνει χωριστά («Υποψήφια για καταχώριση», docs/03 §4).
- Τεστ: `tests/test_domain_diff.py` (10). Σύνολο **550**.

## Release v0.3.0
- `__version__ = "0.3.0"`, CHANGELOG `## [0.3.0] – 2026-12-04` (χωρίς αλλαγή σχήματος — `0002`). Πακέτο `mitroo-tpe-v0.3.0.zip` με smoke ✔.
- Δοκιμή σε container: install v0.2.0 (seed) → update v0.3.0 (backup, migrate 0002→0002), σύνδεση, `/`, `/about`, R01/R04/R07/custom, XLSX ✔ (5–80 ms).
- Tag `v0.3.0` από τον χρήστη. Επόμενη ανάπτυξη: `0.4.0.dev0` (M4 — απογραφές: diff, importers, εκκρεμότητες, καμπάνιες).

## M3-T05 — πίνακας αρχικής σελίδας + «Σχετικά» (FR-SYS-07)
- `app/services/dashboard.py`: `build_dashboard(session, settings, current_year)` → `Dashboard` (total, quantity, local, by_location/by_category/by_status = `Bar(label, value, link)`, max_*, recent = 10 τελευταία events εκτός `import`, snapshot = τελευταία οριστική, backup = `BackupStatus`, to_replace/to_upgrade από R07)· `backup_status(settings, now)` (stale αν > `BACKUP_WARN_AFTER` = 36 ώρες ή κανένα)· `about(settings)`.
- `app/web/home.py`: `/` (πίνακας), `/about`. Template `home/index.html` (κάρτες αριθμών, `<meter>` αντί για πλάτη σε style — CSP), `home/about.html`· σύνδεσμος «Σχετικά» στο υποσέλιδο όταν υπάρχει σύνδεση.
- Θέσεις για «Εκκρεμότητες Κτηματολογίου» (M4) και «Βλάβες/συντήρηση» (M6) ως κείμενο — να μπουν αριθμοί όταν υλοποιηθούν.
- Τεστ: `tests/test_dashboard.py` (5)· `test_auth_web` ελέγχει πλέον «είδη στο μητρώο». Σύνολο **540**.

## M3-T04 — δυναμική αναφορά + αποθήκευση (FR-REP-02)
- `AssetRow` απέκτησε ip, mac, switch_port, acquired_year, funding, warranty_until, tags, notes.
- `app/services/custom_report.py`: `COLUMNS` (22 `ColumnDef`: key, header, width, get, kind), `DEFAULT_COLUMNS`, `parse_columns` (σειρά καταλόγου), `build(session, query, columns)` → `CustomResult` (rows, groups, criteria), `export_custom` (φύλλα «Αναφορά», «Ομάδες», «Κριτήρια»)· αποθηκευμένες: `SavedReport` (id, name, query string, url), `list_saved`, `save_report` (ίδιο όνομα → αντικατάσταση, ≤ `MAX_SAVED`=50, query ≤ 2000), `delete_saved` — στο `setting` `reports.saved`, audit `setting`.
- Web: `CUSTOM = "custom"` στο `report_page`/`_export` (άρα `/reports/custom`, `.xlsx`, `.csv`), `POST /reports/custom/save`, `POST /reports/saved/{id}/delete`· σελίδα `reports/custom.html` (εμφάνιση έως 2.000 γραμμών, η εξαγωγή όλες)· «Αποθηκευμένες αναφορές» στο `/reports`. Παράμετροι URL = της λίστας + `col` (πολλαπλό) + `title` (για το όνομα στην εξαγωγή).
- Τεστ: `tests/test_custom_report.py` (7). Σύνολο **516**.

## M3-T03 — R07 απαρχαιωμένα / πλάνο αναβάθμισης
- `app/domain/obsolescence.py`: `Rules` (categories, obsolete_os — ετικέτες όπως το φίλτρο ΛΣ, min_ram_gb, min_disk_gb, cpu_patterns, max_age_years· `to_json`/`from_json` ανθεκτικό σε άκυρες τιμές), `assess(rules, summary, os_label, acquired_year, current_year)` → `Assessment(findings)` με `obsolete`, `replace` (cpu/age), `recommendation`, `applies_to`, `parse_list`.
- `services/reports.py`: `load_rules`/`save_rules` (`setting` key `reports.r07.rules`, audit `setting/update`), `report_obsolete(session, params, current_year)` (GroupedReport με ενότητες αντικατάσταση/αναβάθμιση/χωρίς στοιχεία, στήλες Λόγοι/Πρόταση, κριτήρια = κανόνες).
- Web: `BUILDERS["r07"]` (έτος από `date.today()`), `GET/POST /reports/r07/rules` (422 με σφάλματα, «Επαναφορά προεπιλογών»), κουμπί «Κανόνες» στη σελίδα (`rules_url`).
- Τεστ: `tests/test_obsolescence.py` (11). Σύνολο **509**. Δείγμα: 51 αντικατάσταση / 2 αναβάθμιση.

## M3-T02 — R03 ανά μοντέλο, R04 χώρος × κατηγορία
- `reports.report_by_model` (GroupedReport, τίτλος ομάδας «N× model_key», σειρά κατά πλήθος) → `BUILDERS["r03"]`.
- `reports.Pivot` (rows, cols, cells, `cell/row_total/col_total/total`, source) και `pivot_location_category(session, params, snapshot_id=None)`: τρέχον μητρώο με φίλτρα ή απογραφή (`snapshot_item`, κατηγορία από `db_categorizer`, χωρίς φίλτρα· `LookupError` για άγνωστη), `export_pivot` (γραμμή «Σύνολο», στήλη «Σύνολο»).
- Web: `PIVOT = "r04"` — `report_page` → `_pivot_page` (`reports/pivot.html`, επιλογή πηγής `snap` = οριστικές απογραφές, κάθετες κεφαλίδες κατηγοριών)· οι εξαγωγές `.xlsx/.csv` χειρίζονται και το pivot· `snap` περνά στο query string.
- **mypy strict πλέον και σε `app.services`, `app.exporters`** (pyproject· `ignore_missing_imports` για openpyxl/qrcode)· διορθώθηκαν οι τύποι `dict` σε asset_actions/asset_create/components.
- Τεστ: +4 στο `tests/test_reports.py`. Σύνολο **498**.

## M3-T01 — αναφορές R01/R02 (FR-REP-01/03)
- `app/services/reports.py`: `ReportParams.build(locations, categories, statuses, with_subitems)` (πολλαπλές τιμές, άκυρες αγνοούνται), `Section` (rows, count, quantity, by_status), `ReportColumn` (header, width, value(row), kind), `GroupedReport`, `report_by_location` (R01 — σειρά χώρων· επιλεγμένοι κενοί χώροι εμφανίζονται με 0· μέσα: κατηγορία, κωδικός), `report_by_category` (R02 — ελληνική σειρά· μέσα: χώρος, κωδικός), `export_grouped` (στήλη ομάδας + στήλες αναφοράς, «Σύνοψη» με σύνολο, «Κριτήρια»). Πάνω στο `all_rows` της λίστας.
- `app/web/reports.py` (νέος router, μενού «Αναφορές» ενεργό): `/reports` (κατάλογος `CATALOG` R01–R14), `/reports/{code}.xlsx|.csv` (**δηλωμένα πριν** από το `/reports/{code}`), `/reports/{code}` (`BUILDERS` = r01, r02). Παράμετροι URL: `loc`, `cat`, `status` (πολλαπλές), `sub=1`. Template `reports/grouped.html` κοινό για αναφορές με ομάδες — νέα αναφορά = builder + γραμμή στο `BUILDERS`/`CATALOG`.
- Τεστ: `tests/test_reports.py` (7). Σύνολο **494**.

## Release v0.2.0
- `__version__ = "0.2.0"`, CHANGELOG `## [0.2.0] – 2026-12-04` (Migrations: `0002`). Πακέτο `mitroo-tpe-v0.2.0.zip` (116 αρχεία, 245 KB), smoke ✔.
- **Δοκιμή ενημέρωσης σε container:** install v0.1.0 (με seed) → update v0.2.0: backup `pre-v0.2.0`, migration `0001 → 0002`, εκκίνηση ως `mitroo`, σύνδεση με τον κωδικό της 0.1.0, αλλαγή κατάστασης, upload PDF (`mitroo:mitroo 0640` στο `/var/lib/mitroo-tpe/files/attachments/…`), δελτίο, 233 ετικέτες (0,7 s) ✔.
- Tag `v0.2.0` από τον χρήστη (`-PushTag`). Αν δεν έχει εγκατασταθεί ακόμη η 0.1.0, μπορεί να γίνει απευθείας εγκατάσταση της 0.2.0.
- Επόμενη ανάπτυξη: `__version__ = "0.3.0.dev0"` (M3 — αναφορές).

## M2-T07 — ετικέτες QR A4 και σελίδα προορισμού QR (FR-AST-11, FR-AUTH-04)
- `app/services/labels.py`: `LAYOUTS` (3x8, 3x7, 2x7, 4x10 — label, cols, rows, `qr_mm`), `get_layout`, `build_sheet(settings, assets, layout, skip)` → `LabelSheet` (`pages`, `count`, κενές θέσεις `None`), `assets_by_ids` (κρατά τη σειρά, ≤ `MAX_BULK`), `public_info` (μόνο code/description/category/location/status).
- Web: `GET /assets/labels` (`?ids=1,2,3` ή `?all=1&<φίλτρα λίστας>`, `layout`, `skip`· δηλωμένο πριν από το `/assets/{code}`)· `POST /assets/bulk` με `action=labels` → 303 στη σελίδα ετικετών (χωρίς αλλαγές στη βάση)· `GET /qr/{code}`: με σύνδεση → καρτέλα, αλλιώς `qr/public.html` (το middleware ζητά σύνδεση όταν `public_qr: false`), άγνωστος → `qr/not_found.html` 404.
- CSS: `.label-page.l-<key>` με διαστάσεις σε mm (grid)· στην εκτύπωση `page: labels` + `@page labels { margin: 0 }` (named pages — Chrome/Edge ≥ 85, Firefox ≥ 110). **Να γίνει δοκιμαστική εκτύπωση σε απλό χαρτί και σύγκριση με το φύλλο ετικετών** πριν από χρήση αυτοκόλλητων.
- Τεστ: `tests/test_labels.py` (11) + ενημέρωση `test_asset_card` (το `/qr/` χωρίς σύνδεση δίνει πλέον σελίδα, όχι redirect). Σύνολο **487**.

## M2-T06 — δελτίο μηχανήματος A4 (FR-REP-04)
- `app/services/qr.py`: `qr_url(settings, code)` = `app.base_url` + `/qr/` + κωδικός (URL-encoded) — **σταθερό URL** που τυπώνεται στις ετικέτες, άρα να μην αλλάξει· `qr_svg(text, size_mm, label)` → `Markup` `<svg class="qr">` με `<rect>` ανά σειρά (EC M, border 2), χωρίς `style=`.
- `GET /assets/{code}/card` → `templates/print/asset_card.html` (`.sheet` = σελίδα A4 στην οθόνη· `print.css` αφαιρεί το πλαίσιο, `break-inside: avoid` ανά ενότητα). Κεφαλίδα από `settings.school` (κενό → τελείες για χειρόγραφη συμπλήρωση). Ιστορικό: `CARD_EVENTS = 15`. Λογισμικό/Βλάβες: κενές γραμμές μέχρι το M6.
- `GET /qr/{code}` → 303 στην καρτέλα (**προσωρινό** — το M2-T07 φτιάχνει τη σελίδα προορισμού· η διαδρομή είναι δημόσια όταν `app.public_qr`).
- `app.js`: `[data-print]` → `window.print()`.
- Εξάρτηση: `qrcode>=7.4` (στη στοίβα· καθαρή Python, χωρίς Pillow για SVG).
- Τεστ: `tests/test_asset_card.py` (7· το SVG συγκρίνεται κελί-κελί με τον πίνακα του qrcode). Σύνολο **475**.

## M2-T05 — συνημμένα & φωτογραφίες (FR-AST-10, ADR-0013)
- **Migration `0002`** (πίνακας `attachment`) — η πρώτη μετά την 0.1.0: το deploy την εφαρμόζει αυτόματα (`tools/migrate.py`, με backup πριν). Τεστ αναβάθμισης από 0001 με δεδομένα. Τα τεστ backup διαβάζουν πλέον την head δυναμικά (`HEAD`).
- `app/domain/uploads.py`: `sniff` (JPEG/PNG/PDF από magic bytes), `strip_jpeg_metadata` (κρατά μόνο Orientation σε ελάχιστο EXIF little-endian), `strip_png_metadata`, `clean_file`, `display_name`, `UploadError`. Χωρίς Pillow.
- `app/services/attachments.py`: `save_attachment` (όριο `uploads.max_mb`, λεζάντα ≤300, διπλότυπο sha256 ανά είδος, `uuid4().hex + ext`, `os.open(…, 0o640)` + `.part` → rename, event `edited` `{"attachment": {action, name, kind, size}}` + audit `attachment`), `delete_attachment` (επιστρέφει διαδρομή για `discard_file` **μετά** το commit), `file_path`, `max_bytes`.
- `app/web/attachments.py` (νέος router στο `main.py`): `POST /assets/{code}/attachments` (multipart `files` ×≤10, `caption`· έλεγχος Content-Length· αποτυχίες ανά αρχείο σε flash), `GET /attachments/{id}` (inline ή `?download=1`, `filename*` UTF-8, `Cache-Control: private`), `POST /assets/{code}/attachments/{id}/delete`. Καρτέλα: γκαλερί (`object-fit: cover`), λίστα εγγράφων, φόρμα upload.
- Τεστ: `tests/test_attachments.py` (20, με συνθετικά JPEG/PNG που έχουν «GPS»). Σύνολο **468**.

## M2-T04 — συστατικά (origin=local)
- `app/services/components.py`: `add_component` (τοπικό, στο τέλος `ord`), `update_component` (μόνο τοπικά· χωρίς αλλαγή → τίποτα), `remove_component` (και επίσημα — η επίσημη εικόνα μένει στο `snapshot_item.components_json`), `get_component` (ελέγχει ότι ανήκει στο είδος), `ComponentError`. Event `edited` με `{"component": {action add|update|remove, kind, text, origin, before?}}`· `audit_log` entity `component` (create/update/delete).
- `domain.components.parse_as(text, kind)` — ανάλυση με είδος που όρισε ο χρήστης.
- Web: `POST /assets/{code}/components`, `/components/{cid}`, `/components/{cid}/delete` → 303 `#systatika` με flash. Καρτέλα: πίνακας με «Αλλαγή» (`<details>`, μόνο τοπικά) και «Αφαίρεση», φόρμα «Νέο συστατικό». `describe_event` για συστατικά.
- Τεστ: `tests/test_components.py` (7). Σύνολο **448**.

## M2-T03 — νέο είδος, σύνδεση με ΚΤ, υποστοιχεία (FR-AST-08)
- `app/services/asset_create.py`: `NewAsset` (description, location_id, kt_code|None, category_id|None, quantity, status, parent_code, note), `create_asset` (ΚΤ κανονικοποιημένος/μοναδικός, αλλιώς `next_local_code`· κατηγορία από `db_categorizer(session)` = κανόνες της βάσης· γονέας → χώρος του γονέα· event `created` + audit `create`), `link_kt` (μόνο σε τοπικά, κρατά `local_code`, event `kt_linked`), `set_parent` (ένα επίπεδο, όχι αυτό-αναφορά, όχι αν έχει δικά του υποστοιχεία· event `edited` πεδίο `parent` + `move_assets` αν άλλαξε χώρος), `CreateError(message, field)`.
- `asset_edit`: η **περιγραφή** επεξεργάζεται μόνο σε τοπικά είδη (ξαναϋπολογίζει `model_key`)· `FIELD_LABELS` έχει `description`, `parent`.
- Web: `GET/POST /assets/new` (**δηλωμένο πριν από το `/assets/{code}`**, `?parent=…&location_id=…` για προσυμπλήρωση, 422 με σφάλμα στο πεδίο), `POST /assets/{code}/link-kt`, `POST /assets/{code}/parent`. UI: «+ Νέο είδος» στη λίστα, στην καρτέλα «Σύνδεση με κωδικό ΚΤ» (τοπικά), «+ Υποστοιχείο», «Υποστοιχείο του». `describe_event` για `created`, `kt_linked`.
- Τεστ: `tests/test_asset_create.py` (18). Σύνολο **441**.

## M2-T02 — μετακίνηση / κατάσταση, μεμονωμένα και μαζικά (FR-AST-06/07/09)
- `app/services/asset_actions.py`: `load_assets` (έως `MAX_BULK`=1000, όλα υπαρκτά), `move_assets` (υποστοιχεία μαζί — δικό τους event, `with_subitems`), `change_status` (`disposed` → `retired_at`, αλλιώς καθαρίζεται), `parse_note` (≤300), `summary_message`. Ανά είδος: event `moved` `{"from":{location_id,location},"to":{…},"note"}` / `status` `{"from":{status},"to":{status},"note"}` και `audit_log` action `move`/`status`. **Δεν** αποθηκεύονται εκκρεμότητες (θα υπολογίζονται στο M4 από τη διαφορά με την οριστική απογραφή).
- Web: `POST /assets/{code}/move`, `POST /assets/{code}/status` (→ 303 `#istoriko`), `POST /assets/bulk` (`scope=selected` με `ids` ή `scope=all` με `list_query` = τα φίλτρα της λίστας, `action=move|status`, `return_to` μόνο `/assets…`). Μηνύματα με `deps.flash(request, msg, kind)` → εμφανίζονται μία φορά από το `base.html` (`role=status|alert`).
- UI: καρτέλα — `<details>` «Μετακίνηση / κατάσταση»· λίστα — στήλη επιλογής, `<details>` «Μαζικές ενέργειες» μέσα σε `<form data-bulk>` γύρω από τον πίνακα (άρα και στο HTMX fragment). `static/js/app.js`: επιλογή όλων, μετρητής, `confirm()` για `scope=all` — όλα προαιρετικά.
- `services/assets.py`: `location_options()`, `status_options()`, `describe_event` για `moved`/`status`.
- Τεστ: `tests/test_asset_actions.py` (12)· ενημερώθηκαν `test_ui_base` (app.js) και `test_export` (η στήλη επιλογής δεν είναι δεδομένο). Σύνολο **421**.
- Σημ. τεστ: τα POST με flash να γίνονται με `follow_redirects=False`, αλλιώς το ακολουθούμενο GET «καταναλώνει» το μήνυμα· για πολλαπλές τιμές στο httpx `data={"ids": [..]}` (όχι λίστα από tuples).

## M2-T01 — επεξεργασία τοπικών πεδίων (FR-AST-05, FR-SYS-05)
- `app/domain/fields.py`: `FieldError` και κανονικοποίηση — `normalize_serial` (κεφαλαία), `normalize_mac` (`AA:BB:CC:DD:EE:FF` από `-`, `.`, χωρίς διαχωριστικό), `normalize_ip` (IPv4/6), `normalize_hostname` (RFC 1123, πεζά), `parse_year` (1980…τρέχον+1), `parse_date` (ηη/μμ/εεεε, `.`/`-`, ISO), `normalize_tags` (κόμμα/`;`, χωρίς διπλές ανεξάρτητα από πεζά/**τόνους**), `optional_text`, `multiline_text`, `split_tags`.
- `app/services/asset_edit.py`: `FIELDS` (FieldSpec: όνομα, ετικέτα, parser, `unique`), `CATEGORY_FIELD`, `FIELD_LABELS`, `form_values`, `validate` (σφάλματα ανά πεδίο + μοναδικά MAC/hostname «Χρησιμοποιείται ήδη από το ΚΤ-…»), `apply_edit` (optimistic locking με `version_token` = `updated_at`, **ένα** event `edited` με `{"fields": {όνομα: [παλιά, νέα]}}` και **ένα** `audit_log` `asset/update` με before/after μόνο των αλλαγμένων + `code`· χωρίς αλλαγές τίποτα), `category_options`, `describe_change`.
- `app/services/assets.py`: `describe_event()` για το ιστορικό (εισαγωγή, επεξεργασία «Hostname: — → lab-pc-02»).
- Web: `GET/POST /assets/{code}/edit` (μη κανονικός κωδικός → 301, άγνωστος → 404, σφάλματα → 422 με `aria-invalid`/`aria-describedby` και διατήρηση εισαγωγής, ταυτόχρονη αλλαγή → 409 με το νέο σήμα έκδοσης ώστε η δεύτερη αποθήκευση να είναι συνειδητή, επιτυχία → 303 στην καρτέλα `?saved=1|0#stoixeia` με μήνυμα). Κουμπί «Επεξεργασία» στην καρτέλα. Template `assets/edit.html` (fieldsets Αναγνώριση/Δίκτυο/Σημειώσεις, `input type=date` για την εγγύηση).
- **Εκτός φόρμας σκόπιμα:** κατάσταση και χώρος (M2-T02 — δημιουργούν εκκρεμότητες Κτηματολογίου, δικά τους events `status`/`moved`), επίσημα πεδία (κωδικός, περιγραφή, ποσότητα), θέση στον χώρο (`seat`, M5).
- Τεστ: `tests/test_asset_edit.py` (24). Σύνολο **409**, check.sh πράσινο.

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
