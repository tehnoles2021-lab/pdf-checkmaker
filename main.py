#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
pdf-checkmaker — CLI-скрипт для генерации PDF-чеков.

Пайплайн: CSV/JSON-файл из /data + HTML-шаблон с плейсхолдерами
из /templates  ->  {{ ... }} подставляются  ->  WeasyPrint рендерит
PDF в /output и сразу открывает его системной программой.

Запуск:
    python main.py              # интерактивное меню (список -> выбор -> PDF)
    python main.py --auto       # без вопросов: первый файл, первый шаблон, первая строка

Шаблон заполняется по Jinja2: {{ product }}, {{ price }}, {{ qty }} и т.д.
Каждая колонка CSV/JSON становится переменной шаблона.
Скрипт дополнительно передаёт в шаблон: check_no (номер строки) и date (сегодня).
"""

import argparse
import csv
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
TEMPLATES_DIR = BASE_DIR / "templates"
OUTPUT_DIR = BASE_DIR / "output"


# ---------------------------------------------------------------------------
# Пути-заготовки: создаем директории, если их нет
# ---------------------------------------------------------------------------
def init():
    for d in (DATA_DIR, TEMPLATES_DIR, OUTPUT_DIR):
        d.mkdir(exist_ok=True)


# ---------------------------------------------------------------------------
# WeasyPrint: на Windows движку нужны GTK-библиотеки в PATH.
# Установщик GTK3 Runtime обычно добавляет их сам, но подстрахуемся.
# ---------------------------------------------------------------------------
GTK_CANDIDATES = [
    r"C:\Program Files\GTK3-Runtime Win64\bin",
    r"C:\Program Files (x86)\GTK3-Runtime Win64\bin",
]


def import_weasyprint():
    try:
        from weasyprint import HTML  # noqa: F401
        return HTML
    except OSError:
        # Pango не найден: пробуем добавить известные пути GTK в PATH
        for p in GTK_CANDIDATES:
            if os.path.isdir(p) and p not in os.environ.get("PATH", ""):
                os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
        from weasyprint import HTML
        return HTML


# ---------------------------------------------------------------------------
# Список файлов данных и шаблонов
# ---------------------------------------------------------------------------
def get_csv_json_files(directory=DATA_DIR):
    files = sorted(list(directory.glob("*.csv")) + list(directory.glob("*.json")))
    return files


def get_templates(directory=TEMPLATES_DIR):
    return sorted(directory.glob("*.html"))


def pick(files, prompt, auto=False):
    """Показывает нумерованный список и просит выбрать файл."""
    if not files:
        raise FileNotFoundError(
            f"В папке {files[0].parent if files else directory_name(prompt)} пусто — "
            "положите файлы данных в /data и шаблоны в /templates."
        )
    if len(files) == 1 or auto:
        print(f"Автоматически выбран: {files[0].name}")
        return files[0]
    print(prompt)
    for i, f in enumerate(files, 1):
        print(f"  {i}. {f.name}")
    while True:
        choice = input(f"Введите номер (1-{len(files)}): ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(files):
            return files[int(choice) - 1]
        print("Неверный ввод, попробуйте ещё раз.")


def directory_name(prompt):
    return "/data" if "данных" in prompt else "/templates"


# ---------------------------------------------------------------------------
# Чтение данных: CSV (любые колонки, авто-определение разделителя) или JSON
# ---------------------------------------------------------------------------
def read_rows(path):
    text = path.read_bytes()
    # Перебор кодировок: UTF-8 (с BOM от Excel) -> Windows-1251
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            text = text.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("Не удалось определить кодировку файла (попробуйте UTF-8).")

    rows = []
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError("JSON должен быть списком объектов: [{...}, {...}]")
        rows = data
    else:
        sample = text[:4096]
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        for row in csv.DictReader(text.splitlines(), dialect=dialect):
            clean = {k.strip(): v.strip() for k, v in row.items() if k}
            rows.append(clean)

    if not rows:
        raise ValueError("Файл данных пуст или не содержит строк.")
    return rows


def to_number(value):
    """Цена/количество: строку превращаем в число, если это возможно."""
    if isinstance(value, (int, float)):
        return value
    s = str(value).replace(" ", "").replace(",", ".")
    try:
        f = float(s)
        return int(f) if f.is_integer() else f
    except ValueError:
        return value  # не число — подставляем как есть


# Русские названия колонок -> стандартные плейсхолдеры шаблона.
# Свои колонки остаются доступны под своим именем, а «стандартные»
# English-плейсхолдеры ({{ product }}, {{ price }}, {{ qty }}) — застрахованы.
ALIASES = {
    "товар": "product", "наименование": "product", "product": "product",
    "цена": "price", "стоимость": "price", "price": "price",
    "количество": "qty", "кол-во": "qty", "qty": "qty",
}


# ---------------------------------------------------------------------------
# Рендеринг и сохранение PDF
# ---------------------------------------------------------------------------
def render_pdf(row, check_no, template_path, html_cls):
    from jinja2 import Template

    context = dict(row)
    for ru, en in ALIASES.items():
        if ru in row and en not in context:
            context[en] = row[ru]
    context["check_no"] = check_no
    context["date"] = datetime.date.today().strftime("%d.%m.%Y")
    html = Template(template_path.read_text(encoding="utf-8")).render(**context)

    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(row.get("товар", row.get("product", "check"))))[:40]
    out_path = OUTPUT_DIR / f"check_{check_no:03d}_{safe_name}.pdf"
    html_cls(string=html).write_pdf(str(out_path))
    return out_path


def open_pdf(path):
    """Автоматически открываем готовый PDF системной программой."""
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.call(["open", str(path)])
    else:
        subprocess.call(["xdg-open", str(path)])


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="PDF-чек-мейкер: CSV/JSON + HTML-шаблон -> PDF")
    parser.add_argument("--auto", action="store_true", help="не спрашивать меню: всё берём «первое»")
    args = parser.parse_args()
    auto = args.auto

    init()

    data_file = pick(get_csv_json_files(), "\nСписок файлов данных:", auto=auto)
    template_file = pick(get_templates(), "\nСписок HTML-шаблонов:", auto=auto)

    rows = read_rows(data_file)

    # Выбор строки данных (invoice id) — пропускаем в режиме --auto
    if len(rows) > 1 and not auto:
        print(f"\nВ файле {data_file.name} — {len(rows)} строк.")
        for i, r in enumerate(rows, 1):
            first = next(iter(r.values()), "")
            print(f"  {i}. {first}")
        while True:
            choice = input(f"Какую строку заполнить (1-{len(rows)}): ").strip()
            if choice.isdigit() and 1 <= int(choice) <= len(rows):
                break
            print("Неверный ввод, попробуйте ещё раз.")
        index = int(choice)
    else:
        index = 1

    row = {k: to_number(v) for k, v in rows[index - 1].items()}

    HTML = import_weasyprint()
    out_path = render_pdf(row, check_no=index, template_path=template_file, html_cls=HTML)

    print(f"\nГотово: PDF сохранён в {out_path}")
    open_pdf(out_path)


if __name__ == "__main__":
    main()
