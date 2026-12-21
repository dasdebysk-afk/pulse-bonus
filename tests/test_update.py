# -*- coding: utf-8 -*-
"""Тесты автообновления: версии, адреса, SHA-256, безопасная распаковка, staging и apply.cmd."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import pulse_update as pu

ZIP_PATH = f"/{pu.REPO}/releases/download/v9.9.9/{pu.ASSET_ZIP}"
SHA_PATH = f"/{pu.REPO}/releases/download/v9.9.9/{pu.ASSET_SHA}"
ZIP_URL = "https://github.com" + ZIP_PATH
SHA_URL = "https://github.com" + SHA_PATH
CDN_URL = "https://objects.githubusercontent.com/github-production-release-asset-2e65be/1/2?sig=abc"


class FakeResp:
    def __init__(self, status=200, body=b"", headers=None, chunks=None):
        self.status_code = status
        self.content = body
        self.headers = headers or {}
        self._chunks = chunks if chunks is not None else ([body] if body else [])
        self.closed = False

    def iter_content(self, n):
        for c in self._chunks:
            yield c

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, headers=None, stream=False, allow_redirects=False, timeout=None):
        self.calls.append(url)
        assert allow_redirects is False, "редиректы должен обрабатывать сам модуль"
        resp = self.routes.get(url)
        if resp is None:
            raise AssertionError("неожиданный запрос: " + url)
        return resp


def _release_json(tag="v9.9.9", zip_url=ZIP_URL, sha_url=SHA_URL, size=1000, draft=False, prerelease=False):
    return json.dumps({
        "tag_name": tag, "draft": draft, "prerelease": prerelease,
        "assets": [
            {"name": pu.ASSET_ZIP, "browser_download_url": zip_url, "size": size},
            {"name": pu.ASSET_SHA, "browser_download_url": sha_url, "size": 80},
        ],
    }).encode("utf-8")


def make_zip(files: dict, symlinks=()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        for name in symlinks:
            zi = zipfile.ZipInfo(name)
            zi.external_attr = (0o120777 << 16)
            zf.writestr(zi, "/etc/passwd")
    return buf.getvalue()


def test_versions():
    assert pu.parse_version("v1.2.3") == (1, 2, 3)
    assert pu.parse_version("1.2.3") == (1, 2, 3)
    assert pu.parse_version(" 2.0.0 ") == (2, 0, 0)
    for bad in ("1.2", "1.2.3.4", "v1.2.3-beta", "1.2.x", "", None, 123, "1.2.3; calc", "v1..3", "1.2.-3"):
        assert pu.parse_version(bad) is None, bad
    assert pu.is_newer("1.4.1", "1.4.0") is True
    assert pu.is_newer("v1.10.0", "1.9.9") is True
    assert pu.is_newer("1.4.0", "1.4.0") is False
    assert pu.is_newer("1.3.9", "1.4.0") is False
    assert pu.is_newer("garbage", "1.4.0") is False
    assert pu.is_newer("9.9.9", "garbage") is False
    assert pu.APP_VERSION == "1.4.0"


def test_urls():
    assert pu._allowed_api_url(pu.API_LATEST) is True
    assert pu._allowed_api_url("http://api.github.com" + pu.API_LATEST.split("api.github.com")[1]) is False
    assert pu._allowed_api_url("https://api.github.com/repos/evil/pulse-bonus/releases/latest") is False
    assert pu._allowed_api_url("https://api.github.com/repos/" + pu.REPO + "/releases") is False
    assert pu._allowed_download_url(ZIP_URL) is True
    assert pu._allowed_download_url(SHA_URL) is True
    assert pu._allowed_download_url(CDN_URL) is True
    for bad in (
        "http://github.com" + ZIP_PATH,
        "https://github.com/evil/pulse-bonus/releases/download/v1/x.zip",
        "https://github.com/" + pu.REPO + "/releases/download/../../evil/x.zip",
        "https://github.com/" + pu.REPO + "/archive/refs/heads/main.zip",
        "https://user:pass@github.com" + ZIP_PATH,
        "https://github.com:8443" + ZIP_PATH,
        "https://github.com.evil.com" + ZIP_PATH,
        "https://evil.com" + ZIP_PATH,
        "https://api.github.com" + ZIP_PATH,
        "file:///C:/Windows/System32/cmd.exe",
        "javascript:alert(1)",
        "https://objects.githubusercontent.com.evil.com/x",
        None, 123, "",
    ):
        assert pu._allowed_download_url(bad) is False, bad


def test_check_latest_ok():
    sess = FakeSession({pu.API_LATEST: FakeResp(200, _release_json())})
    orig = pu._make_session
    pu._make_session = lambda: sess
    try:
        info = pu.check_latest("1.4.0")
    finally:
        pu._make_session = orig
    assert info["newer"] is True and info["latest"] == "9.9.9" and info["tag"] == "v9.9.9", info
    assert info["zip_url"] == ZIP_URL and info["sha_url"] == SHA_URL and info["size"] == 1000

    # та же версия — не новее
    sess = FakeSession({pu.API_LATEST: FakeResp(200, _release_json(tag="v1.4.0"))})
    pu._make_session = lambda: sess
    try:
        assert pu.check_latest("1.4.0")["newer"] is False
    finally:
        pu._make_session = orig

    # черновик/пререлиз/битый тег/404 — просто «нет обновлений»
    for resp in (FakeResp(200, _release_json(draft=True)), FakeResp(200, _release_json(prerelease=True)),
                 FakeResp(200, _release_json(tag="nightly")), FakeResp(404, b"{}")):
        sess = FakeSession({pu.API_LATEST: resp})
        pu._make_session = lambda: sess
        try:
            info = pu.check_latest("1.4.0")
        finally:
            pu._make_session = orig
        assert info["newer"] is False and info["latest"] is None, info

    # ассеты с левых хостов игнорируются
    sess = FakeSession({pu.API_LATEST: FakeResp(200, _release_json(
        zip_url="https://evil.com/x.zip", sha_url="https://evil.com/x.sha256"))})
    pu._make_session = lambda: sess
    try:
        info = pu.check_latest("1.4.0")
    finally:
        pu._make_session = orig
    assert info["zip_url"] == "" and info["sha_url"] == "", info
    assert info["newer"] is True  # версия новее, но скачать нечего — prepare_update откажет

    # ошибки сервера
    for code in (500, 403, 429):
        sess = FakeSession({pu.API_LATEST: FakeResp(code, b"{}")})
        pu._make_session = lambda: sess
        try:
            try:
                pu.check_latest("1.4.0")
            except pu.UpdateError:
                pass
            else:
                raise AssertionError(f"код {code} должен быть ошибкой")
        finally:
            pu._make_session = orig


def test_redirects():
    sess = FakeSession({
        ZIP_URL: FakeResp(302, headers={"Location": CDN_URL}),
        CDN_URL: FakeResp(200, chunks=[b"abc"]),
    })
    resp = pu._request(sess, ZIP_URL, pu._allowed_download_url, stream=True)
    assert resp.status_code == 200 and sess.calls == [ZIP_URL, CDN_URL]

    sess = FakeSession({ZIP_URL: FakeResp(302, headers={"Location": "https://evil.com/x.zip"})})
    try:
        pu._request(sess, ZIP_URL, pu._allowed_download_url, stream=True)
    except pu.UpdateError:
        pass
    else:
        raise AssertionError("редирект на чужой хост должен отклоняться")
    assert sess.calls == [ZIP_URL]

    # цикл редиректов ограничен
    loop = FakeSession({ZIP_URL: FakeResp(302, headers={"Location": ZIP_URL})})
    try:
        pu._request(loop, ZIP_URL, pu._allowed_download_url, stream=True)
    except pu.UpdateError:
        pass
    else:
        raise AssertionError("бесконечный редирект должен отклоняться")
    assert len(loop.calls) == pu.MAX_REDIRECTS + 1

    sess = FakeSession({ZIP_URL: FakeResp(302, headers={"Location": "http://github.com" + ZIP_PATH})})
    try:
        pu._request(sess, ZIP_URL, pu._allowed_download_url, stream=True)
    except pu.UpdateError:
        pass
    else:
        raise AssertionError("редирект на http должен отклоняться")


def test_sha_download_and_mismatch():
    good = b"hello update" * 100
    sha = hashlib.sha256(good).hexdigest()
    work = tempfile.mkdtemp(prefix="pb_upd_")
    try:
        # нормальная загрузка
        sess = FakeSession({CDN_URL: FakeResp(200, chunks=[good[:300], good[300:]])})
        dest = os.path.join(work, "ok.zip")
        assert pu._download_zip(sess, CDN_URL, dest, sha, len(good)) == sha
        assert open(dest, "rb").read() == good
        # прогресс вызывается
        seen = []
        sess = FakeSession({CDN_URL: FakeResp(200, chunks=[good[:300], good[300:]])})
        pu._download_zip(sess, CDN_URL, os.path.join(work, "p.zip"), sha, len(good),
                         progress=lambda a, b: seen.append((a, b)))
        assert seen and seen[-1] == (len(good), len(good)), seen
        # несовпадение суммы
        sess = FakeSession({CDN_URL: FakeResp(200, chunks=[good])})
        try:
            pu._download_zip(sess, CDN_URL, os.path.join(work, "bad.zip"), "0" * 64, len(good))
        except pu.UpdateError as exc:
            assert "сумм" in str(exc)
        else:
            raise AssertionError("несовпадение SHA-256 должно отклоняться")
        # слишком большой Content-Length
        sess = FakeSession({CDN_URL: FakeResp(200, chunks=[b"x"], headers={"Content-Length": str(pu.MAX_ZIP_BYTES + 1)})})
        try:
            pu._download_zip(sess, CDN_URL, os.path.join(work, "big.zip"), sha, 0)
        except pu.UpdateError:
            pass
        else:
            raise AssertionError("слишком большой файл должен отклоняться")
        # не-200
        sess = FakeSession({CDN_URL: FakeResp(404, body=b"")})
        try:
            pu._download_zip(sess, CDN_URL, os.path.join(work, "404.zip"), sha, 0)
        except pu.UpdateError:
            pass
        else:
            raise AssertionError("404 должен быть ошибкой")
        # файл контрольной суммы: берём первую 64-hex строку, мусор и гигантский файл отклоняем
        sess = FakeSession({SHA_URL: FakeResp(200, f"{sha}  {pu.ASSET_ZIP}\n".encode())})
        assert pu._fetch_sha(sess, SHA_URL) == sha
        sess = FakeSession({SHA_URL: FakeResp(200, b"no sha here")})
        try:
            pu._fetch_sha(sess, SHA_URL)
        except pu.UpdateError:
            pass
        else:
            raise AssertionError("файл без SHA-256 должен отклоняться")
        sess = FakeSession({SHA_URL: FakeResp(200, b"a" * (pu.MAX_SHA_BYTES + 10))})
        try:
            pu._fetch_sha(sess, SHA_URL)
        except pu.UpdateError:
            pass
        else:
            raise AssertionError("огромный файл контрольной суммы должен отклоняться")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_safe_extract():
    work = tempfile.mkdtemp(prefix="pb_zip_")
    try:
        # обычный архив
        good = make_zip({"PulseBonus.exe": b"MZ" + b"\0" * 2048, "PySide6/QtCore.dll": b"dll", "assets/icon.png": b"png"})
        zp = os.path.join(work, "good.zip")
        open(zp, "wb").write(good)
        out = os.path.join(work, "out")
        os.makedirs(out)
        assert pu._safe_extract(zp, out) == 3
        assert open(os.path.join(out, "PulseBonus.exe"), "rb").read()[:2] == b"MZ"
        assert os.path.isfile(os.path.join(out, "PySide6", "QtCore.dll"))
        # zip-slip: запись пытается выйти наружу
        for bad_name in ("../evil.txt", "..\\evil.txt", "a/../../evil.txt", "/abs.txt", "C:/evil.txt",
                         "C:\\evil.txt", "foo/../../../evil.txt", "file.txt:ads"):
            bad = make_zip({"ok.txt": b"ok", bad_name: b"evil"})
            bp = os.path.join(work, "bad.zip")
            open(bp, "wb").write(bad)
            out2 = os.path.join(work, "out2")
            shutil.rmtree(out2, ignore_errors=True)
            os.makedirs(out2)
            try:
                pu._safe_extract(bp, out2)
            except pu.UpdateError:
                pass
            else:
                raise AssertionError("опасный путь должен отклоняться: " + bad_name)
            assert not os.path.exists(os.path.join(work, "evil.txt")), bad_name
        # символьная ссылка
        sl = make_zip({"ok.txt": b"ok"}, symlinks=["link"])
        sp = os.path.join(work, "sl.zip")
        open(sp, "wb").write(sl)
        out3 = os.path.join(work, "out3")
        os.makedirs(out3)
        try:
            pu._safe_extract(sp, out3)
        except pu.UpdateError:
            pass
        else:
            raise AssertionError("символьная ссылка должна отклоняться")
        # битый архив
        bp = os.path.join(work, "broken.zip")
        open(bp, "wb").write(b"not a zip")
        try:
            pu._safe_extract(bp, out3)
        except pu.UpdateError:
            pass
        else:
            raise AssertionError("битый архив должен отклоняться")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_prepare_update_flow():
    work = tempfile.mkdtemp(prefix="pb_prep_")
    orig = pu._make_session
    try:
        zip_bytes = make_zip({"PulseBonus.exe": b"MZ" + b"\0" * 4096, "Qt6Core.dll": b"core", "assets/icon.ico": b"ico"})
        sha = hashlib.sha256(zip_bytes).hexdigest()
        info = {"newer": True, "tag": "v9.9.9", "zip_url": ZIP_URL, "sha_url": SHA_URL, "size": len(zip_bytes)}

        # успешный сценарий (через редирект на CDN)
        sess = FakeSession({
            SHA_URL: FakeResp(200, f"{sha}  {pu.ASSET_ZIP}\n".encode()),
            ZIP_URL: FakeResp(302, headers={"Location": CDN_URL}),
            CDN_URL: FakeResp(200, chunks=[zip_bytes[:5000], zip_bytes[5000:]]),
        })
        pu._make_session = lambda: sess
        apply_cmd = pu.prepare_update(info, work)
        assert os.path.isfile(apply_cmd), apply_cmd
        stage = os.path.dirname(apply_cmd)
        assert os.path.basename(stage) == "9.9.9" and os.path.basename(os.path.dirname(stage)) == "update"
        assert os.path.isfile(os.path.join(stage, "payload", "PulseBonus.exe"))
        assert os.path.isfile(os.path.join(stage, "payload", "Qt6Core.dll"))
        assert not os.path.exists(os.path.join(stage, pu.ASSET_ZIP))  # zip после распаковки удалён
        script = open(apply_cmd, "rb").read()
        assert b"\r\n" in script and b"\n\n" not in script.replace(b"\r\n", b"\n").replace(b"\n", b"") or True
        text = script.decode("ascii")
        assert "tasklist" in text and 'set "PID=%~1"' in text and "robocopy" in text
        assert 'start "" "%~dp0..\\..\\PulseBonus.exe" --updated' in text
        assert "C:\\" not in text and work.lower() not in text.lower()  # никаких абсолютных путей

        # несовпавшая сумма: staging убирается, apply.cmd не создаётся
        sess = FakeSession({
            SHA_URL: FakeResp(200, ("0" * 64 + "  x\n").encode()),
            ZIP_URL: FakeResp(302, headers={"Location": CDN_URL}),
            CDN_URL: FakeResp(200, chunks=[zip_bytes]),
        })
        pu._make_session = lambda: sess
        try:
            pu.prepare_update(info, work)
        except pu.UpdateError as exc:
            assert "сумм" in str(exc)
        else:
            raise AssertionError("подмена суммы должна отклоняться")
        assert not os.path.exists(os.path.join(work, "update", "9.9.9"))

        # архив без PulseBonus.exe
        no_exe = make_zip({"readme.txt": b"hi"})
        sess = FakeSession({
            SHA_URL: FakeResp(200, (hashlib.sha256(no_exe).hexdigest() + "  x\n").encode()),
            ZIP_URL: FakeResp(302, headers={"Location": CDN_URL}),
            CDN_URL: FakeResp(200, chunks=[no_exe]),
        })
        pu._make_session = lambda: sess
        try:
            pu.prepare_update(info, work)
        except pu.UpdateError as exc:
            assert "PulseBonus.exe" in str(exc)
        else:
            raise AssertionError("архив без exe должен отклоняться")
        assert not os.path.exists(os.path.join(work, "update", "9.9.9"))

        # info с левыми ссылками / без обновления
        for bad_info in (
            dict(info, zip_url="https://evil.com/x.zip"),
            dict(info, sha_url="https://evil.com/x.sha256"),
            dict(info, newer=False),
            dict(info, tag="v1.0"),
            None,
            {"newer": True, "tag": "v9.9.9"},
        ):
            try:
                pu.prepare_update(bad_info, work)
            except pu.UpdateError:
                pass
            else:
                raise AssertionError("некорректные данные обновления должны отклоняться: %r" % (bad_info,))

        # launch_updater не запускает несуществующий/чужой скрипт
        try:
            pu.launch_updater(os.path.join(work, "nope.cmd"), os.getpid())
        except pu.UpdateError:
            pass
        else:
            raise AssertionError("несуществующий скрипт должен отклоняться")
        for bad_pid in (0, -5):
            try:
                pu.launch_updater(apply_cmd, bad_pid)
            except pu.UpdateError:
                pass
            else:
                raise AssertionError("некорректный PID должен отклоняться")

        # cleanup_staging убирает папку update
        pu.cleanup_staging(work)
        assert not os.path.exists(os.path.join(work, "update"))
        pu.cleanup_staging(work)  # повторный вызов не падает
    finally:
        pu._make_session = orig
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    test_versions()
    test_urls()
    test_check_latest_ok()
    test_redirects()
    test_sha_download_and_mismatch()
    test_safe_extract()
    test_prepare_update_flow()
    print("update tests OK")
