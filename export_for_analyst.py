"""Материалы слепого опыта с одним принятым заказом."""
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from offline import csv_data, render, snapshot


def export(root):
    database = (root / "data" / "sled.sqlite3").resolve()
    if not database.is_file():
        raise ValueError("Поместите скрипт рядом с server.py и проведите прогон.")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        data = snapshot(conn)
    kept = [r for r in data["app_log"] if r["type"] != "order.accepted"]
    count = len(data["app_log"]) - len(kept)
    if count != 1:
        raise ValueError(f"В этом сценарии нужен один принятый заказ. Событий order.accepted: {count}.")
    data["app_log"] = kept
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = root / f"analyst-{stamp}-{uuid4().hex[:6]}.zip"
    try:
        with ZipFile(archive, "x", ZIP_DEFLATED) as out:
            for name, rows in data.items():
                out.writestr(name + ".csv", csv_data(name, rows))
            out.writestr("materials.html", render(data, blind=True))
    except FileExistsError:
        raise
    except OSError:
        archive.unlink(missing_ok=True)
        raise
    return archive


if __name__ == "__main__":
    try:
        print("Архив для аналитика:", export(Path(__file__).resolve().parent))
    except (OSError, sqlite3.Error, ValueError) as error:
        sys.exit(str(error))
