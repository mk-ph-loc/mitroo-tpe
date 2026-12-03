# Τρίτα αρχεία JavaScript (τοπικά — NFR-02)

| Αρχείο | Έργο | Έκδοση | Άδεια | Πηγή | SHA-256 |
|---|---|---|---|---|---|
| `htmx.min.js` | htmx | 2.0.11 | BSD Zero-Clause (0BSD) | πακέτο npm `htmx.org`, έκδοση 2.0.11, `dist/htmx.min.js` (χωρίς αλλαγές) | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` |

Αναβάθμιση: `npm pack htmx.org` (με την επιθυμητή έκδοση), αντιγραφή του `dist/htmx.min.js`, ενημέρωση του πίνακα
και της σταθεράς `HTMX_SHA256` στο `tests/test_ui_base.py`.
Ρυθμίσεις htmx: `<meta name="htmx-config">` στο `base.html` (χωρίς inline στυλ/eval, μόνο αιτήματα στον ίδιο server).
