#!/usr/bin/env python3
"""Πακέτο έκδοσης `mitroo-tpe-vX.Y.Z.zip` με φάκελο `mitroo-tpe/` στη ρίζα (docs/08 §5).

Περιέχει **μόνο αρχεία που παρακολουθεί το git** (ποτέ `private/`, `config.yaml`, βάσεις),
χωρίς τεστ/CI. Πριν από το zip τρέχει ο έλεγχος ευαίσθητων στοιχείων στα αρχεία του πακέτου.
Τα `*.sh` και τα εργαλεία κρατούν το δικαίωμα εκτέλεσης.

Χρήση:
  python3 tools/make_release.py                 # → ./mitroo-tpe-vX.Y.Z.zip
  python3 tools/make_release.py --smoke         # + εκκίνηση από το zip, έλεγχος /health
  python3 tools/make_release.py --allow-dev     # επιτρέπει έκδοση .devN (δοκιμαστικό πακέτο)
  python3 tools/make_release.py --out dist/
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = "mitroo-tpe"
EXCLUDE_PREFIXES = ("tests/", ".github/", ".githooks/")
EXCLUDE_NAMES = {".gitignore"}
REQUIRED = (
    "app/__init__.py",
    "app/main.py",
    "requirements.txt",
    "alembic.ini",
    "migrations/env.py",
    "config.example.yaml",
    "proxmox/install-lxc.sh",
    "proxmox/provision-inside.sh",
    "tools/migrate.py",
    "tools/backup.py",
    "tools/reset_password.py",
    "tools/seed_db.py",
)
EXECUTABLE = re.compile(r"^(proxmox/.+\.sh|tools/.+\.(sh|py))$")


class ReleaseError(RuntimeError):
    pass


def read_version(root: Path = ROOT) -> str:
    text = (root / "app" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not m:
        raise ReleaseError("Δεν βρέθηκε __version__ στο app/__init__.py")
    return m.group(1)


def check_version(version: str, allow_dev: bool, root: Path = ROOT) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+(\.dev\d+)?", version):
        raise ReleaseError(f"Μη έγκυρη έκδοση: {version}")
    if ".dev" in version:
        if not allow_dev:
            raise ReleaseError(
                f"Η έκδοση {version} είναι dev — δώστε --allow-dev για δοκιμαστικό πακέτο"
            )
        return
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    if f"## [{version}]" not in changelog:
        raise ReleaseError(f"Το CHANGELOG.md δεν έχει ενότητα «## [{version}]»")


def tracked_files(root: Path = ROOT) -> list[str]:
    """Αρχεία του git + νέα μη ignored (ποτέ ό,τι αγνοεί το .gitignore), εκτός τεστ/CI."""
    out = subprocess.run(
        [
            "git",
            "-c",
            "core.quotePath=false",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    files = [f for f in out.split("\0") if f]
    return sorted(
        f
        for f in files
        if not f.startswith(EXCLUDE_PREFIXES)
        and Path(f).name not in EXCLUDE_NAMES
        and (root / f).is_file()
    )


def check_sensitive(files: list[str], root: Path = ROOT) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(root / "tools" / "check_sensitive.py"),
            *[str(root / f) for f in files],
        ],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ReleaseError("Ευαίσθητα στοιχεία στο πακέτο:\n" + result.stdout + result.stderr)


def build_zip(files: list[str], target: Path, root: Path = ROOT) -> None:
    missing = [f for f in REQUIRED if f not in files]
    if missing:
        raise ReleaseError("Λείπουν από το πακέτο: " + ", ".join(missing))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in files:
            src = root / rel
            info = zipfile.ZipInfo.from_file(src, arcname=f"{APP}/{rel}")
            mode = 0o755 if EXECUTABLE.match(rel) or os.access(src, os.X_OK) else 0o644
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, src.read_bytes())
    tmp.replace(target)


def verify_zip(path: Path, version: str) -> None:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        bad = [n for n in names if not n.startswith(f"{APP}/")]
        if bad:
            raise ReleaseError(f"Αρχεία έξω από τον φάκελο {APP}/: {bad[:5]}")
        rels = [n.removeprefix(f"{APP}/") for n in names]
        forbidden = [
            r
            for r in rels
            if r.startswith(("private/", "tests/", "var/"))
            or r == "config.yaml"
            or r.endswith((".db", ".db-wal", ".db-shm", ".local.ps1", ".local.yaml"))
        ]
        if forbidden:
            raise ReleaseError(f"Απαγορευμένα αρχεία στο πακέτο: {forbidden[:5]}")
        for script in ("proxmox/install-lxc.sh", "proxmox/provision-inside.sh"):
            mode = (zf.getinfo(f"{APP}/{script}").external_attr >> 16) & 0o777
            if not mode & 0o100:
                raise ReleaseError(f"Το {script} δεν είναι εκτελέσιμο στο zip")
        init = zf.read(f"{APP}/app/__init__.py").decode("utf-8")
        if f'"{version}"' not in init:
            raise ReleaseError("Η έκδοση στο zip δεν ταιριάζει")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def smoke(path: Path, version: str) -> None:
    """Αποσυμπίεση, migrations, εκκίνηση uvicorn από το πακέτο και έλεγχος `/health`."""
    with tempfile.TemporaryDirectory(prefix="mitroo-smoke-") as tmpdir:
        tmp = Path(tmpdir)
        with zipfile.ZipFile(path) as zf:
            zf.extractall(tmp)
        app_dir = tmp / APP
        cfg = tmp / "config.yaml"
        cfg.write_text(
            "app:\n  env: dev\n  secret_key: smoke-test\npaths:\n"
            f"  db: {tmp}/data/mitroo.db\n  files: {tmp}/data/files\n  backups: {tmp}/backups\n",
            encoding="utf-8",
        )
        env = {**os.environ, "MITROO_CONFIG": str(cfg), "PYTHONPATH": str(app_dir)}
        subprocess.run([sys.executable, "tools/migrate.py"], cwd=app_dir, env=env, check=True)
        port = _free_port()
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "--factory",
                "app.main:create_app",
                "--port",
                str(port),
            ],
            cwd=app_dir,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            body = None
            for _ in range(60):
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/health", timeout=2
                    ) as resp:
                        body = json.loads(resp.read())
                    break
                except OSError:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.5)
            if body != {"ok": True, "version": version}:
                err = proc.stderr.read().decode() if proc.poll() is not None and proc.stderr else ""
                raise ReleaseError(f"Smoke: /health → {body!r}\n{err}")
            subprocess.run(
                [sys.executable, "tools/backup.py", "create", "--label", "smoke"],
                cwd=app_dir,
                env=env,
                check=True,
                stdout=subprocess.DEVNULL,
            )
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Πακέτο έκδοσης mitroo-tpe")
    parser.add_argument("--out", type=Path, default=Path.cwd(), help="φάκελος εξόδου")
    parser.add_argument("--allow-dev", action="store_true", help="επιτρέπει έκδοση .devN")
    parser.add_argument("--smoke", action="store_true", help="έλεγχος εκκίνησης από το zip")
    args = parser.parse_args(argv)
    try:
        version = read_version()
        check_version(version, args.allow_dev)
        files = tracked_files()
        check_sensitive(files)
        target = args.out.resolve() / f"{APP}-v{version}.zip"
        build_zip(files, target)
        verify_zip(target, version)
        print(f"✔ {target} ({len(files)} αρχεία, {target.stat().st_size // 1024} KB)")
        if args.smoke:
            smoke(target, version)
            print("✔ Smoke: migrations, /health και backup από το αποσυμπιεσμένο πακέτο")
    except (ReleaseError, subprocess.CalledProcessError, OSError) as exc:
        print(f"✖ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
