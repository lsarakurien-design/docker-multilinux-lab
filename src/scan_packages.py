#!/usr/bin/env python3
"""
scan_packages.py

Scan installed packages on Debian/Ubuntu (dpkg) or RedHat (rpm) systems.
Outputs JSON or CSV with package name, version, files and directories.

Usage:
  python3 scan_packages.py --output packages.json
  python3 scan_packages.py --output packages.csv --format csv --manager auto --workers 8

No 3rd-party Python packages required.
"""
from __future__ import annotations
import argparse
import json
import csv
import shutil
import subprocess
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Iterable, Tuple, Dict, Any

def detect_manager() -> str:
    if shutil.which("dpkg-query") and shutil.which("dpkg"):
        return "dpkg"
    if shutil.which("rpm"):
        return "rpm"
    raise RuntimeError("No supported package manager detected (dpkg or rpm not found).")

def list_dpkg_packages() -> Iterable[Tuple[str, str]]:
    cmd = ["dpkg-query", "-W", "-f=${Package}\t${Version}\n"]
    p = subprocess.run(cmd, capture_output=True, text=True, check=True)
    for line in p.stdout.splitlines():
        if not line.strip():
            continue
        try:
            name, version = line.split("\t", 1)
        except ValueError:
            continue
        yield name, version

def list_dpkg_files(pkg: str) -> List[str]:
    try:
        p = subprocess.run(["dpkg", "-L", pkg], capture_output=True, text=True, check=True)
        return [l for l in p.stdout.splitlines() if l.strip()]
    except subprocess.CalledProcessError:
        return []

def list_rpm_packages() -> Iterable[Tuple[str, str]]:
    # name and version-release
    cmd = ["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"]
    p = subprocess.run(cmd, capture_output=True, text=True, check=True)
    for line in p.stdout.splitlines():
        if not line.strip():
            continue
        try:
            name, version = line.split("\t", 1)
        except ValueError:
            continue
        yield name, version

def list_rpm_files(pkg: str) -> List[str]:
    try:
        p = subprocess.run(["rpm", "-ql", pkg], capture_output=True, text=True, check=True)
        return [l for l in p.stdout.splitlines() if l.strip()]
    except subprocess.CalledProcessError:
        return []

def gather_packages(manager: str) -> List[Tuple[str,str]]:
    if manager == "dpkg":
        return list(list_dpkg_packages())
    elif manager == "rpm":
        return list(list_rpm_packages())
    else:
        raise ValueError("Unsupported manager: " + manager)

def get_files_for_package(manager: str, pkg_name: str) -> List[str]:
    if manager == "dpkg":
        return list_dpkg_files(pkg_name)
    else:
        return list_rpm_files(pkg_name)

def scan_all(manager: str, workers: int = 6) -> List[Dict[str, Any]]:
    pkgs = gather_packages(manager)
    total = len(pkgs)
    print(f"Found {total} installed packages (manager={manager}). Scanning files with {workers} workers...")
    results: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        future_to_pkg = {ex.submit(get_files_for_package, manager, pkg): (pkg, idx)
                         for idx, pkg in enumerate([p[0] for p in pkgs])}
        # create mapping of name->version for quick lookup:
        version_map = {name: version for name, version in pkgs}
        processed = 0
        for fut in as_completed(future_to_pkg):
            pkg_name, _ = future_to_pkg[fut]
            try:
                files = fut.result()
            except Exception as e:
                files = []
                print(f"Warning: failed to get files for {pkg_name}: {e}")
            dirs = sorted({os.path.dirname(f) for f in files if f and '/' in f})
            results.append({
                "name": pkg_name,
                "version": version_map.get(pkg_name, ""),
                "files": files,
                "directories": dirs
            })
            processed += 1
            if processed % 50 == 0 or processed == total:
                print(f"  scanned {processed}/{total} packages")
    return results

def write_json(data: List[Dict[str,Any]], outpath: str):
    with open(outpath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"Wrote JSON to {outpath}")

def write_csv(data: List[Dict[str,Any]], outpath: str):
    # We'll flatten files and directories into pipe-separated fields.
    with open(outpath, "w", newline='', encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["name","version","file_count","files","directories"])
        for item in data:
            w.writerow([
                item["name"],
                item["version"],
                len(item["files"]),
                "|".join(item["files"]),
                "|".join(item["directories"]),
            ])
    print(f"Wrote CSV to {outpath}")

def main():
    ap = argparse.ArgumentParser(description="Scan installed packages and list files (dpkg or rpm).")
    ap.add_argument("--manager", choices=["auto","dpkg","rpm"], default="auto",
                    help="Which package manager to scan (default: auto-detect)")
    ap.add_argument("--workers", type=int, default=6, help="Number of concurrent workers for file listing.")
    ap.add_argument("--output", "-o", required=True, help="Output file path (json or csv based on --format).")
    ap.add_argument("--format", choices=["json","csv"], default="json", help="Output format.")
    args = ap.parse_args()

    manager = args.manager
    if manager == "auto":
        manager = detect_manager()
    print(f"Using manager: {manager}")

    data = scan_all(manager, workers=args.workers)
    if args.format == "json":
        write_json(data, args.output)
    else:
        write_csv(data, args.output)

if __name__ == "__main__":
    main()
