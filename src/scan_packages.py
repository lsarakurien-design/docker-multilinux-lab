#!/usr/bin/env python3
"""
scan_packages.py
-----------------------------------
Scan installed packages on Debian/Ubuntu (APT - dpkg) or RedHat (RPM) systems.
Outputs JSON or CSV with:
  - Package name
  - Version
  - A list of directories and files (with MD5 hashes)

Usage examples:
  python3 scan_packages.py --output packages.json
  python3 scan_packages.py --output packages.csv --format csv --workers 8
"""

from __future__ import annotations
import argparse
import json
import csv
import os
import hashlib
import subprocess
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any, Tuple, Iterable


# ---------------------------------------------------------------------
# Helper functions to check, install, and remove packages temporarily
# ---------------------------------------------------------------------

def is_package_installed(manager: str, pkg: str) -> bool:
    """Return True if package is installed (dpkg or rpm)."""
    if manager == "dpkg":
        cmd = ["dpkg-query", "-W", "-f=${Status}", pkg]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, check=True)
            return "installed" in p.stdout.lower()
        except subprocess.CalledProcessError:
            return False
    else:  # rpm
        cmd = ["rpm", "-q", pkg]
        p = subprocess.run(cmd, capture_output=True, text=True)
        return p.returncode == 0


def install_package(manager: str, pkg: str) -> bool:
    """Temporarily install a package. Returns True on success."""
    # WARNING: destructive operation. Run only in disposable VM if unsure.
    if manager == "dpkg":
        cmd = ["sudo", "apt-get", "install", "-y", pkg]
    else:
        cmd = ["sudo", "yum", "install", "-y", pkg]
    try:
        subprocess.run(cmd, check=True)
        return True
    except subprocess.CalledProcessError:
        return False


def remove_package(manager: str, pkg: str) -> bool:
    """Remove package (used to cleanup temporary installs)."""
    if manager == "dpkg":
        cmd = ["sudo", "apt-get", "remove", "-y", pkg]
    else:
        cmd = ["sudo", "yum", "remove", "-y", pkg]
    try:
        subprocess.run(cmd, check=True)
        return True
    except subprocess.CalledProcessError:
        return False

# ------------------------------------------------------------
# Helper: Detect which package manager is available
# ------------------------------------------------------------
def detect_manager() -> str:
    if shutil.which("dpkg-query") and shutil.which("dpkg"):
        return "dpkg"
    if shutil.which("rpm"):
        return "rpm"
    raise RuntimeError("No supported package manager detected (dpkg or rpm not found).")


# ------------------------------------------------------------
# Helper: Get MD5 checksum for a given file
# ------------------------------------------------------------
def md5sum(path: str) -> str | None:
    """Return hex MD5 for path or None if unreadable."""
    try:
        with open(path, "rb") as fh:
            h = hashlib.md5()
            for chunk in iter(lambda: fh.read(8192), b""):
                h.update(chunk)
            return h.hexdigest()
    except Exception:
        return None


# ------------------------------------------------------------
# Debian/Ubuntu functions (dpkg)
# ------------------------------------------------------------
def list_dpkg_packages() -> Iterable[Tuple[str, str]]:
    cmd = ["dpkg-query", "-W", "-f=${Package}\t${Version}\n"]
    p = subprocess.run(cmd, capture_output=True, text=True, check=True)
    for line in p.stdout.splitlines():
        if not line.strip():
            continue
        try:
            name, version = line.split("\t", 1)
            yield name, version
        except ValueError:
            continue


def list_dpkg_files(pkg: str) -> List[str]:
    try:
        p = subprocess.run(["dpkg", "-L", pkg], capture_output=True, text=True, check=True)
        return [l for l in p.stdout.splitlines() if l.strip()]
    except subprocess.CalledProcessError:
        return []


# ------------------------------------------------------------
# RedHat/CentOS functions (rpm)
# ------------------------------------------------------------
def list_rpm_packages() -> Iterable[Tuple[str, str]]:
    cmd = ["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"]
    p = subprocess.run(cmd, capture_output=True, text=True, check=True)
    for line in p.stdout.splitlines():
        if not line.strip():
            continue
        try:
            name, version = line.split("\t", 1)
            yield name, version
        except ValueError:
            continue


def list_rpm_files(pkg: str) -> List[str]:
    try:
        p = subprocess.run(["rpm", "-ql", pkg], capture_output=True, text=True, check=True)
        return [l for l in p.stdout.splitlines() if l.strip()]
    except subprocess.CalledProcessError:
        return []


# ------------------------------------------------------------
# Common helpers
# ------------------------------------------------------------
def gather_packages(manager: str) -> List[Tuple[str, str]]:
    if manager == "dpkg":
        return list(list_dpkg_packages())
    elif manager == "rpm":
        return list(list_rpm_packages())
    else:
        raise ValueError(f"Unsupported manager: {manager}")


def get_files_for_package(manager: str, pkg_name: str) -> List[str]:
    if manager == "dpkg":
        return list_dpkg_files(pkg_name)
    else:
        return list_rpm_files(pkg_name)


# ------------------------------------------------------------
# Main scan function
# ------------------------------------------------------------
def scan_all(manager: str, workers: int = 6) -> List[Dict[str, Any]]:
    pkgs = gather_packages(manager)
    total = len(pkgs)
    print(f"Found {total} installed packages (manager={manager}). Scanning with {workers} threads...")

    results: List[Dict[str, Any]] = []
    version_map = {name: version for name, version in pkgs}

    def worker(pkg_tuple: Tuple[str, str]) -> Dict[str, Any]:
        name, version = pkg_tuple
        files = get_files_for_package(manager, name)
        file_infos = []
        for f in files:
            md5 = md5sum(f)
            file_infos.append({"path": f, "md5": md5})
        dirs = sorted({os.path.dirname(f["path"]) for f in file_infos if f["path"] and "/" in f["path"]})
        return {
            "name": name,
            "version": version_map.get(name, ""),
            "files": file_infos,
            "directories": dirs
        }

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(worker, pkg): pkg for pkg in pkgs}
        processed = 0
        for fut in as_completed(futures):
            pkg = futures[fut]
            try:
                result = fut.result()
                results.append(result)
            except Exception as e:
                print(f"Warning: failed to scan {pkg}: {e}")
            processed += 1
            if processed % 50 == 0 or processed == total:
                print(f"  Scanned {processed}/{total} packages")

    print("Scan complete.")
    return results


# ------------------------------------------------------------
# Output writers
# ------------------------------------------------------------
def write_json(data: List[Dict[str, Any]], outpath: str):
    os.makedirs(os.path.dirname(outpath), exist_ok=True)
    with open(outpath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"✅ Wrote JSON report to {outpath}")


def write_csv(data: List[Dict[str, Any]], outpath: str):
    os.makedirs(os.path.dirname(outpath), exist_ok=True)
    with open(outpath, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["name", "version", "file_count", "files_with_md5", "directories"])
        for item in data:
            files_joined = "|".join([f"{fi['path']} ({fi['md5']})" for fi in item["files"]])
            dirs_joined = "|".join(item.get("directories", []))
            w.writerow([
                item["name"],
                item["version"],
                len(item["files"]),
                files_joined,
                dirs_joined
            ])
    print(f"✅ Wrote CSV report to {outpath}")


# ------------------------------------------------------------
# CLI and main entry point
# ------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Scan installed packages and list files (dpkg or rpm).")
    ap.add_argument("--manager", choices=["auto", "dpkg", "rpm"], default="auto",
                    help="Which package manager to scan (default: auto-detect)")
    ap.add_argument("--workers", type=int, default=6,
                    help="Number of concurrent workers for scanning files")
    ap.add_argument("--output", "-o", required=True,
                    help="Output file path (e.g. data/packages.json or data/packages.csv)")
    ap.add_argument("--format", choices=["json", "csv"], default=None,
                    help="Output format (inferred from filename if omitted)")
    args = ap.parse_args()

    manager = args.manager
    if manager == "auto":
        manager = detect_manager()
    print(f"Using package manager: {manager}")

    data = scan_all(manager, workers=args.workers)

    fmt = args.format
    if fmt is None:
        if args.output.lower().endswith(".csv"):
            fmt = "csv"
        else:
            fmt = "json"

    if fmt == "json":
        write_json(data, args.output)
    else:
        write_csv(data, args.output)


if __name__ == "__main__":
    main()

