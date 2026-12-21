"""Автономные источники и отчёт СЛЕД. Используется только стандартная библиотека."""
import csv
import io
import os
import sqlite3
import sys
from contextlib import closing
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from analyze import analysis_section
from history import archive_lock, archive_path, checkpoint

# Общий формат для чтения, записи и автономного просмотра трёх источников.
FIELDS = {
    "http_log": ("at", "requestId", "method", "path", "code"),
    "app_log": ("at", "requestId", "type", "actor", "productId", "orderId"),
    "orders": ("id", "productId", "buyer", "status", "created", "updated"),
}
ROOT = Path(__file__).resolve().parent


def snapshot(conn):
    conn.row_factory = sqlite3.Row
    return {
        table: [dict(row) for row in conn.execute(
            f"SELECT {', '.join(fields)} FROM {table} ORDER BY id")]
        for table, fields in FIELDS.items()
    }


def csv_data(name, records):
    stream = io.StringIO(newline="")
    fields = DELIVERY_FIELDS if name == "delivery_messages" else FIELDS[name]
    writer = csv.DictWriter(stream, fields, delimiter=";")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode("utf-8-sig")


def table(headers, rows):
    def fmt(value):
        return escape(str(value)) if value is not None and value != "" else "—"
    headings = "".join(f'<th scope="col">{fmt(col)}</th>' for col in headers)
    lines = ["<tr>" + "".join(f"<td>{fmt(v)}</td>" for v in values) + "</tr>" for values in rows]
    if not lines:
        lines.append(f'<tr><td colspan="{len(headers)}">Записей пока нет.</td></tr>')
    return f'<div class="scroll"><table><thead><tr>{headings}</tr></thead><tbody>{"".join(lines)}</tbody></table></div>'


DELIVERY_FIELDS = ("orderId", "at", "coordinates", "requestId")


def render(data, blind=False):
    title = "Материалы аналитика" if blind else "История действий"
    sections = [] if blind else [analysis_section(data, table)]
    for name, label in (("http_log", "HTTP-журнал"), ("app_log", "Журнал приложения"),
                        ("orders", "Состояние заказов")):
        if name not in data:
            continue
        rows = data[name]
        sections.append(f"<h2>{label} · {len(rows)}</h2>" +
                        table(FIELDS[name], ([r[k] for k in FIELDS[name]] for r in rows)))
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · СЛЕД</title>
<style>*{{box-sizing:border-box}}body{{margin:0;background:#fafbf9;color:#17382e;font:16px/1.55 system-ui,sans-serif}}
header{{background:#123c32;color:white;padding:2rem 4vw}}h1{{margin:0;font-size:clamp(2rem,5vw,3rem)}}
header span{{color:#ffae75}}main{{padding:.8rem 4vw 3rem}}h2{{margin:1.8rem 0 .6rem}}p{{margin:.4em 0 1em}}
.scroll{{overflow:auto}}table{{width:100%;border-collapse:collapse;background:white}}td,th{{padding:.65rem;text-align:left;border-bottom:1px solid #d5dfd7;white-space:nowrap}}
th{{background:#e8f0e8}}@media print{{body{{font-size:10px}}main,header{{padding:6px}}td,th{{white-space:normal;overflow-wrap:anywhere;padding:3px}}}}
</style><header><span>СЛЕД</span><h1>{title}</h1></header><main>
<p>Снимок данных стенда. Все отметки времени в UTC.</p>{''.join(sections)}</main></html>"""


def replace_bytes(path, content):
    if path.is_file() and path.read_bytes() == content:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def sync(database):
    database = database.resolve()
    if not database.is_file():
        raise FileNotFoundError(f"Файл базы отсутствует: {database}")
    archive = archive_path(database)
    copies = archive / "checkpoints"
    copies.mkdir(parents=True, exist_ok=True)
    with archive_lock(archive), closing(sqlite3.connect(
            database.as_uri() + "?mode=ro", uri=True, timeout=15)) as conn:
        conn.execute("BEGIN")
        checkpoint(conn, copies)
        data = snapshot(conn)
        outputs = {name + ".csv": csv_data(name, rows) for name, rows in data.items()}
        data["delivery_messages"] = [dict(row) for row in conn.execute(
            "SELECT orderId,at,coordinates,requestId FROM delivery_messages ORDER BY orderId")]
        outputs["delivery_messages.csv"] = csv_data("delivery_messages", data["delivery_messages"])
        outputs["report.html"] = render(data).encode("utf-8")
        # Прежний путь остаётся доступен пользователям версии SLED-offline.
        for folder in (archive / "traces", database.parent / "traces"):
            folder.mkdir(exist_ok=True)
            for name, content in outputs.items():
                replace_bytes(folder / name, content)
    return archive / "traces" / "report.html"


def read_sources(names, open_binary):
    data = {}
    for name, fields in {**FIELDS, "delivery_messages": DELIVERY_FIELDS}.items():
        filename = name + ".csv"
        if filename not in names:
            continue
        if names.count(filename) != 1:
            raise ValueError(f"Повторяющийся источник {filename}")
        with io.TextIOWrapper(open_binary(filename), encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter=";")
            if not set(fields).issubset(reader.fieldnames or []):
                raise ValueError(f"Проверьте заголовки {filename}")
            rows = []
            for row in reader:
                if any(row[field] is None for field in fields):
                    raise ValueError(f"Неполная строка {reader.line_num} в {filename}")
                rows.append({k: row[k] for k in fields})
            data[name] = rows
    if not data:
        raise ValueError("В комплекте нет CSV стенда.")
    return data


def from_csv(folder):
    data = read_sources([p.name for p in folder.iterdir()], lambda name: (folder/name).open("rb"))
    target = folder / "report.html"
    replace_bytes(target, render(data).encode("utf-8"))
    return target


if __name__ == "__main__":
    try:
        if len(sys.argv) == 1:
            result = sync(ROOT / "data" / "sled.sqlite3")
        elif len(sys.argv) == 2:
            result = from_csv(Path(sys.argv[1]))
        else:
            sys.exit('Запуск: python offline.py [папка_с_CSV]')
        print(result)
    except (OSError, sqlite3.Error, ValueError) as error:
        sys.exit(str(error))
