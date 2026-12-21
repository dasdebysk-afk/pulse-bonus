# -*- coding: utf-8 -*-
"""Упаковывает готовую сборку dist\\PulseBonus в архив для GitHub Releases (автообновление).

Что попадает в архив: только файлы программы/ресурсов (PulseBonus.exe, DLL, assets, ...).
Что НЕ попадает: state.json, secrets.dat, webprofile/, update/ и временные файлы.

Результат в папке release/:
  PulseBonus-win64.zip          — архив, который скачивает автообновление
  PulseBonus-win64.zip.sha256   — контрольная сумма в формате `sha256sum` (обязательна для обновления)

Запуск:  python make_release.py [--check]
  --check  только проверить сборку и показать, что попадёт в архив (ничего не пишет)
"""
from __future__ import annotations

import hashlib
import os
import sys
import zipfile

from pulse_update import APP_VERSION, ASSET_SHA, ASSET_ZIP, REPO

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(ROOT, "dist", "PulseBonus")
OUT_DIR = os.path.join(ROOT, "release")

# личные данные и служебные папки: в релиз не попадают никогда
EXCLUDE_TOP = {"state.json", "secrets.dat", "webprofile", "update"}
EXCLUDE_DIRS = {"__pycache__", "webprofile"}
EXCLUDE_SUFFIXES = (".tmp", ".bak", ".log", ".pyc", ".pyo")


class ReleaseError(RuntimeError):
    pass


def collect_files(src_dir: str = SRC_DIR) -> list[tuple[str, str]]:
    """Список (полный путь, путь в архиве) для файлов сборки. Личные данные отбрасываются."""
    src_dir = os.path.abspath(src_dir)
    if not os.path.isdir(src_dir):
        raise ReleaseError("Нет папки сборки: " + src_dir + " (сначала build_exe.bat и выкладка в dist\\PulseBonus)")
    exe = os.path.join(src_dir, "PulseBonus.exe")
    if not os.path.isfile(exe) or os.path.getsize(exe) < 1024:
        raise ReleaseError("В папке сборки нет PulseBonus.exe")
    files: list[tuple[str, str]] = []
    for base, dirs, names in os.walk(src_dir):
        rel = os.path.relpath(base, src_dir)
        at_root = rel == "."
        keep_dirs = []
        for d in sorted(dirs):
            if d in EXCLUDE_DIRS:
                continue
            if at_root and d in EXCLUDE_TOP:
                continue
            keep_dirs.append(d)
        dirs[:] = keep_dirs
        for name in sorted(names):
            if at_root and name in EXCLUDE_TOP:
                continue
            if name.lower().endswith(EXCLUDE_SUFFIXES):
                continue
            full = os.path.join(base, name)
            if not os.path.isfile(full) or os.path.islink(full):
                continue
            arc = os.path.relpath(full, src_dir).replace(os.sep, "/")
            files.append((full, arc))
    if not any(arc == "PulseBonus.exe" for _, arc in files):
        raise ReleaseError("PulseBonus.exe не попал в список файлов релиза")
    return files


def build_release(src_dir: str = SRC_DIR, out_dir: str = OUT_DIR, version: str = APP_VERSION) -> dict:
    """Создаёт zip и .sha256. Возвращает сведения об архиве."""
    files = collect_files(src_dir)
    os.makedirs(out_dir, exist_ok=True)
    zip_path = os.path.join(out_dir, ASSET_ZIP)
    tmp_zip = zip_path + ".tmp"
    try:
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for full, arc in files:
                zf.write(full, arc)
        os.replace(tmp_zip, zip_path)
    finally:
        if os.path.exists(tmp_zip):
            try:
                os.remove(tmp_zip)
            except OSError:
                pass
    h = hashlib.sha256()
    with open(zip_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    digest = h.hexdigest()
    sha_path = os.path.join(out_dir, ASSET_SHA)
    with open(sha_path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(f"{digest}  {ASSET_ZIP}\n")
    return {
        "zip": zip_path, "sha_file": sha_path, "sha256": digest, "version": version,
        "tag": "v" + version, "files": len(files), "size": os.path.getsize(zip_path),
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    check_only = "--check" in args
    try:
        files = collect_files()
        if check_only:
            print(f"Pulse Bonus {APP_VERSION} -> release ({len(files)} files)")
            for _, arc in files[:25]:
                print("  " + arc)
            if len(files) > 25:
                print(f"  ... and {len(files) - 25} more")
            skipped = [n for n in sorted(EXCLUDE_TOP) if os.path.exists(os.path.join(SRC_DIR, n))]
            if skipped:
                print("Excluded personal/service entries: " + ", ".join(skipped))
            return 0
        r = build_release()
    except ReleaseError as exc:
        print("ERROR: " + str(exc))
        return 1
    print(f"Release archive: {r['zip']} ({r['files']} files, {r['size'] / (1024 * 1024):.1f} MB)")
    print(f"SHA256: {r['sha256']}")
    print(f"Sidecar: {r['sha_file']}")
    print("")
    print(f"Publish on GitHub (tag {r['tag']}, repo {REPO}):")
    print(f'  gh release create {r["tag"]} "{r["zip"]}" "{r["sha_file"]}" '
          f'--repo {REPO} --title "Pulse Bonus {r["version"]}" --notes-file RELEASE_NOTES.md')
    return 0


if __name__ == "__main__":
    sys.exit(main())
