"""Σταθερά λεξιλόγια του μοντέλου (docs/03 §3), με ελληνικές ετικέτες για το UI.

Οι τιμές αποθηκεύονται ως κείμενο στη βάση και ελέγχονται με CHECK constraints.
Αλλαγή τιμής = νέα migration.
"""

from __future__ import annotations

from enum import StrEnum


class _Labeled(StrEnum):
    """StrEnum με ελληνική ετικέτα (`label`)."""

    @property
    def label(self) -> str:
        return _LABELS.get((type(self), self.value), self.value)

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(m.value for m in cls)


class AssetStatus(_Labeled):
    OPERATIONAL = "operational"
    FAULTY = "faulty"
    REPAIR = "repair"
    OUT_OF_SERVICE = "out_of_service"
    TO_DISPOSE = "to_dispose"
    DISPOSED = "disposed"
    MISSING = "missing"
    UNKNOWN = "unknown"


class ComponentKind(_Labeled):
    CPU = "cpu"
    RAM = "ram"
    DISK = "disk"
    OS = "os"
    NIC = "nic"
    GPU = "gpu"
    OTHER = "other"


class ComponentOrigin(_Labeled):
    OFFICIAL = "official"
    LOCAL = "local"


class SnapshotState(_Labeled):
    PREVIEW = "preview"
    FINAL = "final"


class SnapshotSource(_Labeled):
    SEED = "seed"
    PDF = "pdf"
    CSV = "csv"
    XLSX = "xlsx"
    CAMPAIGN = "campaign"


class EventType(_Labeled):
    CREATED = "created"
    IMPORTED = "imported"
    MOVED = "moved"
    STATUS = "status"
    EDITED = "edited"
    KT_LINKED = "kt_linked"
    FOUND = "found"
    MISSING = "missing"
    TICKET = "ticket"
    LOAN = "loan"
    DISPOSED = "disposed"
    NOTE = "note"


class AttachmentKind(_Labeled):
    PHOTO = "photo"
    DOCUMENT = "document"


class EventOrigin(_Labeled):
    UI = "ui"
    CAMPAIGN = "campaign"
    IMPORT = "import"
    SYSTEM = "system"


class CampaignState(_Labeled):
    OPEN = "open"
    CLOSED = "closed"


class CheckResult(_Labeled):
    """Αποτέλεσμα φυσικού ελέγχου ενός είδους σε καμπάνια (FR-INV-07)."""

    UNCHECKED = "unchecked"
    FOUND = "found"
    MISSING = "missing"
    ELSEWHERE = "elsewhere"


class PendingKind(_Labeled):
    """Ομάδες εκκρεμοτήτων Κτηματολογίου (docs/04 Ροή Γ) — η σειρά είναι η σειρά εμφάνισης."""

    MOVED = "moved"
    STATUS = "status"
    NEW_KT = "new_kt"
    LOCAL = "local"
    DISPOSED = "disposed"
    MISSING = "missing"


class TicketStatus(_Labeled):
    """Κατάσταση βλάβης/αιτήματος (FR-TEC-01)· η σειρά είναι η σειρά εμφάνισης."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CANCELLED = "cancelled"


class TicketPriority(_Labeled):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class TicketHandler(_Labeled):
    """Ποιος χειρίζεται τη βλάβη (FR-TEC-01)."""

    SELF = "self"
    KEPLINET = "keplinet"
    HELPDESK = "helpdesk"
    VENDOR = "vendor"
    MUNICIPALITY = "municipality"


class SoftwareLicense(_Labeled):
    """Άδεια λογισμικού (FR-TEC-04)."""

    OPEN_SOURCE = "open_source"
    FREEWARE = "freeware"
    SCHOOL = "school"
    COMMERCIAL = "commercial"
    OTHER = "other"


class Platform(_Labeled):
    """Πλατφόρμα λογισμικού (FR-TEC-04)· αποθηκεύεται ως λίστα με κόμμα."""

    WINDOWS = "windows"
    LINUX = "linux"
    MACOS = "macos"
    WEB = "web"
    ANDROID = "android"
    IOS = "ios"


class ImageKind(_Labeled):
    """Είδος εικόνας λειτουργικού συστήματος (FR-TEC-04/06)."""

    LTSP = "ltsp"
    WINDOWS = "windows"
    LINUX = "linux"
    OTHER = "other"


# Ζεύγη (μέλος, ετικέτα). Όχι dict με κλειδί το μέλος: τα StrEnum με ίδια τιμή σε διαφορετικές
# κλάσεις (π.χ. EventType.STATUS και PendingKind.STATUS) θα συγκρούονταν.
_LABEL_PAIRS: tuple[tuple[StrEnum, str], ...] = (
    (AssetStatus.OPERATIONAL, "Λειτουργικό"),
    (AssetStatus.FAULTY, "Με βλάβη"),
    (AssetStatus.REPAIR, "Σε επισκευή"),
    (AssetStatus.OUT_OF_SERVICE, "Εκτός λειτουργίας"),
    (AssetStatus.TO_DISPOSE, "Προς απόσυρση"),
    (AssetStatus.DISPOSED, "Αποσύρθηκε"),
    (AssetStatus.MISSING, "Δεν βρέθηκε"),
    (AssetStatus.UNKNOWN, "Άγνωστη"),
    (ComponentKind.CPU, "Επεξεργαστής"),
    (ComponentKind.RAM, "Μνήμη RAM"),
    (ComponentKind.DISK, "Δίσκος"),
    (ComponentKind.OS, "Λειτουργικό σύστημα"),
    (ComponentKind.NIC, "Κάρτα δικτύου"),
    (ComponentKind.GPU, "Κάρτα γραφικών"),
    (ComponentKind.OTHER, "Άλλο"),
    (ComponentOrigin.OFFICIAL, "Κτηματολόγιο"),
    (ComponentOrigin.LOCAL, "Τοπικό"),
    (SnapshotState.PREVIEW, "Προεπισκόπηση"),
    (SnapshotState.FINAL, "Οριστική"),
    (SnapshotSource.SEED, "Αρχική εισαγωγή"),
    (SnapshotSource.PDF, "PDF"),
    (SnapshotSource.CSV, "CSV"),
    (SnapshotSource.XLSX, "XLSX"),
    (SnapshotSource.CAMPAIGN, "Καμπάνια"),
    (EventType.CREATED, "Δημιουργία"),
    (EventType.IMPORTED, "Εισαγωγή"),
    (EventType.MOVED, "Μετακίνηση"),
    (EventType.STATUS, "Αλλαγή κατάστασης"),
    (EventType.EDITED, "Επεξεργασία"),
    (EventType.KT_LINKED, "Σύνδεση με ΚΤ"),
    (EventType.FOUND, "Βρέθηκε"),
    (EventType.MISSING, "Δεν βρέθηκε"),
    (EventType.TICKET, "Βλάβη"),
    (EventType.LOAN, "Δανεισμός"),
    (EventType.DISPOSED, "Απόσυρση"),
    (EventType.NOTE, "Σημείωση"),
    (AttachmentKind.PHOTO, "Φωτογραφία"),
    (AttachmentKind.DOCUMENT, "Έγγραφο"),
    (EventOrigin.UI, "Χρήστης"),
    (EventOrigin.CAMPAIGN, "Καμπάνια"),
    (EventOrigin.IMPORT, "Εισαγωγή"),
    (EventOrigin.SYSTEM, "Σύστημα"),
    (CampaignState.OPEN, "Ανοιχτή"),
    (CampaignState.CLOSED, "Κλειστή"),
    (CheckResult.UNCHECKED, "Χωρίς έλεγχο"),
    (CheckResult.FOUND, "Βρέθηκε"),
    (CheckResult.MISSING, "Δεν βρέθηκε"),
    (CheckResult.ELSEWHERE, "Σε άλλο χώρο"),
    (PendingKind.MOVED, "Μετακινήσεις"),
    (PendingKind.STATUS, "Καταστάσεις"),
    (PendingKind.NEW_KT, "Νέα είδη με ΚΤ"),
    (PendingKind.LOCAL, "Τοπικά είδη"),
    (PendingKind.DISPOSED, "Αποσυρμένα"),
    (PendingKind.MISSING, "Δεν βρέθηκαν"),
    (TicketStatus.OPEN, "Ανοιχτή"),
    (TicketStatus.IN_PROGRESS, "Σε εξέλιξη"),
    (TicketStatus.RESOLVED, "Επιλύθηκε"),
    (TicketStatus.CANCELLED, "Ακυρώθηκε"),
    (TicketPriority.LOW, "Χαμηλή"),
    (TicketPriority.NORMAL, "Κανονική"),
    (TicketPriority.HIGH, "Υψηλή"),
    (TicketPriority.URGENT, "Επείγουσα"),
    (TicketHandler.SELF, "Υπεύθυνος εργαστηρίου"),
    (TicketHandler.KEPLINET, "ΚΕΠΛΗΝΕΤ"),
    (TicketHandler.HELPDESK, "Helpdesk ΠΣΔ"),
    (TicketHandler.VENDOR, "Προμηθευτής / συνεργείο"),
    (TicketHandler.MUNICIPALITY, "Δήμος"),
    (SoftwareLicense.OPEN_SOURCE, "Ελεύθερο / ανοιχτού κώδικα"),
    (SoftwareLicense.FREEWARE, "Δωρεάν (freeware)"),
    (SoftwareLicense.SCHOOL, "Άδεια σχολείου / ΥΠΑΙΘΑ"),
    (SoftwareLicense.COMMERCIAL, "Εμπορική"),
    (SoftwareLicense.OTHER, "Άλλη"),
    (Platform.WINDOWS, "Windows"),
    (Platform.LINUX, "Linux"),
    (Platform.MACOS, "macOS"),
    (Platform.WEB, "Web"),
    (Platform.ANDROID, "Android"),
    (Platform.IOS, "iOS"),
    (ImageKind.LTSP, "LTSP"),
    (ImageKind.WINDOWS, "Windows"),
    (ImageKind.LINUX, "Linux"),
    (ImageKind.OTHER, "Άλλη"),
)
_LABELS: dict[tuple[type, str], str] = {(type(k), k.value): v for k, v in _LABEL_PAIRS}

# Κανονική μορφή κωδικών (ADR-0004, ADR-0009). Ελληνικά γράμματα Κ, Τ, Ο, Π.
KT_CODE_GLOB = "ΚΤ-[0-9][0-9][0-9][0-9][0-9][0-9]"
LOCAL_CODE_GLOB = "ΤΟΠ-[0-9][0-9][0-9][0-9]"
