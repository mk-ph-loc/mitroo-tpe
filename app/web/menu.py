"""Κύριο μενού (docs/05 §1): ενότητες, ενεργή ενότητα, ενότητες που δεν υλοποιήθηκαν ακόμη.

Μία καταχώριση ανά router/ενότητα. Όταν υλοποιείται μια ενότητα, γίνεται `ready=True`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MenuItem:
    key: str
    label: str
    href: str
    prefixes: tuple[str, ...] = ()
    ready: bool = False
    milestone: str = ""  # πότε έρχεται (για το tooltip των ανενεργών)

    def is_active(self, path: str) -> bool:
        if self.href == "/":
            return path == "/"
        return any(path == p or path.startswith(p + "/") for p in (self.href, *self.prefixes))


MAIN_MENU: tuple[MenuItem, ...] = (
    MenuItem("home", "Αρχική", "/", ready=True),
    MenuItem("assets", "Εξοπλισμός", "/assets", ready=True),
    MenuItem("locations", "Χώροι", "/locations", milestone="v0.5"),
    MenuItem("lab", "Εργαστήριο", "/lab", milestone="v0.6"),
    MenuItem("inventory", "Απογραφές", "/inventory", milestone="v0.4"),
    MenuItem("tech", "Τεχνικά", "/tech", milestone="v0.6"),
    MenuItem("admin", "Διοικητικά", "/admin", milestone="v0.7"),
    MenuItem("reports", "Αναφορές", "/reports", milestone="v0.3"),
    MenuItem("system", "Σύστημα", "/system", milestone="v1.0"),
)

SEARCH_ACTION = "/assets"  # FR-AST-01: η αναζήτηση της κεφαλίδας ανοίγει τη λίστα ειδών


def active_key(path: str) -> str | None:
    """Η ενότητα του μενού στην οποία ανήκει η διαδρομή (ή None)."""
    for item in MAIN_MENU:
        if item.is_active(path):
            return item.key
    return None
