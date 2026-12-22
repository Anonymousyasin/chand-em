# login_step2.py
# Python 3.14, Telethon 1.46
# Completes sign-in with the code Telegram sent (argv[1]); handles 2FA with
# argv[2] or a prompt. Session persists to em_session.session.

import asyncio
import json
import sys
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

BASE = Path(__file__).parent
CONFIG = BASE / "config.json"
STATE = BASE / "auth_state.json"


async def main():
    cfg = json.loads(CONFIG.read_text())
    if not STATE.exists():
        raise SystemExit("run login_step1.py first")
    state = json.loads(STATE.read_text())

    code = sys.argv[1] if len(sys.argv) > 1 else input("code: ").strip()
    client = TelegramClient(str(BASE / cfg["session"]), cfg["api_id"], cfg["api_hash"])
    await client.connect()

    if await client.is_user_authorized():
        print("already authorized")
        await client.disconnect()
        return

    try:
        await client.sign_in(state["phone"], code, phone_code_hash=state["phone_code_hash"])
    except SessionPasswordNeededError:
        password = sys.argv[2] if len(sys.argv) > 2 else input("2FA password: ").strip()
        await client.sign_in(password=password)

    me = await client.get_me()
    print(f"logged in as {me.first_name} (@{me.username}) id={me.id}")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
