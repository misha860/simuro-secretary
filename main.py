"""First deployment: connectivity and private /start only. No chat storage yet."""
import json
import os
import signal
import sqlite3
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request


STOP = threading.Event()


def open_registry(directory):
    Path(directory).mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(Path(directory) / "registry.sqlite3"))
    db.execute("CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL)")
    db.commit()
    return db


def remember_chat(db, chat):
    if chat.get("type") not in {"group", "supergroup", "channel"}:
        return
    with db:
        db.execute("INSERT INTO chats VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET title=excluded.title, kind=excluded.kind",
                   (chat["id"], chat.get("title", "Без названия"), chat["type"]))


def request(url, payload=None, timeout=15, headers=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def probe_kimi():
    # A 401 proves network access, not that a paid API account is configured.
    try:
        request("https://api.moonshot.ai/v1/models")
        print("Kimi: доступен по сети; авторизация ещё не проверена", flush=True)
    except urllib.error.HTTPError as exc:
        print(f"Kimi: сервер ответил HTTP {exc.code}; авторизация ещё не проверена", flush=True)
    except Exception:
        print("Kimi: нет сетевого ответа; нужна дополнительная проверка", flush=True)


def kimi_test():
    key = os.environ.get("MOONSHOT_API_KEY", "").strip()
    if not key:
        return "Не задан MOONSHOT_API_KEY в Bothost."
    model = os.environ.get("KIMI_MODEL", "kimi-k3.1-pro").strip()
    payload = {"model": model, "max_tokens": 2048, "messages": [
        {"role": "system", "content": "Сделай краткую выжимку по-русски: решения, задачи с ответственными и сроками, открытые вопросы. Не превращай предложения в решения и не придумывай сроки. До 150 слов."},
        {"role": "user", "content": "Вымышленный тестовый диалог:\nРежиссёр: Утверждаем сцену встречи у маяка.\nАнна: Я подготовлю новую версию сцены к пятнице.\nСценарист: Может быть, добавим туда чайку?\nРежиссёр: Чайку пока не утверждаем, обсудим с художником.\nПродюсер: Бюджет сцены ещё нужно согласовать."}
    ]}
    if model.startswith("kimi-k3.1"):
        payload["reasoning_effort"] = "low"
    try:
        result = request("https://api.moonshot.ai/v1/chat/completions", payload, timeout=90,
                         headers={"Authorization": "Bearer " + key})
        answer = result["choices"][0]["message"].get("content", "")
        if not isinstance(answer, str) or not answer.strip():
            return "Kimi ответил без текста. Возможно, требуется увеличить лимит ответа."
        return "Тест Kimi — вымышленная переписка\n\n" + answer[:3500]
    except urllib.error.HTTPError as exc:
        reasons = {400: "модель или параметры запроса не приняты", 401: "ключ не принят", 402: "проверь баланс API", 403: "нет доступа: проверь права ключа и баланс", 404: "модель не найдена", 429: "достигнут лимит запросов или квота"}
        return f"Kimi HTTP {exc.code}: {reasons.get(exc.code, 'ошибка сервиса')}. Автоматического повтора нет."
    except Exception:
        return "Не удалось получить ответ Kimi. Автоматического повтора нет; запрос мог быть обработан сервисом."


def run():
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Не задан BOT_TOKEN в настройках Bothost.")
    base = "https://api.telegram.org/bot" + token + "/"

    def api(method, payload=None, timeout=15):
        result = request(base + method, payload or {}, timeout)
        if not result.get("ok"):
            raise RuntimeError("Telegram API returned an error")
        return result["result"]

    try:
        me = api("getMe")
        print(f"Telegram: подключён @{me['username']}", flush=True)
        webhook = api("getWebhookInfo")
        if webhook.get("url"):
            raise SystemExit("У бота включён webhook. Остановите прежнее подключение перед запуском.")
    except SystemExit:
        raise
    except Exception:
        raise SystemExit("Не удалось подключиться к Telegram. Проверьте BOT_TOKEN и сеть.")
    probe_kimi()
    admin_id = os.environ.get("ADMIN_USER_ID", "").strip()
    if not admin_id.isdecimal():
        raise SystemExit("Задайте числовой ADMIN_USER_ID в Bothost.")
    started_at = int(time.time())
    last_test = -float("inf")
    db = open_registry(os.environ.get("DATA_DIR", "/app/data"))
    print("Версия 0.4 готова: /chats показывает ID замеченных групп и каналов. Содержимое переписки не сохраняется.", flush=True)
    offset = None
    while not STOP.is_set():
        try:
            payload = {"timeout": 25, "allowed_updates": ["message", "channel_post", "my_chat_member"]}
            if offset is not None:
                payload["offset"] = offset
            updates = api("getUpdates", payload, timeout=35)
            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message") or update.get("channel_post") or update.get("my_chat_member", {})
                chat = message.get("chat", {})
                remember_chat(db, chat)
                command = message.get("text", "").split(maxsplit=1)[0:1]
                if chat.get("type") == "private" and command and command[0].split("@")[0] == "/chats":
                    if str(message.get("from", {}).get("id", "")) != admin_id:
                        api("sendMessage", {"chat_id": chat["id"], "text": "Команда доступна только владельцу бота."})
                        continue
                    rows = db.execute("SELECT id, title, kind FROM chats ORDER BY title").fetchall()
                    lines = ["Замеченные чаты (сбор переписки ещё не включён):"]
                    for cid, title, kind in rows:
                        lines.append(f"\n{title}\nТип: {kind}\nID: {cid}")
                    if not rows:
                        lines.append("Напиши новое сообщение в каждой рабочей группе и опубликуй сообщение в канале, затем повтори /chats.")
                    text = "\n".join(lines)
                    for pos in range(0, len(text), 3500):
                        api("sendMessage", {"chat_id": chat["id"], "text": text[pos:pos + 3500]})
                if chat.get("type") == "private" and command and command[0].split("@")[0] == "/test":
                    if str(message.get("from", {}).get("id", "")) != admin_id:
                        api("sendMessage", {"chat_id": chat["id"], "text": "Команда доступна только владельцу бота."})
                        continue
                    if message.get("date", 0) < started_at:
                        continue
                    if time.monotonic() - last_test < 60:
                        api("sendMessage", {"chat_id": chat["id"], "text": "Подожди минуту между тестами."})
                        continue
                    last_test = time.monotonic()
                    api("sendMessage", {"chat_id": chat["id"], "text": "Отправляю вымышленный диалог в Kimi. Запрос расходует баланс API; ожидаем ответ."})
                    answer = kimi_test()
                    api("sendMessage", {"chat_id": chat["id"], "text": answer})
                if chat.get("type") == "private" and command and command[0].split("@")[0] == "/id":
                    user_id = message.get("from", {}).get("id")
                    if user_id is not None:
                        api("sendMessage", {"chat_id": chat["id"], "text": f"Твой Telegram ID: {user_id}\nПередай это число для настройки доступа к боту."})
                if chat.get("type") == "private" and command and command[0].split("@")[0] in {"/start", "/status"}:
                    api("sendMessage", {"chat_id": chat["id"], "text": "Симуро — секретарь подключён к Telegram. Версия 0.4.\n/id — твой Telegram ID.\n/test — тест Kimi (только владелец).\n/chats — ID групп и каналов (только владелец).\nСодержимое переписки пока не сохраняется, сводки в канал ещё не включены."})
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 409):
                raise SystemExit(f"Telegram HTTP {exc.code}: проверьте токен или второй запущенный экземпляр бота.")
            print(f"Telegram: HTTP {exc.code}, повтор через 10 секунд", flush=True)
            STOP.wait(10)
        except Exception:
            # Never print exceptions containing token-bearing request URLs.
            print("Временная ошибка соединения; повтор через 10 секунд", flush=True)
            STOP.wait(10)


if __name__ == "__main__":
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: STOP.set())
    run()
