# -*- coding: utf-8 -*-
"""Μετατρέπει την εκτύπωση απογραφής του Κτηματολογίου ΤΠΕ (pdftotext -layout) σε JSON/CSV.
Χρήση: python3 parse_inventory.py invl.txt out_prefix
"""
import re, sys, json, csv

SKIP = re.compile(r"^(Ψηφιακά|υπογεγραμμένο|από |Ημερομηνία|\d{4}\.\d{2}\.\d{2}|\d{1,2}:\d{2}|Κτηματολόγιο υποδομών|στις$|Απογραφή$|::$|Κωδ\.|Κτημ\.|Εκτυπώθηκε|[A-ZΑ-Ω]+$)")
SIGN = re.compile(r"^[A-ZΑ-Ω]+$")
LOC = re.compile(r"^\s*(.+?) στις (\d{2}/\d{2}/\d{4})\s*$")
HEAD = re.compile(r"Απογραφή:\s*(\d+)\s+(\d{2}/\d{2}/\d{4})")
ITEM = re.compile(r"^\s*(ΚΤ-\d+)\s+(.*?)\s{2,}(\d+)\s*$")
COMP = re.compile(r"^\s+-\s+(.*)$")
SUB = re.compile(r"^#(ΚΤ-\d+),\s*(.*)$")

CATS = [
    ("Φορητός Η/Υ", r"NOTEBOOK|NETBOOK|PROBOOK|THINKPAD|ELITEBOOK"),
    ("Tablet", r"ANDROID|GALAXY ΤΑΒ|GALAXY TAB"),
    ("Διαδραστικό σύστημα", r"WM75B"),
    ("Mini PC / OPS", r"OPS mini pc"),
    ("Server", r"System x|SERVER"),
    ("Οθόνη", r"LCD|LED|CRT|E2421HN|FHD 24|SYNCMASTER|BENQ E700|ULTRASHARP"),
    ("Βιντεοπροβολέας", r"EPSON EB|HITACHI CP|VIEWSONIC PA|EB-X6"),
    ("Εκτυπωτής / Πολυμηχάνημα", r"LASER|INKJET|PHOTOSMART|BIZHUB|WORKFORCE"),
    ("Σαρωτής", r"SCANJET"),
    ("Δικτυακός εξοπλισμός", r"SWITCH|TL-S|PORT|HUB|WAP|ADSL|SPEEDPORT|SRW|EZXS"),
    ("UPS", r"UPS|CYBER POWER"),
    ("Ρομποτική / STEM", r"LEGO|micro:bit|POLYTECH|RASPBERRY"),
    ("Πληκτρολόγιο", r"KBD|KB216|ΠΛΗΚΤΡΟΛΟΓΙΟ"),
    ("Ποντίκι", r"MS116|OPTICAL USB"),
    ("Ηχεία / Ήχος", r"LOGITECH S120|LOGITECH Z|EDIFIER|ESPERANZA|SKYTEC|AKAI|CONCEPTUM"),
    ("Τηλεόραση", r"32LG3000"),
    ("Αξεσουάρ / Αποθήκευση", r"FLASH|USB HUB|HDMI"),
    ("Σταθμός εργασίας", r"VOSTRO 3|DC7900|THINKCENTRE|ALTEC|PLATO|QUEST|OPTIPLEX"),
]

def category(desc):
    for c, rx in CATS:
        if re.search(rx, desc, re.I):
            return c
    return "Λοιπό"

def parse(path):
    meta, items, loc, last, last_kind = {}, [], None, None, None
    for raw in open(path, encoding="utf-8"):
        line = raw.rstrip("\n")
        s = line.strip()
        if not s:
            continue
        if (m := HEAD.search(s)):
            meta = {"inventory_no": m.group(1), "inventory_date": m.group(2)}; continue
        if "Δεν υπάρχει απογεγραμμένος" in s:
            continue
        if (m := ITEM.match(line)):
            last = {"code": m.group(1), "description": m.group(2).strip(), "quantity": int(m.group(3)),
                    "location": loc, "components": [], "subitems": [], "extra": []}
            items.append(last); last_kind = "item"; continue
        if (m := COMP.match(line)) and last:
            t = m.group(1).strip()
            if (sm := SUB.match(t)):
                last["subitems"].append({"code": sm.group(1), "description": sm.group(2).strip()}); last_kind = "sub"
            else:
                last["components"].append(t); last_kind = "comp"
            continue
        if (m := LOC.match(line)):
            name = m.group(1).strip()
            if name.startswith("ΗΜΕΡΗΣΙΟ") or name.startswith("Απογραφή"):
                meta["school"] = name
            else:
                loc = name; last = None
            continue
        if not last or (SKIP.match(s) and not (SIGN.match(s) and line.startswith(" "))):
            continue
        # συνέχεια γραμμής
        if last_kind == "comp":
            last["components"][-1] += " " + s
        elif last_kind == "sub":
            last["subitems"][-1]["description"] += " " + s
        else:
            last["extra"].append(s)
    for it in items:
        it["category"] = category(it["description"] + " " + " ".join(it["extra"]))
        # extra που μοιάζει με σειριακό αριθμό
        it["serial_candidate"] = next((e for e in it["extra"] if (re.fullmatch(r"[0-9A-Z]{8,}", e) and re.search(r"\d", e))), "")
        rest = [e for e in it["extra"] if e != it["serial_candidate"]]
        it["description_full"] = " ".join([it["description"]] + rest)
    return meta, items

if __name__ == "__main__":
    meta, items = parse(sys.argv[1])
    out = sys.argv[2]
    json.dump({"meta": meta, "items": items}, open(out + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(out + ".csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["code", "description_full", "extra", "category", "location", "quantity", "components", "subitems", "serial_candidate"])
        for it in items:
            w.writerow([it["code"], it["description_full"], " ".join(it["extra"]), it["category"], it["location"], it["quantity"],
                        " | ".join(it["components"]), " | ".join(f"{s['code']} {s['description']}" for s in it["subitems"]), it["serial_candidate"]])
    from collections import Counter
    print(meta, len(items))
    print(Counter(i["location"] for i in items))
    print(Counter(i["category"] for i in items))
