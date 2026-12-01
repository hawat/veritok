"""Freeze or verify an exact pre-change working-tree baseline, including reports."""
import argparse
import hashlib
import importlib.metadata
import json
import platform
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {".git", ".venv-bench", ".mypy_cache", ".pytest_cache", "__pycache__", "baselines", "_cli_tmp", "build", "dist"}


def freeze(destination):
    if destination.exists():
        raise ValueError("A baseline is immutable by convention: choose a new destination")
    paths = sorted(p for p in ROOT.rglob("*") if p.is_file()
                   and not EXCLUDED.intersection(p.relative_to(ROOT).parts)
                   and not any(part.endswith(".egg-info") for part in p.relative_to(ROOT).parts)
                   and p.suffix not in (".pyc", ".tmp"))
    destination.mkdir(parents=True)
    files = {}
    with tarfile.open(destination / "source-and-results.tar.gz", "w:gz") as archive:
        for path in paths:
            name = path.relative_to(ROOT).as_posix()
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            archive.add(path, arcname=name, recursive=False)
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(), "python": sys.version,
        "platform": platform.platform(), "files": files,
        "archive_sha256": hashlib.sha256((destination / "source-and-results.tar.gz").read_bytes()).hexdigest(),
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "git_status": subprocess.check_output(["git", "status", "--short"], cwd=ROOT, text=True),
        "dependencies": {n: importlib.metadata.version(n) for n in ("mypy", "pytest")},
        "reproduction": ["Use Python 3.11+ and install benchmarks/requirements.txt from the archive.",
                         "Run python -m pytest -q in an extracted copy.",
                         "Run python benchmarks/run.py --mode deterministic --out /tmp/reproduced.json.",
                         "Archived live results are historical observations; exact regeneration depends on the recorded model digest and runtime."]}
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    verify(destination)


def verify(destination):
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    archive_path = destination / "source-and-results.tar.gz"
    if hashlib.sha256(archive_path.read_bytes()).hexdigest() != manifest["archive_sha256"]:
        raise ValueError("Archive digest mismatch")
    with tarfile.open(archive_path, "r:gz") as archive:
        actual = {}
        for member in archive.getmembers():
            if not member.isfile() or member.name in actual:
                raise ValueError("Unexpected archive member")
            actual[member.name] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
    if actual != manifest["files"]:
        raise ValueError("Baseline file inventory mismatch")
    print(f"Verified {len(actual)} baseline files: {destination}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("freeze", "verify"))
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    (freeze if args.action == "freeze" else verify)(args.destination)


if __name__ == "__main__":
    main()
