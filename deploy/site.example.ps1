# Πρότυπο: αντιγράψτε σε deploy\site.local.ps1 (ή δίπλα στο deploy-mitroo-tpe.ps1) και συμπληρώστε.
# Το site.local.ps1 είναι ignored — ΠΟΤΕ στο git. Οι διευθύνσεις εδώ είναι παραδείγματα (RFC 5737).
$CTID        = 0                       # ελεύθερο CTID στον Proxmox
$CT_IP       = "192.0.2.60/24"         # στατική IP/μάσκα του CT
$CT_GW       = "192.0.2.1"             # gateway
$CT_DNS      = ""                      # κενό → ίδιο με το gateway
$PVE_HOST    = "root@192.0.2.10"       # Proxmox host (ssh/scp)
$PVE_STORAGE = "local-lvm"             # δίσκος του CT
$PVE_BRIDGE  = "vmbr0"
$REPO_DIR    = ""                      # τοπικός κλώνος του GitHub repo (για -PushTag), π.χ. "$env:USERPROFILE\code\mitroo-tpe"
$GITEA_URL   = ""                      # προαιρετικό mirror, π.χ. "http://192.0.2.54:3000/<user>/mitroo-tpe.git"
