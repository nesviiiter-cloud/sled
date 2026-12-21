"""Полные, отдельные от рабочей БД контрольные копии учебного стенда."""
import hashlib
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp

NAME = re.compile(r"(\d{12})-([a-f0-9]{64})\.sqlite3")


def archive_path(database):
    # В обычном запуске: проект/data/sled.sqlite3 -> проект/archive.
    parent = database.resolve().parent
    return (parent.parent if parent.name == "data" else parent) / "archive"


@contextmanager
def archive_lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    # Межпроцессная блокировка автоматически освобождается при завершении процесса.
    with closing(sqlite3.connect(folder / ".lock", timeout=30)) as guard:
        guard.execute("BEGIN IMMEDIATE")
        yield


def latest(folder):
    files = (p for p in folder.glob("*.sqlite3") if NAME.fullmatch(p.name))
    return max(files, key=lambda p: p.name, default=None)


def fingerprint(connection):
    result = hashlib.sha256()
    for statement in connection.iterdump():
        result.update(statement.encode("utf-8"))
        result.update(b"\n")
    return result.hexdigest()


def copy_snapshot(source, target, digest):
    with NamedTemporaryFile(dir=target.parent, delete=False) as file:
        temp = Path(file.name)
    try:
        with closing(sqlite3.connect(temp)) as dest:
            source.backup(dest)
            dest.execute("PRAGMA journal_mode=DELETE")
            if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or fingerprint(dest) != digest:
                raise ValueError("Контрольная копия не прошла проверку целостности.")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def checkpoint(source, folder):
    # Вызывается под archive_lock и при фиксированном снимке source.
    digest = fingerprint(source)
    previous = latest(folder)
    if previous and NAME.fullmatch(previous.name).group(2) == digest:
        return previous
    sequence = int(previous.name[:12]) + 1 if previous else 1
    target = folder / f"{sequence:012d}-{digest}.sqlite3"
    copy_snapshot(source, target, digest)
    return target


def restore_missing(database, folder):
    # Инициализация под archive_lock. Возвращаем рабочую БД только при её отсутствии.
    if database.exists():
        return
    sidecars = [p for suffix in ("-wal", "-shm", "-journal")
                if (p := Path(str(database) + suffix)).exists()]
    previous = latest(folder / "checkpoints")
    if sidecars and not previous:
        raise RuntimeError("Сохранились служебные файлы SQLite, но нет полной контрольной копии. "
                           "Верните исходный файл базы перед запуском.")
    if previous:
        if sidecars:
            # Оставшиеся файлы прежней БД сохраняются отдельно для исследования.
            quarantine = Path(mkdtemp(prefix="sqlite-sidecars-", dir=folder))
            for sidecar in sidecars:
                sidecar.rename(quarantine / sidecar.name)
        with closing(sqlite3.connect(previous.as_uri() + "?mode=ro&immutable=1", uri=True)) as src:
            copy_snapshot(src, database, NAME.fullmatch(previous.name).group(2))
        print("Рабочая база восстановлена из", previous.name, flush=True)
    elif any((directory / name).exists() for directory in (database.parent / "traces", folder / "traces")
             for name in ("report.html", "orders.csv", "app_log.csv", "http_log.csv")):
        raise RuntimeError("Есть прежние отчёты, но нет полной контрольной копии. "
                           "Сохраните эти файлы и верните прежнюю sled.sqlite3 для полного восстановления.")
