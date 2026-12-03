# Αντιγράψτε σε deploy/site.local.ps1 (ignored) και συμπληρώστε. Το deploy-mitroo-tpe.ps1 το φορτώνει.
$CTID        = 0
$CT_IP       = "192.0.2.60/24"
$CT_GW       = "192.0.2.1"
$PVE_HOST    = "root@192.0.2.10"
$GIT_REMOTE  = "https://github.com/mk-ph-loc/mitroo-tpe.git"
$GITEA_URL   = ""   # προαιρετικό mirror
$DOWNLOADS   = "$env:USERPROFILE\Downloads"
