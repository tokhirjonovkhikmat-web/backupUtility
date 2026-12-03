"""Backup Utility — local-first backup manager.
Python 3.10+ | Flask | ZIP | SHA-256
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import platform
import tempfile
from logging.handlers import RotatingFileHandler
import json
import re
import shutil
import sys
import time
import uuid
import zipfile
from pathlib import Path
from datetime import datetime
from apscheduler.schedulers.background import BackgroundScheduler
from typing import Any

from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from waitress import serve

# PyInstaller stores bundled resources separately from writable user data.
# Keep storage/settings beside the EXE so updates do not erase user backups.
FROZEN = bool(getattr(sys, "frozen", False))
RESOURCE_DIR = Path(__file__).resolve().parent
BASE = Path(sys.executable).resolve().parent if FROZEN else RESOURCE_DIR
STATIC_DIR = RESOURCE_DIR / "static"
STORE = BASE / "storage"
CFG = BASE / "settings.json"
STORE.mkdir(parents=True, exist_ok=True)

ID_RE = re.compile(r"^\d{13}-[0-9a-f]{6}$")
MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GiB
MAX_RESTORE_TOTAL = 20 * 1024 * 1024 * 1024  # 20 GiB safety ceiling
APP_VERSION = "3.0.0"
LOG_DIR = BASE / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
logger_handler = RotatingFileHandler(LOG_DIR / "backup-utility.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
logger_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
app_logger = logging.getLogger("backup_utility")
app_logger.setLevel(logging.INFO)
if not app_logger.handlers:
    app_logger.addHandler(logger_handler)
app_logger.propagate = False

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")
app.logger.addHandler(logger_handler)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def get_settings() -> dict[str, Any]:
    defaults = {"max": 10, "author": "", "schedule": {"enabled": False, "frequency": "daily", "weekday": "mon", "time": "02:00", "paths": []}}
    try:
        raw = json.loads(CFG.read_text("utf-8"))
        if isinstance(raw, dict):
            defaults.update(raw)
    except (OSError, ValueError, TypeError):
        pass
    try:
        defaults["max"] = max(1, min(50, int(defaults.get("max", 10))))
    except (TypeError, ValueError):
        defaults["max"] = 10
    defaults["author"] = str(defaults.get("author", ""))[:60]
    schedule = defaults.get("schedule") if isinstance(defaults.get("schedule"), dict) else {}
    clean = {"enabled": bool(schedule.get("enabled", False)),
             "frequency": schedule.get("frequency", "daily") if schedule.get("frequency") in ("daily", "weekly") else "daily",
             "weekday": schedule.get("weekday", "mon") if schedule.get("weekday") in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") else "mon",
             "time": schedule.get("time", "02:00") if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(schedule.get("time", "02:00"))) else "02:00",
             "paths": [str(x)[:500] for x in schedule.get("paths", [])[:20] if isinstance(x, str)] if isinstance(schedule.get("paths", []), list) else []}
    defaults["schedule"] = clean
    return defaults


def meta_path(backup_id: str) -> Path:
    return STORE / f"{backup_id}.json"


def archive_path(backup_id: str) -> Path:
    return STORE / f"{backup_id}.zip"


def load_backup(backup_id: str) -> dict[str, Any]:
    if not ID_RE.fullmatch(backup_id):
        abort(404)
    path = meta_path(backup_id)
    archive = archive_path(backup_id)
    if not path.is_file() or not archive.is_file():
        abort(404)
    try:
        record = json.loads(path.read_text("utf-8"))
        if record.get("id") != backup_id:
            abort(404)
        return record
    except (OSError, ValueError, TypeError):
        abort(500, description="Zaxira metama’lumotini o‘qib bo‘lmadi")


def remove_backup(backup_id: str) -> None:
    meta_path(backup_id).unlink(missing_ok=True)
    archive_path(backup_id).unlink(missing_ok=True)


def all_backups() -> list[dict[str, Any]]:
    records = []
    for path in STORE.glob("*.json"):
        try:
            record = json.loads(path.read_text("utf-8"))
            bid = record.get("id", "")
            if ID_RE.fullmatch(bid) and archive_path(bid).is_file():
                records.append(record)
        except (OSError, ValueError, TypeError):
            continue
    return sorted(records, key=lambda item: int(item.get("date", 0)), reverse=True)


def safe_archive_name(value: str) -> str:
    # ZIP paths always use forward slashes; reject absolute paths and traversal.
    value = str(value or "").replace("\\", "/").strip()
    parts = [part for part in value.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." or "\x00" in part or ":" in part for part in parts) or value.startswith("/"):
        return ""
    if re.match(r"^[A-Za-z]:", value):
        return ""
    return "/".join(parts)


scheduler = BackgroundScheduler(daemon=True, timezone=datetime.now().astimezone().tzinfo)


def scheduled_backup() -> dict[str, Any]:
    """Create an archive from configured local paths; called by APScheduler."""
    config = get_settings()
    schedule = config["schedule"]
    if not schedule["enabled"]:
        return {"ok": False, "reason": "disabled"}
    roots: list[Path] = []
    for raw in schedule["paths"]:
        candidate = Path(raw).expanduser()
        if candidate.exists() and (candidate.is_file() or candidate.is_dir()):
            roots.append(candidate.resolve())
    if not roots:
        app.logger.warning("Scheduled backup skipped: no valid source paths")
        return {"ok": False, "reason": "no_valid_paths"}

    timestamp = int(time.time() * 1000)
    backup_id = f"{timestamp}-{uuid.uuid4().hex[:6]}"
    archive = archive_path(backup_id)
    file_count = original_size = 0
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zipped:
            for root in roots:
                candidates = [root] if root.is_file() else sorted(root.rglob("*"))
                for source in candidates:
                    if not source.is_file() or source.is_symlink():
                        continue
                    try:
                        # Never include the backup destination inside its own archive.
                        if source.resolve().is_relative_to(STORE.resolve()):
                            continue
                        relative = source.name if root.is_file() else f"{root.name}/{source.relative_to(root).as_posix()}"
                        safe_name = safe_archive_name(relative)
                        if not safe_name or safe_name in seen:
                            continue
                        seen.add(safe_name)
                        zipped.write(source, safe_name)
                        file_count += 1
                        original_size += source.stat().st_size
                    except (OSError, ValueError):
                        app.logger.warning("Scheduled backup skipped unreadable file: %s", source)
        if not file_count:
            remove_backup(backup_id)
            return {"ok": False, "reason": "empty_sources"}
        record = {"id": backup_id, "name": "Avtomatik zaxira " + datetime.now().strftime("%d.%m.%Y %H:%M"),
                  "date": timestamp, "size": archive.stat().st_size, "orig": original_size,
                  "count": file_count, "hash": sha256(archive), "source": "scheduled"}
        meta_path(backup_id).write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf-8")
        for old in all_backups()[config["max"]:]:
            remove_backup(old["id"])
        app.logger.info("Scheduled backup created: %s (%s files)", backup_id, file_count)
        return {"ok": True, "id": backup_id, "count": file_count}
    except Exception:
        remove_backup(backup_id)
        app.logger.exception("Scheduled backup failed")
        return {"ok": False, "reason": "backup_failed"}


def configure_schedule(schedule: dict[str, Any]) -> None:
    job = scheduler.get_job("automatic_backup") if scheduler.running else None
    if job:
        scheduler.remove_job("automatic_backup")
    if not schedule.get("enabled"):
        return
    trigger_args = {"hour": int(schedule["time"][:2]), "minute": int(schedule["time"][3:])}
    if schedule["frequency"] == "weekly":
        trigger_args["day_of_week"] = schedule["weekday"]
    scheduler.add_job(scheduled_backup, "cron", id="automatic_backup", replace_existing=True,
                      max_instances=1, coalesce=True, **trigger_args)


scheduler.start()
configure_schedule(get_settings()["schedule"])


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/health")
def health():
    return jsonify(ok=True, app="Backup Utility", version=APP_VERSION, storage_ready=STORE.is_dir())


@app.get("/api/settings")
def settings_get():
    return jsonify(get_settings())


@app.post("/api/settings")
def settings_set():
    data = request.get_json(silent=True) or {}
    try:
        maximum = max(1, min(50, int(data.get("max", 10))))
    except (TypeError, ValueError):
        return jsonify(error="Saqlanadigan zaxiralar soni 1–50 oralig‘ida bo‘lishi kerak"), 400
    current = get_settings()
    raw_schedule = data.get("schedule", current["schedule"])
    if not isinstance(raw_schedule, dict):
        return jsonify(error="Avtomatik backup sozlamalari noto‘g‘ri"), 400
    frequency = raw_schedule.get("frequency", "daily")
    weekday = raw_schedule.get("weekday", "mon")
    run_time = str(raw_schedule.get("time", "02:00"))
    paths = raw_schedule.get("paths", [])
    if frequency not in ("daily", "weekly") or weekday not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", run_time):
        return jsonify(error="Jadval va vaqt qiymatlarini tekshiring"), 400
    if not isinstance(paths, list) or len(paths) > 20 or any(not isinstance(x, str) or len(x) > 500 for x in paths):
        return jsonify(error="Ko‘pi bilan 20 ta manzil kiriting"), 400
    paths = [x.strip() for x in paths if x.strip()]
    if raw_schedule.get("enabled") and not paths:
        return jsonify(error="Avtomatik backup uchun kamida bitta fayl yoki papka manzili kerak"), 400
    invalid = [x for x in paths if not Path(x).expanduser().exists()]
    if raw_schedule.get("enabled") and invalid:
        return jsonify(error="Topilmagan manzil: " + invalid[0]), 400
    schedule = {"enabled": bool(raw_schedule.get("enabled")), "frequency": frequency, "weekday": weekday, "time": run_time, "paths": paths}
    config = {"max": maximum, "author": str(data.get("author", "")).strip()[:60], "schedule": schedule}
    temp = CFG.with_suffix(".tmp")
    temp.write_text(json.dumps(config, ensure_ascii=False, indent=2), "utf-8")
    temp.replace(CFG)
    configure_schedule(schedule)
    # Apply a reduced retention limit immediately.
    for old in all_backups()[maximum:]:
        remove_backup(old["id"])
    return jsonify(config)


@app.get("/api/backups")
def list_backups():
    return jsonify(all_backups())


@app.post("/api/backups")
def create_backup():
    uploaded = request.files.getlist("files")
    paths = request.form.getlist("paths")
    if not uploaded:
        return jsonify(error="Avval fayl yoki papka tanlang"), 400

    try:
        level = max(0, min(9, int(request.form.get("level", 6))))
    except (TypeError, ValueError):
        level = 6

    timestamp = int(time.time() * 1000)
    backup_id = f"{timestamp}-{uuid.uuid4().hex[:6]}"
    compression = zipfile.ZIP_DEFLATED if level else zipfile.ZIP_STORED
    file_count = 0
    original_size = 0
    seen: set[str] = set()

    try:
        with zipfile.ZipFile(
            archive_path(backup_id), "w", compression=compression,
            compresslevel=level if level else None, allowZip64=True
        ) as archive:
            for index, item in enumerate(uploaded):
                relative = paths[index] if index < len(paths) else item.filename
                safe_name = safe_archive_name(relative)
                if not safe_name or safe_name in seen:
                    continue
                seen.add(safe_name)
                with archive.open(safe_name, "w", force_zip64=True) as target:
                    shutil.copyfileobj(item.stream, target, 1024 * 1024)
                file_count += 1
            original_size = sum(entry.file_size for entry in archive.infolist())
    except Exception:
        remove_backup(backup_id)
        app.logger.exception("Backup creation failed")
        return jsonify(error="Arxiv yaratishda xatolik. Disk joyi va fayl ruxsatlarini tekshiring."), 500

    if not file_count:
        remove_backup(backup_id)
        return jsonify(error="Yaroqli fayllar topilmadi"), 400

    title = str(request.form.get("name", "")).strip()[:60]
    if not title:
        title = time.strftime("Zaxira %d.%m.%Y %H:%M")

    archive = archive_path(backup_id)
    record = {
        "id": backup_id,
        "name": title,
        "date": timestamp,
        "size": archive.stat().st_size,
        "orig": original_size,
        "count": file_count,
        "hash": sha256(archive),
    }
    meta_path(backup_id).write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf-8")

    for old in all_backups()[get_settings()["max"]:]:
        remove_backup(old["id"])
    app_logger.info("Backup created: %s (%s files)", backup_id, file_count)
    return jsonify(record), 201


@app.get("/api/backups/<backup_id>/download")
def download_backup(backup_id: str):
    record = load_backup(backup_id)
    filename = re.sub(r'[\\/:*?"<>|]', "_", record.get("name", "backup")) + ".zip"
    return send_file(archive_path(backup_id), as_attachment=True, download_name=filename)


@app.get("/api/backups/<backup_id>/files")
def list_backup_files(backup_id: str):
    load_backup(backup_id)
    try:
        with zipfile.ZipFile(archive_path(backup_id)) as archive:
            return jsonify([
                {"name": item.filename, "size": item.file_size}
                for item in archive.infolist() if not item.is_dir()
            ])
    except zipfile.BadZipFile:
        return jsonify(error="ZIP arxiv buzilgan"), 422


@app.get("/api/backups/<backup_id>/files/<path:filename>")
def download_one_file(backup_id: str, filename: str):
    load_backup(backup_id)
    safe_name = safe_archive_name(filename)
    if not safe_name:
        abort(404)
    try:
        with zipfile.ZipFile(archive_path(backup_id)) as archive:
            if safe_name not in archive.namelist():
                abort(404)
            data = archive.read(safe_name)
    except zipfile.BadZipFile:
        return jsonify(error="ZIP arxiv buzilgan"), 422
    return send_file(io.BytesIO(data), as_attachment=True, download_name=safe_name.split("/")[-1])


@app.post("/api/backups/<backup_id>/verify")
def verify_backup(backup_id: str):
    record = load_backup(backup_id)
    archive = archive_path(backup_id)
    hash_ok = sha256(archive) == record.get("hash")
    zip_ok = False
    if hash_ok:
        try:
            with zipfile.ZipFile(archive) as zipped:
                zip_ok = zipped.testzip() is None
        except (OSError, zipfile.BadZipFile):
            zip_ok = False
    return jsonify(ok=bool(hash_ok and zip_ok), hash_ok=hash_ok, archive_ok=zip_ok)


@app.delete("/api/backups/<backup_id>")
def delete_backup(backup_id: str):
    load_backup(backup_id)
    remove_backup(backup_id)
    app_logger.info("Backup deleted: %s", backup_id)
    return jsonify(ok=True)


@app.delete("/api/backups")
def delete_all_backups():
    for record in all_backups():
        remove_backup(record["id"])
    return jsonify(ok=True)




def available_drives() -> list[dict[str, str]]:
    """Return mounted writable-looking drive roots; actual write access is tested on copy."""
    found: list[dict[str, str]] = []
    if os.name == "nt":
        import string
        for letter in string.ascii_uppercase:
            root = Path(f"{letter}:/")
            if root.exists():
                try:
                    usage = shutil.disk_usage(root)
                    found.append({"path": str(root), "name": f"{letter}: disk", "free": str(usage.free)})
                except OSError:
                    continue
    else:
        candidates = [Path("/media"), Path("/mnt"), Path("/run/media"), Path("/Volumes")]
        seen = set()
        for parent in candidates:
            if parent.exists():
                for root in [parent, *parent.iterdir()]:
                    try:
                        resolved = root.resolve()
                        if resolved in seen or not root.is_dir():
                            continue
                        seen.add(resolved)
                        usage = shutil.disk_usage(root)
                        found.append({"path": str(resolved), "name": root.name or str(root), "free": str(usage.free)})
                    except OSError:
                        continue
    return found


def contained_path(root: Path, relative: str) -> Path:
    safe = safe_archive_name(relative)
    if not safe:
        raise ValueError("Arxiv ichidagi fayl yo‘li xavfsiz emas")
    target = root.joinpath(*safe.split("/"))
    resolved_root = root.resolve()
    resolved_parent = target.parent.resolve()
    if resolved_parent != resolved_root and resolved_root not in resolved_parent.parents:
        raise ValueError("Tiklash manzili ruxsat etilgan papkadan tashqariga chiqadi")
    return target


def unique_restore_target(target: Path) -> Path:
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    index = 1
    while True:
        candidate = target.with_name(f"{stem} (restored {index}){suffix}")
        if not candidate.exists():
            return candidate
        index += 1


@app.get("/api/drives")
def drives_get():
    return jsonify(available_drives())


@app.post("/api/backups/<backup_id>/restore")
def restore_backup(backup_id: str):
    record = load_backup(backup_id)
    data = request.get_json(silent=True) or {}
    destination_raw = str(data.get("destination", "")).strip()
    selected = data.get("files")
    conflict = data.get("conflict", "rename")
    if not destination_raw:
        return jsonify(error="Tiklash uchun papka manzilini kiriting"), 400
    if conflict not in ("rename", "skip", "overwrite"):
        return jsonify(error="Noma’lum fayl to‘qnashuvi siyosati"), 400
    if selected is not None and (not isinstance(selected, list) or len(selected) > 10000):
        return jsonify(error="Tanlangan fayllar ro‘yxati noto‘g‘ri"), 400

    destination = Path(destination_raw).expanduser()
    try:
        destination.mkdir(parents=True, exist_ok=True)
        destination = destination.resolve()
        if not destination.is_dir():
            return jsonify(error="Tiklash manzili papka emas"), 400
    except OSError as exc:
        return jsonify(error=f"Tiklash papkasini yaratib bo‘lmadi: {exc}"), 400

    wanted = set(selected) if selected is not None else None
    restored, skipped, total = [], [], 0
    try:
        with zipfile.ZipFile(archive_path(backup_id), "r") as zipped:
            bad = zipped.testzip()
            if bad:
                return jsonify(error=f"Arxiv buzilgan: {bad}"), 422
            entries = [item for item in zipped.infolist() if not item.is_dir()]
            if wanted is not None:
                missing = wanted - {item.filename for item in entries}
                if missing:
                    return jsonify(error="Arxivda topilmagan fayl: " + next(iter(missing))), 400
                entries = [item for item in entries if item.filename in wanted]
            total = sum(item.file_size for item in entries)
            if total > MAX_RESTORE_TOTAL:
                return jsonify(error="Tiklanadigan ma’lumot 20 GB xavfsizlik limitidan oshdi"), 413
            for item in entries:
                # Reject Unix symlink entries; never recreate links from an untrusted archive.
                mode = (item.external_attr >> 16) & 0xFFFF
                if (mode & 0o170000) == 0o120000:
                    skipped.append({"name": item.filename, "reason": "symlink"})
                    continue
                target = contained_path(destination, item.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    if conflict == "skip":
                        skipped.append({"name": item.filename, "reason": "exists"})
                        continue
                    if conflict == "rename":
                        target = unique_restore_target(target)
                # Write to a temporary sibling then atomically replace destination.
                fd, temp_name = tempfile.mkstemp(prefix=".backup-restore-", dir=str(target.parent))
                os.close(fd)
                temp = Path(temp_name)
                try:
                    with zipped.open(item, "r") as source, temp.open("wb") as output:
                        shutil.copyfileobj(source, output, 1024 * 1024)
                    if target.exists() and conflict == "overwrite":
                        target.unlink()
                    temp.replace(target)
                    restored.append({"name": item.filename, "path": str(target), "size": item.file_size})
                finally:
                    temp.unlink(missing_ok=True)
        app_logger.info("Restore completed: backup=%s restored=%s skipped=%s destination=%s", backup_id, len(restored), len(skipped), destination)
        return jsonify(ok=True, restored=restored, skipped=skipped, destination=str(destination))
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        app_logger.exception("Restore failed for %s", backup_id)
        return jsonify(error=f"Tiklash bajarilmadi: {exc}"), 500


@app.post("/api/backups/<backup_id>/copy-external")
def copy_backup_external(backup_id: str):
    load_backup(backup_id)
    data = request.get_json(silent=True) or {}
    destination_raw = str(data.get("destination", "")).strip()
    allowed = {item["path"] for item in available_drives()}
    if destination_raw not in allowed:
        return jsonify(error="Tanlangan tashqi disk aniqlanmadi. Diskni qayta ulang va ro‘yxatni yangilang."), 400
    root = Path(destination_raw)
    target_dir = root / "BackupUtility"
    target_dir.mkdir(parents=True, exist_ok=True)
    source = archive_path(backup_id)
    target = target_dir / source.name
    try:
        shutil.copy2(source, target)
        if sha256(source) != sha256(target):
            target.unlink(missing_ok=True)
            return jsonify(error="Tashqi diskka nusxalashda SHA-256 tekshiruvi muvaffaqiyatsiz"), 500
        meta_source = meta_path(backup_id)
        if meta_source.exists():
            shutil.copy2(meta_source, target_dir / meta_source.name)
        app_logger.info("External copy completed: backup=%s destination=%s", backup_id, target)
        return jsonify(ok=True, path=str(target), verified=True)
    except OSError as exc:
        app_logger.exception("External copy failed: %s", backup_id)
        return jsonify(error=f"Tashqi diskka yozib bo‘lmadi: {exc}"), 500


@app.get("/api/monitoring")
def monitoring_get():
    backups = all_backups()
    try:
        usage = shutil.disk_usage(STORE)
        disk = {"total": usage.total, "used": usage.used, "free": usage.free}
    except OSError:
        disk = {"total": 0, "used": 0, "free": 0}
    log_path = LOG_DIR / "backup-utility.log"
    recent_logs = []
    if log_path.exists():
        try:
            recent_logs = log_path.read_text("utf-8", errors="replace").splitlines()[-20:][::-1]
        except OSError:
            pass
    return jsonify({
        "version": APP_VERSION,
        "backup_count": len(backups),
        "archive_bytes": sum(int(x.get("size", 0)) for x in backups),
        "original_bytes": sum(int(x.get("orig", 0)) for x in backups),
        "last_backup": backups[0].get("date") if backups else None,
        "storage": str(STORE),
        "disk": disk,
        "external_drives": available_drives(),
        "scheduler_running": scheduler.running,
        "schedule": get_settings()["schedule"],
        "recent_logs": recent_logs,
    })


@app.errorhandler(413)
def payload_too_large(_error):
    return jsonify(error="Yuklanayotgan ma’lumot 1 GB limitdan oshdi"), 413


@app.errorhandler(404)
def not_found(_error):
    return jsonify(error="So‘ralgan manzil yoki zaxira topilmadi"), 404


@app.errorhandler(500)
def internal_error(error):
    description = getattr(error, "description", "Ichki server xatoligi")
    return jsonify(error=description), 500


if __name__ == "__main__":
    print(f"\nBackup Utility v{APP_VERSION}")
    print("Brauzerda oching: http://127.0.0.1:5000")
    print(f"Ma’lumotlar papkasi: {BASE}")
    print("To‘xtatish: Ctrl + C\n")
    serve(app, host="127.0.0.1", port=5000, threads=8)
