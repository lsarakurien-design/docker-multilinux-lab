#!/usr/bin/env python3
"""
scan_packages.py

Scans installed packages (dpkg or rpm), lists package files, computes MD5s,
and writes JSON/CSV output. Optionally temporarily installs missing packages
when --temp-install is provided. Also optional SQLite summary saving if
src/db.py or db.py is present with init_db/save_package functions.
"""

import argparse
import subprocess
import hashlib
import json
import csv
import os
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import List, Dict, Tuple, Any

# Try importing DB helper (works with package style or plain src folder)
try:
    from src.db import init_db, save_package  # when src is a package and you run project root
except Exception:
    try:
        from db import init_db, save_package  # when running file directly from src folder
    except Exception:
        # If DB helpers are not available, provide no-op placeholders so code still runs.
        init_db = None
        save_package = None


# -------------------------
# Helper functions
# -------------------------
def detect_manager() -> str:
    """Detect package manager: 'dpkg' (Debian/Ubuntu) or 'rpm' (RHEL/Fedora)."""
    if shutil_which("dpkg-query") or shutil_which("dpkg"):
        return "dpkg"
    if shutil_which("rpm"):
        return "rpm"
    return "dpkg"  # fallback


def shutil_which(cmd: str) -> bool:
    """Helper wrapper around shutil.which to avoid importing shutil in many places."""
    from shutil import which
    return which(cmd) is not None


def run_cmd(cmd: List[str], check=False, capture_output=True, text=True) -> subprocess.CompletedProcess:
    """Run subprocess command and return CompletedProcess. Simplifies calls."""
    return subprocess.run(cmd, check=check, capture_output=capture_output, text=text)


def is_package_installed(manager: str, pkg: str) -> bool:
    """Return True if package is installed (dpkg or rpm)."""
    try:
        if manager == "dpkg":
            cmd = ["dpkg-query", "-W", "-f=${Status}", pkg]
            p = run_cmd(cmd, capture_output=True, text=True, check=True)
            return "installed" in p.stdout.lower()
        else:  # rpm
            cmd = ["rpm", "-q", pkg]
            p = run_cmd(cmd, capture_output=True, text=True)
            return p.returncode == 0
    except subprocess.CalledProcessError:
        return False
    except Exception:
        return False


def install_package(manager: str, pkg: str) -> bool:
    """Temporarily install a package. Returns True on success."""
    # WARNING: destructive operation. Run only in disposable VM if unsure.
    try:
        if manager == "dpkg":
            cmd = ["sudo", "apt-get", "install", "-y", pkg]
        else:
            cmd = ["sudo", "yum", "install", "-y", pkg]
        run_cmd(cmd, check=True, capture_output=False, text=True)
        return True
    except subprocess.CalledProcessError:
        return False
    except Exception:
        return False


def remove_package(manager: str, pkg: str) -> bool:
    """Remove package (used to cleanup temporary installs)."""
    try:
        if manager == "dpkg":
            cmd = ["sudo", "apt-get", "remove", "-y", pkg]
        else:
            cmd = ["sudo", "yum", "remove", "-y", pkg]
        run_cmd(cmd, check=True, capture_output=False, text=True)
        return True
    except subprocess.CalledProcessError:
        return False
    except Exception:
        return False


def compute_md5(path: str) -> str:
    """Return hex md5 of file at path, or None if not readable."""
    try:
        if not os.path.isfile(path):
            return None
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def get_files_for_package(manager: str, pkg: str) -> List[Dict[str, Any]]:
    """
    Return a list of dicts describing files for a package:
    [{"path": "/usr/bin/foo", "md5": "abcd..."}, ...]
    If file doesn't exist or md5 cannot be computed, md5 is None.
    """
    files = []
    try:
        if manager == "dpkg":
            cmd = ["dpkg", "-L", pkg]
            p = run_cmd(cmd, check=False, capture_output=True, text=True)
            out = p.stdout
        else:
            cmd = ["rpm", "-ql", pkg]
            p = run_cmd(cmd, check=False, capture_output=True, text=True)
            out = p.stdout

        for line in out.splitlines():
            path = line.strip()
            if not path:
                continue
            # Some package listing lines are directories; still include them but md5 None
            md5 = compute_md5(path) if os.path.isfile(path) else None
            files.append({"path": path, "md5": md5})
    except Exception:
        # If querying files failed (package missing or other), return empty list
        pass

    return files


# -------------------------
# Worker function
# -------------------------
def worker(pkg_tuple: Tuple[str, str], manager: str, temp_install: bool) -> Dict[str, Any]:
    """
    Worker that scans a single package tuple (name, version).
    If temp_install is True and the package is missing, it will install
    the package, scan it, then remove it.
    Returns a dictionary describing the package (name, version, files, etc).
    """
    name, version = pkg_tuple
    temp_installed = False

    try:
        # 1) Check whether package is already installed
        if not is_package_installed(manager, name):
            if temp_install:
                print(f"[INFO] {name} not installed — attempting temporary install...")
                temp_installed = install_package(manager, name)
                if not temp_installed:
                    print(f"[WARN] Could not install {name}, recording as missing.")
                    return {
                        "name": name,
                        "version": "",
                        "files": [],
                        "directories": [],
                        "missing": True
                    }
            else:
                # not installed and not allowed to temp install
                print(f"[SKIP] {name} not installed (use --temp-install to include).")
                return {
                    "name": name,
                    "version": "",
                    "files": [],
                    "directories": [],
                    "missing": True
                }

        # 2) Now package should be installed: obtain the file list
        files = get_files_for_package(manager, name)

        # 3) (Optional) Ensure md5 computed above; result already contains md5
        result = {
            "name": name,
            "version": version if version is not None else "",
            "files": files,
            "directories": [],   # unused currently but included per spec
            "missing": False
        }

        return result

    except Exception as e:
        traceback.print_exc()
        return {
            "name": name,
            "version": version if version is not None else "",
            "files": [],
            "directories": [],
            "missing": True,
            "error": str(e)
        }

    finally:
        # 4) Cleanup: remove temporary install if we performed one
        if temp_installed:
            try:
                print(f"[CLEANUP] Removing temporary package {name}...")
                remove_package(manager, name)
            except Exception:
                traceback.print_exc()


# -------------------------
# Scanning orchestration
# -------------------------
def list_installed_packages(manager: str) -> List[Tuple[str, str]]:
    """
    Return list of (name, version) for installed packages for the given manager.
    """
    pkgs: List[Tuple[str, str]] = []
    try:
        if manager == "dpkg":
            # dpkg-query outputs "package<TAB>version\n"
            cmd = ["dpkg-query", "-W", "-f=${Package}\t${Version}\n"]
            p = run_cmd(cmd, check=True, capture_output=True, text=True)
            for line in p.stdout.splitlines():
                if not line.strip():
                    continue
                parts = line.split("\t")
                name = parts[0]
                version = parts[1] if len(parts) > 1 else ""
                pkgs.append((name, version))
        else:
            # rpm -qa with queryformat gives name and version-release
            cmd = ["rpm", "-qa", "--queryformat", "%{NAME}\t%{VERSION}-%{RELEASE}\n"]
            p = run_cmd(cmd, check=True, capture_output=True, text=True)
            for line in p.stdout.splitlines():
                if not line.strip():
                    continue
                parts = line.split("\t")
                name = parts[0]
                version = parts[1] if len(parts) > 1 else ""
                pkgs.append((name, version))
    except Exception:
        # Fallback to empty list if something goes wrong
        pass

    return pkgs


def scan_all(manager: str, workers: int, temp_install: bool) -> List[Dict[str, Any]]:
    """
    Scan all installed packages using a pool of workers. Returns list of package dicts.
    """
    pkgs = list_installed_packages(manager)
    total = len(pkgs)
    print(f"Found {total} installed packages (manager={manager}). Scanning with {workers} threads...")
    results: List[Dict[str, Any]] = []

    bound_worker = partial(worker, manager=manager, temp_install=temp_install)
    # Use ThreadPoolExecutor for I/O bound tasks (reading files, calling subprocess)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        # ex.map returns results in the original order
        for idx, res in enumerate(ex.map(bound_worker, pkgs), start=1):
            results.append(res)
            if idx % 50 == 0 or idx == total:
                print(f"Scanned {idx}/{total} packages")

    return results


# -------------------------
# Output helpers
# -------------------------
def write_json(results: List[Dict[str, Any]], path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"✅ Wrote JSON report to {path}")


def write_csv(results: List[Dict[str, Any]], path: str) -> None:
    """
    Flatten the results to CSV rows. Each file becomes one row:
    package_name, package_version, file_path, md5, missing
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["package", "version", "path", "md5", "missing"])
        for pkg in results:
            name = pkg.get("name", "")
            version = pkg.get("version", "")
            missing = bool(pkg.get("missing", False))
            files = pkg.get("files", [])
            if not files:
                writer.writerow([name, version, "", "", missing])
            else:
                for fi in files:
                    writer.writerow([name, version, fi.get("path", ""), fi.get("md5", ""), missing])
    print(f"✅ Wrote CSV report to {path}")


# -------------------------
# Main
# -------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="Scan installed packages and list files (dpkg or rpm).")
    ap.add_argument("--manager", choices=["auto", "dpkg", "rpm"], default="auto",
                    help="Which package manager to scan (default: auto-detect)")
    ap.add_argument("--workers", type=int, default=6,
                    help="Number of concurrent workers for scanning files")
    ap.add_argument("--output", "-o", required=True,
                    help="Output file path (e.g. data/packages.json or data/packages.csv)")
    ap.add_argument("--format", choices=["json", "csv"], default=None,
                    help="Output format (inferred from filename if omitted)")
    ap.add_argument("--temp-install", action="store_true",
                    help="If a package is missing, temporarily install it, scan, then remove it (use in disposable VM)")
    args = ap.parse_args()

    # Determine manager
    manager = args.manager
    if manager == "auto":
        manager = detect_manager()
    print(f"Using package manager: {manager}")

    # Do the scan
    results = scan_all(manager, workers=args.workers, temp_install=args.temp_install)

    # Decide format
    fmt = args.format
    if fmt is None:
        if args.output.lower().endswith(".csv"):
            fmt = "csv"
        else:
            fmt = "json"

    # Write JSON or CSV
    if fmt == "json":
        write_json(results, args.output)
    else:
        write_csv(results, args.output)

    # Optional: Save to SQLite if DB functions are available
    if init_db and save_package:
        try:
            conn = init_db()
            for pkg in results:
                save_package(conn, pkg)
            conn.close()
            print("✅ Wrote SQLite summary to data/packages.db")
        except Exception:
            print("[WARN] Failed to write SQLite summary:")
            traceback.print_exc()
    else:
        # DB helper not found: skip quietly
        pass


if __name__ == "__main__":
    main()

