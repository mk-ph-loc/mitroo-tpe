# Changelog
Μορφή: [Keep a Changelog](https://keepachangelog.com/) · Εκδόσεις: [SemVer](https://semver.org/)

## [Unreleased]
### Added
- Σκελετός εφαρμογής (M1-T01): `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `app/__init__.py` (έκδοση 0.1.0.dev0), app factory `app.main:create_app` με `GET /health` → `{"ok": true, "version": …}`, κενά πακέτα `app/web`, `app/services`, `app/domain`.
- Τεστ pytest για `/health` και έκδοση (FR-AUTH-04, FR-SYS-07).
- `tools/check.sh`: check_sensitive, ruff check, ruff format --check, mypy (domain), pytest.
- GitHub Action: job `tests` σε Python 3.11 και 3.13 (`tools/check.sh`).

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
