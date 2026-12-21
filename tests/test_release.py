# -*- coding: utf-8 -*-
"""Тест упаковки релиза: личные данные не попадают в архив, exe в корне, .sha256 совпадает с zip."""
import hashlib
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import make_release as mr
import pulse_update as pu


def _write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def test_release_archive():
    work = tempfile.mkdtemp(prefix="pb_rel_")
    try:
        src = os.path.join(work, "PulseBonus")
        out = os.path.join(work, "release")
        _write(os.path.join(src, "PulseBonus.exe"), b"MZ" + b"\0" * 4096)
        _write(os.path.join(src, "Qt6Core.dll"), b"dll")
        _write(os.path.join(src, "assets", "icon.png"), b"png")
        _write(os.path.join(src, "PySide6", "plugins", "x.dll"), b"x")
        # личное и служебное — не должно попасть
        _write(os.path.join(src, "state.json"), b"{}")
        _write(os.path.join(src, "secrets.dat"), b"secret")
        _write(os.path.join(src, "webprofile", "Cookies"), b"cookie")
        _write(os.path.join(src, "update", "1.0.0", "payload", "PulseBonus.exe"), b"MZ" + b"\0" * 2048)
        _write(os.path.join(src, "junk.log"), b"log")
        _write(os.path.join(src, "__pycache__", "a.pyc"), b"pyc")
        _write(os.path.join(src, "assets", "old.bak"), b"bak")

        r = mr.build_release(src, out, version="1.4.0")
        assert r["tag"] == "v1.4.0" and r["version"] == "1.4.0"
        assert os.path.basename(r["zip"]) == pu.ASSET_ZIP
        assert os.path.basename(r["sha_file"]) == pu.ASSET_SHA
        with zipfile.ZipFile(r["zip"]) as zf:
            names = set(zf.namelist())
            assert zf.testzip() is None
        assert names == {"PulseBonus.exe", "Qt6Core.dll", "assets/icon.png", "PySide6/plugins/x.dll"}, names
        for bad in ("state.json", "secrets.dat", "webprofile/Cookies", "update/1.0.0/payload/PulseBonus.exe",
                    "junk.log", "__pycache__/a.pyc", "assets/old.bak"):
            assert bad not in names, bad

        real_sha = hashlib.sha256(open(r["zip"], "rb").read()).hexdigest()
        text = open(r["sha_file"], "r", encoding="ascii").read()
        assert text == f"{real_sha}  {pu.ASSET_ZIP}\n", text
        assert r["sha256"] == real_sha and r["files"] == 4

        # повторная сборка перезаписывает архив
        r2 = mr.build_release(src, out, version="1.4.0")
        assert r2["sha256"] == real_sha

        # ошибки: нет exe / нет папки
        empty = os.path.join(work, "empty")
        os.makedirs(empty)
        for bad_src in (empty, os.path.join(work, "nope")):
            try:
                mr.build_release(bad_src, out)
            except mr.ReleaseError:
                pass
            else:
                raise AssertionError("без PulseBonus.exe релиз собираться не должен")

        # --check ничего не создаёт
        before = set(os.listdir(out))
        assert mr.main(["--check"]) == 0
        assert set(os.listdir(out)) == before
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    test_release_archive()
    print("release tests OK")
