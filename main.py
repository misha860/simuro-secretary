"""First deployment: connectivity and private /start only. No chat storage yet."""
import json
import os
import signal
import threading
import time
import urllib.error
import urllib.request


STOP = threading.Event()


def request(url, payload=None, timeout=15):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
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
    print("Проверочная версия готова. Напишите боту /start в личку. Сообщения групп не сохраняются.", flush=True)
    offset = None
    while not STOP.is_set():
        try:
            payload = {"timeout": 25, "allowed_updates": ["message"]}
            if offset is not None:
                payload["offset"] = offset
            updates = api("getUpdates", payload, timeout=35)
            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message", {})
                chat = message.get("chat", {})
                command = message.get("text", "").split(maxsplit=1)[0:1]
                if chat.get("type") == "private" and command and command[0].split("@")[0] in {"/start", "/status"}:
                    api("sendMessage", {"chat_id": chat["id"], "text": "Симуро — секретарь подключён к Telegram. Это проверочная версия: переписка групп пока не сохраняется, ИИ и сводки ещё не включены."})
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
