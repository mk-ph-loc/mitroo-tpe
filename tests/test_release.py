"""Τεστ πακέτου έκδοσης και scripts εγκατάστασης (M1-T10 · docs/08 §5, ADR-0008)."""

import importlib.util
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = [REPO_ROOT / "proxmox" / "install-lxc.sh", REPO_ROOT / "proxmox" / "provision-inside.sh"]
PS1 = REPO_ROOT / "deploy" / "deploy-mitroo-tpe.ps1"
SITE_EXAMPLE = REPO_ROOT / "deploy" / "site.example.ps1"


def _release() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_release", REPO_ROOT / "tools" / "make_release.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rel = _release()


# ── Έκδοση ──


def test_read_version_matches_app() -> None:
    from app import __version__

    assert rel.read_version() == __version__


def test_check_version(tmp_path: Path) -> None:
    """Dev έκδοση μόνο με --allow-dev· κανονική μόνο αν υπάρχει ενότητα στο CHANGELOG."""
    (tmp_path / "CHANGELOG.md").write_text("## [0.1.0] – 2026-12-04\n", encoding="utf-8")
    rel.check_version("0.1.0", allow_dev=False, root=tmp_path)
    rel.check_version("0.2.0.dev0", allow_dev=True, root=tmp_path)
    with pytest.raises(rel.ReleaseError, match="dev"):
        rel.check_version("0.2.0.dev0", allow_dev=False, root=tmp_path)
    with pytest.raises(rel.ReleaseError, match="CHANGELOG"):
        rel.check_version("0.2.0", allow_dev=False, root=tmp_path)
    with pytest.raises(rel.ReleaseError, match="Μη έγκυρη"):
        rel.check_version("v1", allow_dev=True, root=tmp_path)


# ── Πακέτο ──


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    files = rel.tracked_files()
    target = tmp_path_factory.mktemp("rel") / f"mitroo-tpe-v{rel.read_version()}.zip"
    rel.build_zip(files, target)
    rel.verify_zip(target, rel.read_version())
    return target


def test_zip_has_app_folder_at_root(built: Path) -> None:
    """docs/08 §5: φάκελος mitroo-tpe/ στη ρίζα (αλλιώς το cd στον server αποτυγχάνει)."""
    with zipfile.ZipFile(built) as zf:
        names = zf.namelist()
    assert names and all(n.startswith("mitroo-tpe/") for n in names)
    for required in rel.REQUIRED:
        assert f"mitroo-tpe/{required}" in names


def test_zip_excludes_private_tests_and_data(built: Path) -> None:
    """ADR-0008: ποτέ private/, config.yaml, βάσεις, τεστ ή CI στο πακέτο."""
    with zipfile.ZipFile(built) as zf:
        rels = [n.removeprefix("mitroo-tpe/") for n in zf.namelist()]
    assert not [
        r for r in rels if r.startswith(("private/", "tests/", ".github/", "var/", ".venv/"))
    ]
    assert not [r for r in rels if r == "config.yaml" or r.endswith((".db", ".local.ps1"))]
    assert "config.example.yaml" in rels and "deploy/site.example.ps1" in rels


def test_zip_keeps_executable_bits(built: Path) -> None:
    with zipfile.ZipFile(built) as zf:
        for name in ("proxmox/install-lxc.sh", "proxmox/provision-inside.sh", "tools/backup.py"):
            mode = (zf.getinfo(f"mitroo-tpe/{name}").external_attr >> 16) & 0o777
            assert mode & 0o111, name
        assert (zf.getinfo("mitroo-tpe/app/main.py").external_attr >> 16) & 0o777 == 0o644


def test_verify_zip_rejects_bad_packages(tmp_path: Path) -> None:
    flat = tmp_path / "flat.zip"
    with zipfile.ZipFile(flat, "w") as zf:
        zf.writestr("app/__init__.py", '__version__ = "0.1.0"')
    with pytest.raises(rel.ReleaseError, match="έξω από τον φάκελο"):
        rel.verify_zip(flat, "0.1.0")
    leak = tmp_path / "leak.zip"
    with zipfile.ZipFile(leak, "w") as zf:
        zf.writestr("mitroo-tpe/app/__init__.py", '__version__ = "0.1.0"')
        zf.writestr("mitroo-tpe/private/SITE.md", "x")
    with pytest.raises(rel.ReleaseError, match="Απαγορευμένα"):
        rel.verify_zip(leak, "0.1.0")


def test_build_zip_requires_installer_files(tmp_path: Path) -> None:
    with pytest.raises(rel.ReleaseError, match="Λείπουν"):
        rel.build_zip(["app/__init__.py"], tmp_path / "x.zip")


# ── Scripts ──


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_shell_scripts_syntax(script: Path) -> None:
    """Τα scripts του Proxmox/CT: σωστό bash, strict mode, εκτελέσιμα στο git."""
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash") and "set -Eeuo pipefail" in text


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_shellcheck(script: Path) -> None:
    exe = shutil.which("shellcheck") or str(Path(REPO_ROOT / ".venv" / "bin" / "shellcheck"))
    if not Path(exe).exists():
        pytest.skip("shellcheck δεν είναι εγκατεστημένο (pip install shellcheck-py)")
    result = subprocess.run([exe, str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_provision_systemd_sandbox_and_paths() -> None:
    """NFR-06 / 02 §4: διαδρομές και sandbox του systemd όπως στην αρχιτεκτονική."""
    text = (REPO_ROOT / "proxmox" / "provision-inside.sh").read_text(encoding="utf-8")
    for needle in (
        'OPT="/opt/${APP}"',
        'ETC="/etc/${APP}"',
        'DATA="/var/lib/${APP}"',
        'BACKUPS="/var/backups/${APP}"',
        "NoNewPrivileges=true",
        "PrivateTmp=true",
        "ProtectSystem=strict",
        "ProtectHome=true",
        "ReadWritePaths=${DATA} ${BACKUPS}",
        "chmod 0640",
        "tools/backup.py create --prune",
        'create --label "$label"',
    ):
        assert needle in text, needle


def test_no_force_push_and_no_real_addresses() -> None:
    """Κανόνες του kit: ποτέ force push· καμία πραγματική διεύθυνση στα αρχεία deploy."""
    for path in [*SCRIPTS, PS1, SITE_EXAMPLE]:
        text = path.read_bytes().decode("utf-8-sig")
        assert not re.search(r"push[^\n]*(--force|\s-f\b)", text), path
        for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
            assert ip.startswith(("192.0.2.", "127.0.0.", "0.0.0.")), (path, ip)


def test_powershell_files_have_bom() -> None:
    """PowerShell 5.1: UTF-8 με BOM, αλλιώς τα ελληνικά χαλάνε."""
    for path in (PS1, SITE_EXAMPLE):
        assert path.read_bytes().startswith(b"\xef\xbb\xbf"), path


def test_site_local_is_ignored() -> None:
    result = subprocess.run(
        ["git", "check-ignore", "-q", "deploy/site.local.ps1"], cwd=REPO_ROOT, check=False
    )
    assert result.returncode == 0
