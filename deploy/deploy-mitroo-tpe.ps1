<#
.SYNOPSIS
  Εγκατάσταση/ενημέρωση του Μητρώου ΤΠΕ (mitroo-tpe) από τα Windows με μία εντολή.

.DESCRIPTION
  1. Έλεγχος του πακέτου mitroo-tpe-vX.Y.Z.zip (φάκελος mitroo-tpe/ στη ρίζα).
  2. (Προαιρετικά) tag vX.Y.Z στο GitHub από τον τοπικό σας κλώνο (-PushTag).
  3. (Προαιρετικά) mirror στο τοπικό Gitea, αν έχει οριστεί $GITEA_URL (ποτέ force push).
  4. scp του πακέτου και του install-lxc.sh στον Proxmox και ssh: install-lxc.sh --auto
     (νέο CT αν δεν υπάρχει, αλλιώς ενημέρωση με backup και αυτόματη επαναφορά σε αποτυχία).

  Οι τιμές του σχολείου (CTID, IP, Proxmox) διαβάζονται από το site.local.ps1 δίπλα στο script
  ή στον τρέχοντα φάκελο — ΠΟΤΕ στο git (πρότυπο: deploy/site.example.ps1).
  Ο κωδικός SSH του Proxmox ζητείται για το scp και για το ssh — δεν είναι σφάλμα.

.EXAMPLE
  cd $env:USERPROFILE\Downloads
  Unblock-File .\deploy-mitroo-tpe.ps1        # μόνο την πρώτη φορά
  .\deploy-mitroo-tpe.ps1 .\mitroo-tpe-v0.1.0.zip
  .\deploy-mitroo-tpe.ps1 .\mitroo-tpe-v0.1.0.zip -Seed .\private\seed\seed_inventory.json
  .\deploy-mitroo-tpe.ps1 .\mitroo-tpe-v0.1.0.zip -PushTag -SkipServer
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Zip,
    [string]$Seed = "",
    [switch]$SkipServer,
    [switch]$SkipGitea,
    [switch]$PushTag,
    [switch]$ResetPassword,
    [string]$SiteFile = ""
)

$ErrorActionPreference = 'Stop'
$APP = 'mitroo-tpe'
$problems = New-Object System.Collections.Generic.List[string]
$tmp = $null

function Say([string]$msg)  { Write-Host "▶ $msg" -ForegroundColor Cyan }
function Good([string]$msg) { Write-Host "✔ $msg" -ForegroundColor Green }
function Bad([string]$msg)  { Write-Host "✖ $msg" -ForegroundColor Red }

# Εκτέλεση εξωτερικής εντολής (git, scp, ssh): το stderr τους ΔΕΝ τερματίζει το script.
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host "  $_" }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
    return $code
}

# ssh/scp: χωρίς ανακατεύθυνση του stderr, ώστε η ερώτηση κωδικού να δουλεύει στην κονσόλα·
# το stdout πάει στην οθόνη (Out-Host) και όχι στην τιμή επιστροφής της συνάρτησης.
function Invoke-Interactive {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments | Out-Host
    return $LASTEXITCODE
}

function Get-NativeOutput {
    param([string]$Exe, [string[]]$Arguments)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @Arguments 2>$null
    } finally {
        $ErrorActionPreference = $old
    }
    return ($out -join "`n").Trim()
}

# ── Ρυθμίσεις σχολείου ──
$candidates = @()
if ($SiteFile) { $candidates += $SiteFile }
$candidates += (Join-Path $PSScriptRoot 'site.local.ps1')
$candidates += (Join-Path (Get-Location) 'site.local.ps1')
$site = $null
foreach ($c in $candidates) { if ($c -and (Test-Path $c)) { $site = (Resolve-Path $c).Path; break } }
if (-not $site) {
    Bad "Δεν βρέθηκε το site.local.ps1 (αντιγράψτε το deploy\site.example.ps1 και συμπληρώστε το)."
    exit 2
}
. $site
Good "Ρυθμίσεις: $site"
if (-not $PVE_STORAGE) { $PVE_STORAGE = 'local-lvm' }
if (-not $PVE_BRIDGE)  { $PVE_BRIDGE = 'vmbr0' }

# ── 1. Πακέτο ──
if (-not (Test-Path $Zip)) { Bad "Δεν βρέθηκε το πακέτο: $Zip"; exit 2 }
$Zip = (Resolve-Path $Zip).Path
$zipName = Split-Path $Zip -Leaf
if ($zipName -notmatch "^$APP-v(\d+\.\d+\.\d+(\.dev\d+)?)\.zip$") {
    Bad "Όνομα πακέτου: $APP-vX.Y.Z.zip (δόθηκε $zipName)"; exit 2
}
$version = $Matches[1]

Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead($Zip)
try {
    $init = $archive.GetEntry("$APP/app/__init__.py")
    $installer = $archive.GetEntry("$APP/proxmox/install-lxc.sh")
    if (-not $init -or -not $installer) {
        Bad "Το zip δεν έχει φάκελο $APP/ στη ρίζα με app/ και proxmox/."; exit 2
    }
    $reader = New-Object System.IO.StreamReader($init.Open(), [System.Text.Encoding]::UTF8)
    $initText = $reader.ReadToEnd(); $reader.Close()
    if ($initText -notmatch "__version__\s*=\s*`"$([regex]::Escape($version))`"") {
        Bad "Η έκδοση στο όνομα ($version) δεν ταιριάζει με το app/__init__.py."; exit 2
    }
    $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("$APP-deploy-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $installerPath = Join-Path $tmp 'install-lxc.sh'
    $s = $installer.Open(); $f = [System.IO.File]::Create($installerPath)
    $s.CopyTo($f); $f.Close(); $s.Close()
} finally {
    $archive.Dispose()
}
Good "Πακέτο $zipName (v$version)"

try {
    # ── 2. Tag στο GitHub (από τον δικό σας κλώνο) ──
    if ($PushTag) {
        $tag = "v$version"
        if (-not $REPO_DIR -or -not (Test-Path (Join-Path $REPO_DIR '.git'))) {
            $problems.Add("Tag: ορίστε `$REPO_DIR στο site.local.ps1 (τοπικός κλώνος του repo).")
        } elseif ($version -match '\.dev') {
            $problems.Add("Tag: η έκδοση $version είναι dev — δεν μπαίνει tag.")
        } else {
            Say "Tag $tag στο GitHub ($REPO_DIR)"
            [void](Invoke-Native git @('-C', $REPO_DIR, 'fetch', '--tags', 'origin'))
            $exists = Get-NativeOutput git @('-C', $REPO_DIR, 'tag', '--list', $tag)
            $repoInit = Get-Content (Join-Path $REPO_DIR 'app\__init__.py') -Raw -Encoding UTF8
            if ($exists) {
                $problems.Add("Tag: το $tag υπάρχει ήδη — δεν αλλάζει (ποτέ force).")
            } elseif ($repoInit -notmatch "`"$([regex]::Escape($version))`"") {
                $problems.Add("Tag: ο κλώνος δεν είναι στην έκδοση $version (git pull;).")
            } else {
                $code = Invoke-Native git @('-C', $REPO_DIR, 'tag', '-a', $tag, '-m', "Έκδοση $version")
                if ($code -eq 0) { $code = Invoke-Native git @('-C', $REPO_DIR, 'push', 'origin', $tag) }
                if ($code -eq 0) { Good "Tag $tag στο GitHub" } else { $problems.Add("Tag: αποτυχία git (κωδικός $code).") }
            }
        }
    }

    # ── 3. Mirror στο τοπικό Gitea (προαιρετικό) ──
    if ($GITEA_URL -and -not $SkipGitea) {
        Say "Gitea: $GITEA_URL"
        $mirror = Join-Path $tmp 'gitea'
        $code = Invoke-Native git @('clone', '--quiet', $GITEA_URL, $mirror)
        if ($code -ne 0) {
            $problems.Add("Gitea: αποτυχία clone (υπάρχει το repo;).")
        } else {
            $extract = Join-Path $tmp 'extract'
            [System.IO.Compression.ZipFile]::ExtractToDirectory($Zip, $extract)
            robocopy (Join-Path $extract $APP) $mirror /MIR /XD .git /NFL /NDL /NJH /NJS /NP | Out-Null
            if ($LASTEXITCODE -ge 8) { $problems.Add("Gitea: robocopy κωδικός $LASTEXITCODE.") }
            $global:LASTEXITCODE = 0
            [void](Invoke-Native git @('-C', $mirror, 'add', '-A'))
            $pending = Get-NativeOutput git @('-C', $mirror, 'status', '--porcelain')
            if ($pending) {
                [void](Invoke-Native git @('-C', $mirror, '-c', 'user.name=deploy', '-c', 'user.email=deploy@localhost', 'commit', '--quiet', '-m', "Έκδοση $version"))
            }
            $tagExists = Get-NativeOutput git @('-C', $mirror, 'tag', '--list', "v$version")
            if (-not $tagExists) { [void](Invoke-Native git @('-C', $mirror, 'tag', "v$version")) }
            $code = Invoke-Native git @('-C', $mirror, 'push', '--quiet', 'origin', 'HEAD', '--tags')
            if ($code -eq 0) { Good "Gitea ενημερώθηκε (v$version)" } else { $problems.Add("Gitea: αποτυχία push (κωδικός $code).") }
        }
    }

    # ── 4. Proxmox ──
    if (-not $SkipServer) {
        if (-not $PVE_HOST -or -not $CTID) {
            Bad "Ορίστε `$PVE_HOST και `$CTID στο site.local.ps1."; exit 2
        }
        $remoteDir = "/root/$APP-deploy"
        Say "Αντιγραφή στον Proxmox (${PVE_HOST}:$remoteDir) — θα ζητηθεί ο κωδικός SSH"
        $code = Invoke-Interactive ssh @($PVE_HOST, "mkdir -p $remoteDir && chmod 700 $remoteDir")
        if ($code -ne 0) { Bad "Αποτυχία σύνδεσης SSH στο $PVE_HOST."; exit 1 }
        $files = @($Zip, $installerPath)
        $seedArg = ''
        if ($Seed) {
            if (-not (Test-Path $Seed)) { Bad "Δεν βρέθηκε το seed: $Seed"; exit 2 }
            $files += (Resolve-Path $Seed).Path
            $seedArg = " --seed $remoteDir/$(Split-Path $Seed -Leaf)"
        }
        $code = Invoke-Interactive scp (@('-q') + $files + @("${PVE_HOST}:$remoteDir/"))
        if ($code -ne 0) { Bad "Αποτυχία scp."; exit 1 }

        $cmd = "bash $remoteDir/install-lxc.sh --auto --ctid $CTID --ip $CT_IP --gw $CT_GW"
        if ($CT_DNS) { $cmd += " --dns $CT_DNS" }
        $cmd += " --storage $PVE_STORAGE --bridge $PVE_BRIDGE$seedArg"
        if ($ResetPassword) { $cmd += ' --reset-password' }
        $cmd += " $remoteDir/$zipName; rc=`$?; rm -f $remoteDir/*.json; exit `$rc"
        Say "Εγκατάσταση/ενημέρωση στο CT $CTID — θα ζητηθεί ξανά ο κωδικός SSH"
        $code = Invoke-Interactive ssh @('-t', $PVE_HOST, $cmd)
        if ($code -ne 0) { Bad "Η εγκατάσταση στο CT απέτυχε (κωδικός $code)."; exit 1 }
        Good "Μητρώο ΤΠΕ v$version: http://$($CT_IP.Split('/')[0]):8000/"
    }
} finally {
    if ($tmp -and (Test-Path $tmp)) { Remove-Item -Recurse -Force $tmp }
}

if ($problems.Count -gt 0) {
    foreach ($p in $problems) { Bad $p }
    exit 1
}
Good "Ολοκληρώθηκε."
exit 0
