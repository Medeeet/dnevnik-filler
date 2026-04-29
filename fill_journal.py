#!/usr/bin/env python3
"""
Заполнение журнала практики на univer.kaznu.kz.

Полуавтоматический режим:
    1. Запускаете скрипт  -> открывается Chromium.
    2. Логинитесь в браузере, доходите до страницы журнала.
    3. Нажимаете Enter в терминале.
    4. Скрипт находит на странице все пары "Дата: DD.MM.YYYY" -> <textarea>,
       подставляет тексты из entries.json (ключ — дата в формате DD.MM.YYYY).
    5. Проверяете поля и сами нажимаете кнопку "Журналды сақтау".

Если entries.json пуст или отсутствует, скрипт просто выведет список дат,
которые нашёл на странице. Эти даты вы скопируете в entries.json и запустите
скрипт повторно.

Профиль Chromium сохраняется в ./pw_profile, поэтому логин нужен только
в первый раз.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sys.stderr.write(
        "Playwright не установлен. Выполните:\n"
        "    pip install playwright\n"
        "    playwright install chromium\n"
    )
    sys.exit(1)


BASE_DIR = Path(__file__).resolve().parent
JOURNAL_URL = "https://univer.kaznu.kz/student/practik/journal/2025/2/1793545/"
ENTRIES_FILE = BASE_DIR / "entries.json"
PROFILE_DIR = BASE_DIR / "pw_profile"


# ----- JS, выполняемый в контексте страницы -------------------------------

FIND_PAIRS_JS = r"""
() => {
  // Looks for date patterns (Russian "Дата:" or Kazakh "Күні:" or bare DD.MM.YYYY)
  // then associates with the next textarea in DOM order.
  const walker = document.createTreeWalker(
    document.body,
    NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT
  );
  // Matches "Дата: 01.02.2025", "Күні: 01.02.2025", or bare "01.02.2025"
  const re = /(?:Дата|Күні|Күн|Date)[:\s]*(\d{2}\.\d{2}\.\d{4})|(\d{2}\.\d{2}\.\d{4})/;
  const pairs = [];
  let lastDate = null;
  let node;
  let taIdx = 0;
  while ((node = walker.nextNode())) {
    if (node.nodeType === Node.TEXT_NODE) {
      const m = node.textContent.match(re);
      if (m) lastDate = m[1] || m[2];
    } else if (node.nodeType === Node.ELEMENT_NODE && node.tagName === 'TEXTAREA') {
      // Also check parent/ancestor text for a date if lastDate is null
      if (!lastDate) {
        let el = node.parentElement;
        for (let i = 0; i < 5 && el; i++, el = el.parentElement) {
          const m = el.textContent.match(/(\d{2}\.\d{2}\.\d{4})/);
          if (m) { lastDate = m[1]; break; }
        }
      }
      const entry = {
        date: lastDate,
        id: node.id || '',
        name: node.name || '',
        index: taIdx++,
      };
      pairs.push(entry);
      lastDate = null;
    }
  }
  return pairs;
}
"""

DIAGNOSE_JS = r"""
() => {
  const textareas = Array.from(document.querySelectorAll('textarea'));
  return {
    textareaCount: textareas.length,
    textareas: textareas.slice(0, 10).map((ta, i) => ({
      index: i,
      id: ta.id,
      name: ta.name,
      parentText: ta.parentElement ? ta.parentElement.innerText.slice(0, 200) : '',
    })),
    bodySnippet: document.body.innerText.slice(0, 500),
  };
}
"""

FILL_TEXTAREA_JS = r"""
({ id, name, index, value }) => {
  let ta = null;
  if (id) ta = document.getElementById(id);
  if (!ta && name) {
    const list = document.querySelectorAll(`textarea[name="${name}"]`);
    if (list.length === 1) ta = list[0];
  }
  if (!ta) {
    const all = document.querySelectorAll('textarea');
    if (index != null && all[index]) ta = all[index];
  }
  if (!ta) return false;

  // Нативный сеттер — нужен для React-подобных фреймворков;
  // для обычных форм тоже работает корректно.
  const proto = Object.getPrototypeOf(ta);
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  ta.focus();
  if (setter) setter.call(ta, value); else ta.value = value;
  ta.dispatchEvent(new Event('input',  { bubbles: true }));
  ta.dispatchEvent(new Event('change', { bubbles: true }));
  ta.blur();
  return true;
}
"""


# ----- Логика ------------------------------------------------------------


def load_entries() -> dict[str, str]:
    if not ENTRIES_FILE.exists():
        return {}
    try:
        data = json.loads(ENTRIES_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"Ошибка в {ENTRIES_FILE.name}: {exc}\n")
        sys.exit(1)
    if not isinstance(data, dict):
        sys.stderr.write("entries.json должен быть объектом {\"DD.MM.YYYY\": \"текст\"}\n")
        sys.exit(1)
    # Приводим ключи к строкам, значения — к строкам
    return {str(k).strip(): str(v) for k, v in data.items()}


def main() -> None:
    entries = load_entries()
    mode = "FILL" if entries else "LIST"
    print(f"Режим: {mode}  |  записей в entries.json: {len(entries)}")

    PROFILE_DIR.mkdir(exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
            viewport=None,
            locale="ru-RU",
            args=["--start-maximized"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(JOURNAL_URL, wait_until="domcontentloaded")

        print()
        print("=" * 64)
        print("1. Залогиньтесь в браузере, если требуется.")
        print(f"2. Откройте страницу журнала:\n   {JOURNAL_URL}")
        print("3. Вернитесь сюда и нажмите Enter.")
        print("=" * 64)
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            ctx.close()
            return

        # Если пользователь ушёл на логин/другой раздел — возвращаемся на журнал
        if "/practik/journal/" not in page.url:
            print("Перехожу обратно на страницу журнала...")
            page.goto(JOURNAL_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)

        pairs = page.evaluate(FIND_PAIRS_JS)
        pairs = [p for p in pairs if p.get("date")]
        print(f"На странице найдено пар дата/textarea: {len(pairs)}")

        if not pairs:
            print("Ничего не найдено. Запускаю диагностику страницы...")
            info = page.evaluate(DIAGNOSE_JS)
            print(f"  Textarea на странице: {info['textareaCount']}")
            for ta in info.get("textareas", []):
                print(f"  [{ta['index']}] id={ta['id']!r} name={ta['name']!r}")
                print(f"       parent text: {ta['parentText'][:120]!r}")
            print(f"  Текст страницы (начало):\n{info['bodySnippet']}")
            print()
            print("Скопируйте вывод выше и сообщите разработчику для настройки парсера.")
            input("Enter — закрыть браузер...")
            ctx.close()
            return

        if mode == "LIST":
            print()
            print("Даты, обнаруженные на странице (скопируйте в entries.json):")
            print("-" * 64)
            print("{")
            for i, pair in enumerate(pairs):
                comma = "," if i < len(pairs) - 1 else ""
                print(f'  "{pair["date"]}": ""{comma}')
            print("}")
            print("-" * 64)
            # дополнительно сохраняем список в файл
            dates_file = BASE_DIR / "found_dates.json"
            dates_file.write_text(
                json.dumps({p["date"]: "" for p in pairs}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"(список также сохранён в {dates_file.name})")
            input("Enter — закрыть браузер...")
            ctx.close()
            return

        # Режим FILL
        filled, skipped = 0, 0
        missing: list[str] = []
        for pair in pairs:
            date = pair["date"]
            text = entries.get(date)
            if text is None or text == "":
                missing.append(date)
                skipped += 1
                continue
            ok = page.evaluate(
                FILL_TEXTAREA_JS,
                {
                    "id": pair.get("id", ""),
                    "name": pair.get("name", ""),
                    "index": pair.get("index"),
                    "value": text,
                },
            )
            if ok:
                filled += 1
                print(f"  + {date}")
            else:
                print(f"  ! {date} — textarea не найден")

        print()
        print(f"Заполнено: {filled}")
        print(f"Пропущено (нет текста в entries.json): {skipped}")
        if missing:
            preview = ", ".join(missing[:10]) + (" ..." if len(missing) > 10 else "")
            print(f"  даты без текста: {preview}")

        print()
        print("=" * 64)
        print("Проверьте поля в браузере и нажмите «Журналды сақтау».")
        print("Когда закончите — Enter здесь, браузер закроется.")
        print("=" * 64)
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pass
        ctx.close()


if __name__ == "__main__":
    main()
