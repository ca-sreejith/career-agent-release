"""Read-only Telegram setup check; optional private test, never channel post."""
import json
import os
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

def required(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing secret: {name}")
    return value

def main():
    token = required("TELEGRAM_BOT_TOKEN")
    channel = required("TELEGRAM_CHAT_ID")
    admin = required("TELEGRAM_ADMIN_CHAT_ID")
    if not admin.isdecimal():
        raise RuntimeError("Admin chat ID must be a positive numeric private chat ID")
    def call(method, **params):
        try:
            req = Request(f"https://api.telegram.org/bot{token}/{method}",
                          data=urlencode(params).encode(), method="POST")
            with urlopen(req, timeout=20) as response:
                data = json.load(response)
        except HTTPError as exc:
            raise RuntimeError(f"Telegram {method}: HTTP {exc.code}; check token, chat ID and permissions") from None
        except (URLError, TimeoutError, ValueError):
            raise RuntimeError(f"Telegram {method}: network or response error") from None
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed")
        return data["result"]
    bot = call("getMe")
    print("PASS: Bot authenticated")
    target = call("getChat", chat_id=channel)
    if target.get("type") != "channel":
        raise RuntimeError("TELEGRAM_CHAT_ID must identify a Telegram channel")
    print("PASS: Destination is a channel")
    member = call("getChatMember", chat_id=target["id"], user_id=bot["id"])
    if member.get("status") != "administrator" or not member.get("can_post_messages"):
        raise RuntimeError("Grant bot administrator permission to post messages")
    print("PASS: Bot has channel posting permission")
    private = call("getChat", chat_id=admin)
    if private.get("type") != "private" or str(private["id"]) != admin:
        raise RuntimeError("Admin destination is not the configured private chat")
    print("PASS: Private admin chat accessible")
    if os.environ.get("SEND_PRIVATE_TEST") == "true":
        call("sendMessage", chat_id=admin, text="Career Agent: private connection test successful. No public message was posted.")
        print("PASS: Private test message delivered")
    print("Connection checks passed. Public channel untouched.")

if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
