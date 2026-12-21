"""Реконструкция действий в стенде СЛЕД по переданным источникам."""
from collections import defaultdict
import re

NAMES = {"item.viewed": "Просмотр товара", "order.created": "Создание заказа",
         "order.accepted": "Принятие заказа"}
ROUTES = {
    "GET": (r"/api/items/([0-9]+)", "item.viewed", "200"),
    "POST": (r"/api/orders", "order.created", "201"),
    "PATCH": (r"/api/orders/([0-9]+)", "order.accepted", "200"),
}
UNKNOWN = "Не установлен"


def endpoint(req):
    spec = ROUTES.get(req["method"])
    if spec:
        match = re.fullmatch(spec[0], req["path"])
        if match:
            target = str(int(match[1])) if match.lastindex else ""
            return spec[1], target, spec[2]
    return "", "", ""


def unique_index(records, key):
    result = {}
    for record in records:
        value = record[key]
        if not value or value in result:
            raise ValueError(f"Пустой или повторяющийся ключ {key}: {value!r}. Проверьте источник.")
        result[value] = record
    return result


def reconstruct(raw):
    # Одинаковые значения из sqlite3.Row и CSV получают одинаковое представление.
    data = {name: [{k: "" if v is None else str(v) for k, v in r.items()} for r in rows]
            for name, rows in raw.items()}
    http = unique_index(data.get("http_log", []), "requestId")
    app = unique_index(data.get("app_log", []), "requestId")
    orders = unique_index(data.get("orders", []), "id")
    findings, actions = [], []
    by_order = defaultdict(list)

    def flag(kind, oid, key, message):
        findings.append((kind, oid, key, message))

    for name in ("http_log", "app_log", "orders"):
        if name not in data:
            flag("Источник отсутствует", "", "", name + ".csv отсутствует в комплекте.")

    for key in dict.fromkeys([*http, *app]):
        req, event = http.get(key), app.get(key)
        inferred, target, expected = endpoint(req) if req else ("", "", "")
        code = req["code"] if req else ""
        at = (req or event)["at"]
        trace = f'{req["method"]} {req["path"]} → {code}' if req else ""
        oid = target if inferred == "order.accepted" else ""
        product = target if inferred == "item.viewed" else ""
        actor = UNKNOWN
        kind = ""
        evidence = "http_log" if req else "app_log"
        label = "Прочий HTTP-запрос"

        if event:
            mismatch = req and (inferred != event["type"] or code != expected
                                or (oid and oid != event["orderId"])
                                or (product and product != event["productId"]))
            if mismatch:
                label = "Противоречивые записи"
                evidence = "http_log и app_log расходятся"
                flag("Противоречие", oid, key,
                     f'{trace}; app_log: {event["type"]}, заказ {event["orderId"] or "—"}, товар {event["productId"]}. Атрибуция приостановлена.')
                oid, product = "", ""
            else:
                kind = event["type"]
                label = NAMES.get(kind, kind)
                oid, product = event["orderId"], event["productId"]
                actor = event["actor"] or UNKNOWN
                evidence = "app_log.actor" + (" + http_log по requestId" if req else "")
                if not req and "http_log" in data:
                    flag("Пробел", oid, key, "Событие приложения без соответствующей HTTP-записи.")
        elif inferred == "order.accepted" and code == "409":
            label = "Повторная попытка принятия"
            flag("Отклонённый повтор", oid, key, trace + ". По правилам API заказ уже был принят.")
        elif code.startswith(("4", "5")):
            label = "Неудачный запрос"
            flag("HTTP-ошибка", oid, key, trace + ". Действие не подтверждено.")
        elif inferred and code == expected:
            kind, label = inferred, NAMES[inferred] + " (вывод по HTTP)"
            if "app_log" in data:
                flag("Пробел", oid, key, "Успешная операция без события приложения. Исполнитель неизвестен.")
        elif inferred == "order.created" and code == "200":
            label = "Повтор оформления (возврат существующего заказа)"
        entry = dict(at=at, kind=kind, label=label, order=oid, product=product,
                     actor=actor, evidence=evidence, trace=trace, key=key)
        actions.append(entry)
        if oid:
            by_order[oid].append(entry)
            if kind and oid not in orders and "orders" in data:
                flag("Пробел", oid, key, "У события есть номер заказа, но строка orders отсутствует.")
            if kind and oid in orders and product and product != orders[oid]["productId"]:
                flag("Противоречие", oid, key, "Товары в app_log и orders различаются.")

    deliveries = unique_index(data.get("delivery_messages", []), "orderId")
    summaries = []
    for oid in dict.fromkeys([*orders, *by_order, *deliveries]):
        order = orders.get(oid, {})
        chain = by_order[oid]
        created = [a for a in chain if a["kind"] == "order.created"]
        accepted = [a for a in chain if a["kind"] == "order.accepted"]
        for seq, title in ((created, "создания"), (accepted, "принятия")):
            if len(seq) > 1:
                flag("Противоречие", oid, ", ".join(x["key"] for x in seq),
                     "Несколько подтверждений " + title + " одного заказа.")
        if order and not created:
            flag("Пробел", oid, "", "Есть строка orders, но создание не связано с конкретным запросом.")
        if order.get("status") == "Принят" and not accepted:
            flag("Пробел", oid, "", "Итоговый статус «Принят» без связанной операции принятия.")
        if order.get("status") == "Создан" and accepted:
            flag("Противоречие", oid, accepted[0]["key"], "Есть успешное принятие, но статус заказа «Создан».")
        if created and accepted and min(a["at"] for a in accepted) < min(a["at"] for a in created):
            flag("Порядок событий", oid, accepted[0]["key"], "Принятие датировано раньше создания.")
        buyer = order.get("buyer") or UNKNOWN
        if created and buyer != UNKNOWN and any(a["actor"] not in (buyer, UNKNOWN) for a in created):
            flag("Противоречие", oid, created[0]["key"], "Участник создания расходится с покупателем в orders.")
        delivery = deliveries.get(oid)
        if delivery and not any(a["key"] == delivery["requestId"] for a in accepted):
            flag("Связь доставки", oid, delivery["requestId"], "Автоответ чата не связан с подтверждением принятия.")
        # Просмотры товара не привязываются к заказам по соседству во времени.
        accept_actor = UNKNOWN if order.get("status") == "Принят" or accepted else "Нет принятия в записях"
        if len(accepted) == 1:
            accept_actor = accepted[0]["actor"]
        sequence = " → ".join(a["label"] for a in sorted(chain, key=lambda a: a["at"]))
        summaries.append((oid, order.get("status"), buyer,
                          created[0]["actor"] if len(created) == 1 else UNKNOWN,
                          accept_actor,
                          delivery["at"] if delivery else None,
                          sequence))
    return sorted(actions, key=lambda a: a["at"]), summaries, findings


def analysis_section(data, table):
    actions, orders, findings = reconstruct(data)
    sections = ['<section id="analysis"><h2>Автоматический анализ</h2>',
                '<p>Время в UTC. Участник операции взят из app_log.actor. Покупатель в строке заказа указан отдельно. '
                'Идентификаторы относятся к учебным ролям. Равные отметки времени не определяют взаимный порядок событий.</p>',
                '<h3>История по заказам</h3>',
                table(("Заказ","Статус в orders","Покупатель (orders)","Кто оформил","Кто принял","Автоответ доставки (UTC)","Последовательность по записям"),
                      orders),
                f'<h3>Сигналы для проверки · {len(findings)}</h3>']
    if findings:
        sections.append(table(("Тип", "Заказ", "requestId", "Основание"), findings))
    else:
        sections.append("<p>По доступным источникам правила не выявили расхождений.</p>")
    sections += ["<h3>Последовательность операций</h3>", table(
        ("Время","Реконструкция","Заказ","Товар","Участник запроса","HTTP","Основание","requestId"),
        ((a["at"],a["label"],a["order"],a["product"],a["actor"],a["trace"],a["evidence"],a["key"]) for a in actions)), "</section>"]
    return "".join(sections)


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from zipfile import BadZipFile, ZipFile
    from io import BytesIO
    import sys
    from offline import read_sources, render, replace_bytes

    parser = argparse.ArgumentParser(description="Анализ журналов СЛЕД без сервера и базы.")
    parser.add_argument("source", nargs="?", type=Path,
                        default=Path(__file__).resolve().parent / "archive" / "traces",
                        help="Папка CSV или analyst-*.zip")
    source = parser.parse_args().source
    try:
        if source.is_file():
            with ZipFile(source) as bundle:
                data = read_sources(bundle.namelist(), lambda name: BytesIO(bundle.read(name)))
            target = source.with_suffix(".analysis.html")
        else:
            data = read_sources([p.name for p in source.iterdir()], lambda name: (source/name).open("rb"))
            target = source / "analysis.html"
        replace_bytes(target, render(data).encode("utf-8"))
        print("Отчёт:", target.resolve())
    except (OSError, ValueError, BadZipFile) as exc:
        sys.exit(str(exc))
