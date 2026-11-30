#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Знімок усієї стрічки Freelancehunt і короткий дайджест по ніші.

На відміну від `freelance_monitor.py`, цей скрипт:
  - не фільтрує за ключовими словами й не пише нічого в `state/` (без дедуплікації),
  - зберігає всі картки сторінки у CSV, щоб можна було перевірити будь-яке число,
  - рахує релевантність за тегами (сильна ознака) і словами в описі (слабка),
    а не за одним ключовим словом — інакше «бот» ловить «робота», а «api» — «капітал».

Запуск (мережа потрібна, urllib -> 403 у Freelancehunt, тому є curl-фолбек):

    python tools/market_digest.py --pages 8 --csv out/fh_all.csv
    python tools/market_digest.py --source freelance --pages 6

Друкує: скільки карток, розподіл за ставками, скільки релевантних і які саме
(найменше ставок — першими, бо це єдині, на які має сенс ставити).
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from freelance_monitor import (  # noqa: E402
    NetworkError,
    build_url,
    fetch_page,
    parse_fh_orders,
    parse_orders,
)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Тег — сильна ознака (2 бали), слово в описі — слабка (1 бал). Поріг: 3.
TAGS = (
    "парсинг", "бот", "автоматизація", "інтеграція", "python", "api",
    "веб-програмування", "c#", "ai та маш", "адміністрування систем",
)
WORDS = (
    "python", "парс", "скрипт", "бот", "автоматиз", "інтеграц", "api",
    "excel", "таблиц", "csv", "вигруз", "выгруз", "google sheets", "1с", "bas",
)

COLUMNS = [
    "id", "site", "title", "budget_raw", "budget", "tags", "age_label",
    "age_hours", "published_at", "proposals", "hot", "score", "url", "description",
]

# Картки лише з цих тегів — це не розробка, а продажі/дзвінки/партнерство.
NOISE_TAGS = ("робота з клієнтами", "продажі та генерація лідів", "управління клієнтами та crm")


def relevance(order: dict) -> int:
    tag_list = [tag.lower() for tag in (order.get("tags") or [])]
    tags_text = " ".join(tag_list)
    if tag_list and all(tag in NOISE_TAGS for tag in tag_list):
        return 0
    score = 0
    if any(tag in tags_text for tag in TAGS):
        score += 2
    body = (order.get("title", "") + " " + order.get("description", "")).lower()
    if any(word in body for word in WORDS):
        score += 1
    return score


def money(value) -> str:
    return f"{int(value):,}".replace(",", " ") if value else "—"


def when(order: dict) -> str:
    if order.get("age_hours") is not None:
        hours = order["age_hours"]
        return f"{hours:.1f} год тому" if hours < 48 else f"{hours / 24:.0f} дн. тому"
    return str(order.get("age_label") or "—")


def collect(source: str, pages: int, user_agent: str) -> list[dict]:
    orders: dict[str, dict] = {}
    for page in range(1, pages + 1):
        url = build_url(page, source)
        try:
            page_html = fetch_page(url, user_agent)
        except (NetworkError, OSError) as exc:
            if not orders:
                raise
            print(f"[!] сторінка {page}: {exc}", file=sys.stderr)
            break
        parsed = parse_fh_orders(page_html) if source == "freelancehunt" else parse_orders(page_html)
        if not parsed:
            break
        for order in parsed:
            orders.setdefault(str(order["id"]), order)
    return list(orders.values())


def write_snapshot(orders: list[dict], path: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter=";", extrasaction="ignore")
        writer.writeheader()
        for order in orders:
            row = dict(order)
            row["tags"] = ", ".join(order.get("tags") or [])
            row["score"] = relevance(order)
            writer.writerow(row)


def digest(orders: list[dict], limit: int) -> None:
    total = len(orders)
    bids_known = [o for o in orders if o.get("proposals") is not None]
    fresh = [o for o in bids_known if (o["proposals"] or 0) < 10]
    relevant = [o for o in orders if relevance(o) >= 3]
    relevant.sort(key=lambda o: (o.get("proposals") if o.get("proposals") is not None else 9999))

    print(f"Карток у знімку: {total} · з відомою кількістю ставок: {len(bids_known)}")
    print(f"Менше 10 ставок: {len(fresh)} · релевантних (теги+опис): {len(relevant)}")
    print(f"Медіана ставок: {sorted(o['proposals'] for o in bids_known)[len(bids_known) // 2] if bids_known else '—'}")
    print()

    if not relevant:
        print("Релевантних замовлень у стрічці немає.")
        return

    print(f"{'ставок':>6} | {'бюджет':>9} | {'опубл.':<16} | замовлення")
    print("-" * 100)
    for order in relevant[:limit]:
        bids = order.get("proposals")
        print(
            f"{(bids if bids is not None else '—'):>6} | "
            f"{money(order.get('budget')):>9} | "
            f"{when(order):<16} | "
            f"{order.get('title', '')[:60]}"
        )
        print(f"{'':6} | {'':9} | {'':16} | {order.get('url', '')}")
        tags = ", ".join(order.get("tags") or [])
        if tags:
            print(f"{'':6} | {'':9} | {'':16} | теги: {tags[:70]}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Знімок стрічки замовлень і дайджест по ніші")
    parser.add_argument("--source", choices=["freelance", "freelancehunt"], default="freelancehunt")
    parser.add_argument("--pages", type=int, default=8, help="скільки сторінок стрічки читати")
    parser.add_argument("--csv", default="out/market_snapshot.csv", help="куди зберегти повний знімок")
    parser.add_argument("--limit", type=int, default=15, help="скільки релевантних показати")
    parser.add_argument("--user-agent", default=os.environ.get("MONITOR_UA", DEFAULT_UA))
    args = parser.parse_args()

    started = datetime.now()
    try:
        orders = collect(args.source, args.pages, args.user_agent)
    except (NetworkError, OSError) as exc:
        print(f"[x] мережа: {exc}", file=sys.stderr)
        return 2
    if not orders:
        print("[x] сторінки відкрились, але карток не знайдено — змінилась верстка?", file=sys.stderr)
        return 1

    write_snapshot(orders, args.csv)
    print(f"Знімок: {args.csv} · {args.source} · {args.pages} стор. · {started:%d.%m.%Y %H:%M}")
    digest(orders, args.limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
