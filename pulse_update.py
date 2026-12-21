# -*- coding: utf-8 -*-
"""Автообновление Pulse Bonus через GitHub Releases.

Как устроено:
1. `check_latest()` спрашивает GitHub API о последнем релизе репозитория и сравнивает
   версию тега с установленной.
2. `prepare_update()` скачивает из этого же релиза zip-сборку и файл с SHA-256,
   сверяет контрольную сумму, безопасно распаковывает архив в папку `update/<версия>/payload`
   рядом с программой и кладёт туда `apply.cmd`.
3. `launch_updater()` запускает `apply.cmd`: он ждёт выхода текущего процесса,
   копирует новые файлы поверх старых (не трогая `state.json`, `secrets.dat`, `webprofile/`)
   и запускает новый `PulseBonus.exe`.

Сеть: только https, только GitHub (api.github.com, github.com, объектное хранилище релизов),
без системных прокси, с ограничением размера ответов и ручной проверкой каждого редиректа.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import shutil
import subprocess
import zipfile
from urllib.parse import urljoin, urlsplit

import requests

APP_VERSION = "1.4.0"
REPO = "dasdebysk-afk/pulse-bonus"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"/{REPO}/releases/download/"
ASSET_ZIP = "PulseBonus-win64.zip"
ASSET_SHA = ASSET_ZIP + ".sha256"
# сколько ждать между автоматическими проверками обновлений
CHECK_INTERVAL = 6 * 3600

TIMEOUT = 15.0
MAX_API_BYTES = 512 * 1024
MAX_SHA_BYTES = 4096
MAX_ZIP_BYTES = 700 * 1024 * 1024
MAX_UNPACKED_BYTES = 1600 * 1024 * 1024
MAX_MEMBERS = 6000
MAX_REDIRECTS = 4

_ALLOWED_HOSTS = {
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
_SHA_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")


class UpdateError(RuntimeError):
    """Понятная пользователю ошибка обновления."""


# ---------------------------------------------------------------------- версии
def parse_version(text) -> tuple[int, int, int] | None:
    if not isinstance(text, str):
        return None
    t = text.strip()
    if t[:1] in ("v", "V"):
        t = t[1:]
    parts = t.split(".")
    if len(parts) != 3:
        return None
    out: list[int] = []
    for part in parts:
        if not part or len(part) > 3 or not all(ch in "0123456789" for ch in part):
            return None
        out.append(int(part))
    return out[0], out[1], out[2]


def version_text(ver: tuple[int, int, int]) -> str:
    return "%d.%d.%d" % ver


def is_newer(latest, current: str = APP_VERSION) -> bool:
    lv = parse_version(latest) if isinstance(latest, str) else (tuple(latest) if isinstance(latest, tuple) else None)
    cv = parse_version(current)
    if lv is None or cv is None:
        return False
    return lv > cv


# ---------------------------------------------------------------------- адреса
def _host_of(url: str):
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or parts.username is not None or parts.password is not None:
        return None
    host = (parts.hostname or "").lower()
    if port not in (None, 443):
        return None
    return host, parts


def _allowed_api_url(url: str) -> bool:
    info = _host_of(url)
    if info is None:
        return False
    host, parts = info
    return host == "api.github.com" and parts.path == f"/repos/{REPO}/releases/latest"


def _allowed_download_url(url: str) -> bool:
    """Ссылка на файл релиза: github.com/<repo>/releases/download/... или объектное хранилище GitHub."""
    info = _host_of(url)
    if info is None:
        return False
    host, parts = info
    path = parts.path
    # без «..», обратных слэшей и процент-кодирования: ссылки релизов их не содержат,
    # а обойти проверку префикса через них не получится
    if "\\" in path or "%" in path or any(seg in ("..", ".") for seg in path.split("/")):
        return False
    if host == "github.com":
        return path.startswith(DOWNLOAD_PREFIX) and "//" not in path[len(DOWNLOAD_PREFIX) - 1:]
    if host in ("objects.githubusercontent.com", "release-assets.githubusercontent.com"):
        return path.startswith("/") and len(path) > 1 and "//" not in path
    return False


def _make_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # без системных прокси и .netrc
    return session


def _request(session, url: str, validate, *, headers: dict | None = None,
             stream: bool = False, timeout: float = TIMEOUT):
    """GET с ручной проверкой каждого редиректа (requests сам по себе ходит куда угодно)."""
    current = url
    for hop in range(MAX_REDIRECTS + 1):
        if not validate(current):
            raise UpdateError("Недопустимый адрес обновления")
        try:
            resp = session.get(
                current,
                headers=headers if hop == 0 else None,
                stream=stream,
                allow_redirects=False,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise UpdateError("Нет связи с GitHub") from exc
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location") or ""
            try:
                resp.close()
            except Exception:
                pass
            if not location:
                raise UpdateError("GitHub вернул пустой редирект")
            current = urljoin(current, location)
            continue
        return resp
    raise UpdateError("Слишком много перенаправлений")


# ---------------------------------------------------------------------- проверка
def check_latest(current: str = APP_VERSION, timeout: float = TIMEOUT) -> dict:
    """Сведения о последнем релизе. Отсутствие релизов — не ошибка: newer=False, latest=None."""
    if parse_version(current) is None:
        raise UpdateError("Неизвестная версия приложения")
    empty = {"latest": None, "tag": "", "newer": False, "zip_url": "", "sha_url": "", "size": 0}
    session = _make_session()
    resp = _request(
        session, API_LATEST, _allowed_api_url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"PulseBonus/{current}"},
        timeout=timeout,
    )
    try:
        if resp.status_code == 404:
            return empty  # релизов ещё нет
        if resp.status_code == 403 or resp.status_code == 429:
            raise UpdateError("GitHub временно ограничил запросы — попробуй позже")
        if resp.status_code != 200:
            raise UpdateError(f"GitHub ответил кодом {resp.status_code}")
        body = resp.content
    finally:
        try:
            resp.close()
        except Exception:
            pass
    if len(body) > MAX_API_BYTES:
        raise UpdateError("Слишком большой ответ GitHub")
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise UpdateError("GitHub вернул непонятный ответ") from exc
    if not isinstance(data, dict):
        raise UpdateError("GitHub вернул непонятный ответ")
    if data.get("draft") is True or data.get("prerelease") is True:
        return empty
    tag = data.get("tag_name")
    ver = parse_version(tag)
    if ver is None:
        return empty
    result = dict(empty)
    result["tag"] = f"v{version_text(ver)}"
    result["latest"] = version_text(ver)
    result["newer"] = is_newer(ver, current)
    assets = data.get("assets")
    if isinstance(assets, list):
        for asset in assets[:100]:
            if not isinstance(asset, dict):
                continue
            name = asset.get("name")
            url = asset.get("browser_download_url")
            if not isinstance(url, str) or not _allowed_download_url(url):
                continue
            if name == ASSET_ZIP:
                result["zip_url"] = url
                size = asset.get("size")
                if isinstance(size, int) and not isinstance(size, bool) and 0 < size <= MAX_ZIP_BYTES:
                    result["size"] = size
            elif name == ASSET_SHA:
                result["sha_url"] = url
    return result


# ---------------------------------------------------------------------- загрузка
def _fetch_sha(session, url: str) -> str:
    if not _allowed_download_url(url):
        raise UpdateError("Недопустимый адрес контрольной суммы")
    resp = _request(session, url, _allowed_download_url, stream=True)
    try:
        if resp.status_code != 200:
            raise UpdateError(f"Не удалось скачать контрольную сумму (код {resp.status_code})")
        data = b""
        for chunk in resp.iter_content(1024):
            if not chunk:
                continue
            data += chunk
            if len(data) > MAX_SHA_BYTES:
                raise UpdateError("Файл контрольной суммы слишком большой")
    finally:
        try:
            resp.close()
        except Exception:
            pass
    m = _SHA_RE.search(data.decode("ascii", "ignore"))
    if not m:
        raise UpdateError("В файле контрольной суммы нет SHA-256")
    return m.group(0).lower()


def _download_zip(session, url: str, dest_path: str, expected_sha: str, expected_size: int = 0,
                  progress=None) -> str:
    if not _allowed_download_url(url):
        raise UpdateError("Недопустимый адрес сборки")
    resp = _request(session, url, _allowed_download_url, stream=True)
    try:
        if resp.status_code != 200:
            raise UpdateError(f"Не удалось скачать обновление (код {resp.status_code})")
        length = resp.headers.get("Content-Length")
        try:
            if length is not None and int(length) > MAX_ZIP_BYTES:
                raise UpdateError("Файл обновления слишком большой")
        except ValueError:
            pass
        h = hashlib.sha256()
        total = 0
        with open(dest_path, "wb") as fh:
            for chunk in resp.iter_content(128 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_ZIP_BYTES:
                    raise UpdateError("Файл обновления слишком большой")
                h.update(chunk)
                fh.write(chunk)
                if progress is not None:
                    try:
                        progress(total, expected_size)
                    except Exception:
                        pass
    finally:
        try:
            resp.close()
        except Exception:
            pass
    digest = h.hexdigest()
    if digest != expected_sha:
        raise UpdateError("Контрольная сумма не совпала — обновление отменено")
    return digest


# ---------------------------------------------------------------------- распаковка
def _safe_extract(zip_path: str, dest_dir: str) -> int:
    """Распаковывает архив, отклоняя пути наружу, диски/ADS, ссылки и слишком большие файлы."""
    dest_real = os.path.realpath(dest_dir)
    count = 0
    written_total = 0
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise UpdateError("Архив обновления повреждён") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise UpdateError("В архиве обновления слишком много файлов")
        for info in infos:
            raw_name = info.filename
            name = raw_name.replace("\\", "/")
            # только относительные пути внутри папки распаковки
            if (not name or name.startswith("/") or ":" in name or "\x00" in name
                    or ntpath.splitdrive(name)[0]):
                raise UpdateError("Архив обновления содержит недопустимый путь")
            norm = ntpath.normpath(name)
            if norm in (".", "") or norm == ".." or norm.startswith(".." + os.sep) or norm.startswith("../"):
                raise UpdateError("Архив обновления содержит недопустимый путь")
            target = os.path.realpath(os.path.join(dest_real, norm))
            if target != dest_real and not target.startswith(dest_real + os.sep):
                raise UpdateError("Архив обновления содержит недопустимый путь")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise UpdateError("Архив обновления содержит символьную ссылку")
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            if info.file_size < 0 or written_total + info.file_size > MAX_UNPACKED_BYTES:
                raise UpdateError("Архив обновления слишком большой после распаковки")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            try:
                with zf.open(info) as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(256 * 1024)
                        if not chunk:
                            break
                        written_total += len(chunk)
                        if written_total > MAX_UNPACKED_BYTES:
                            raise UpdateError("Архив обновления слишком большой после распаковки")
                        dst.write(chunk)
            except UpdateError:
                raise
            except Exception as exc:
                raise UpdateError("Не удалось распаковать обновление") from exc
            count += 1
    return count


# ---------------------------------------------------------------------- установка
APPLY_SCRIPT_LINES = [
    "@echo off",
    "setlocal",
    'set "PID=%~1"',
    ":wait",
    'tasklist /FI "IMAGENAME eq PulseBonus.exe" /FI "PID eq %PID%" /NH 2>nul | find /I "PulseBonus.exe" >nul',
    "if not errorlevel 1 (",
    "  ping -n 2 127.0.0.1 >nul",
    "  goto wait",
    ")",
    'robocopy "%~dp0payload" "%~dp0..\\.." /E /R:10 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
    "if errorlevel 8 exit /b 1",
    'start "" "%~dp0..\\..\\PulseBonus.exe" --updated',
    "exit /b 0",
]


def stage_dir(base_dir: str, ver: tuple[int, int, int]) -> str:
    return os.path.join(base_dir, "update", version_text(ver))


def prepare_update(info: dict, base_dir: str, progress=None) -> str:
    """Скачивает и проверяет обновление, распаковывает его рядом с программой.

    Возвращает путь к apply.cmd, который нужно запустить после выхода приложения.
    """
    if not isinstance(info, dict) or info.get("newer") is not True:
        raise UpdateError("Обновление не требуется")
    ver = parse_version(str(info.get("tag") or ""))
    if ver is None:
        raise UpdateError("Некорректная версия обновления")
    zip_url = info.get("zip_url")
    sha_url = info.get("sha_url")
    if not isinstance(zip_url, str) or not isinstance(sha_url, str) \
            or not _allowed_download_url(zip_url) or not _allowed_download_url(sha_url):
        raise UpdateError("В релизе нет подходящих файлов обновления")
    expected_size = info.get("size") if isinstance(info.get("size"), int) else 0

    stage = stage_dir(os.path.abspath(base_dir), ver)
    payload = os.path.join(stage, "payload")
    zip_path = os.path.join(stage, ASSET_ZIP)
    try:
        if os.path.isdir(stage):
            shutil.rmtree(stage)
        os.makedirs(payload, exist_ok=True)
    except OSError as exc:
        raise UpdateError("Нет прав на запись в папку программы") from exc

    session = _make_session()
    try:
        expected_sha = _fetch_sha(session, sha_url)
        _download_zip(session, zip_url, zip_path, expected_sha, expected_size, progress=progress)
        if os.path.getsize(zip_path) > MAX_ZIP_BYTES:
            raise UpdateError("Файл обновления слишком большой")
        _safe_extract(zip_path, payload)
        exe = os.path.join(payload, "PulseBonus.exe")
        if not os.path.isfile(exe) or os.path.getsize(exe) < 1024:
            raise UpdateError("В архиве обновления нет PulseBonus.exe")
        try:
            os.remove(zip_path)
        except OSError:
            pass
        apply_cmd = os.path.join(stage, "apply.cmd")
        with open(apply_cmd, "w", encoding="ascii", newline="\r\n") as fh:
            fh.write("\n".join(APPLY_SCRIPT_LINES) + "\n")
        return apply_cmd
    except Exception:
        # недокачанное/битое обновление не должно валяться рядом с программой
        shutil.rmtree(stage, ignore_errors=True)
        raise


def launch_updater(apply_cmd: str, pid: int) -> None:
    """Запускает apply.cmd отдельным скрытым процессом: он дождётся выхода приложения и обновит файлы."""
    apply_cmd = os.path.abspath(apply_cmd)
    if not os.path.isfile(apply_cmd):
        raise UpdateError("Скрипт обновления не найден")
    if int(pid) <= 0:
        raise UpdateError("Не удалось определить процесс приложения")
    flags = 0
    for name in ("CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
        flags |= int(getattr(subprocess, name, 0) or 0)
    cmdline = f'cmd.exe /c ""{apply_cmd}" {int(pid)}"'
    try:
        subprocess.Popen(cmdline, creationflags=flags, close_fds=True, cwd=os.path.dirname(apply_cmd))
    except OSError as exc:
        raise UpdateError("Не удалось запустить обновление") from exc


def cleanup_staging(base_dir: str) -> None:
    """Убирает остатки прошлых обновлений (вызывается при старте; ошибки игнорируются)."""
    root = os.path.join(os.path.abspath(base_dir), "update")
    try:
        if os.path.isdir(root):
            shutil.rmtree(root, ignore_errors=True)
    except Exception:
        pass
