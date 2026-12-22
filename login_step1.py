# login_step1.py
# Python 3.14, Telethon 1.46, MTProto user session
# Sends the login code to the phone in config.json and stores phone_code_hash
# so login_step2.py can finish the sign-in in a separate run.

import asyncio
import json
import sys
from pathlib import Path

from telethon import TelegramClient

BASE = Path(__file__).parent
CONFIG = BASE / "config.json"
STATE = BASE / "auth_state.json"


async def main():
    cfg = json.loads(CONFIG.read_text())
    phone = cfg.get("phone") or (sys.argv[1] if len(sys.argv) > 1 else "")
    if not phone:
        raise SystemExit("set phone in config.json or pass it as argv[1]")

    client = TelegramClient(str(BASE / cfg["session"]), cfg["api_id"], cfg["api_hash"])
    await client.connect()
    if await client.is_user_authorized():
        print("already authorized, no code needed")
        await client.disconnect()
        return

    sent = await client.send_code_request(phone)
    STATE.write_text(json.dumps({"phone": phone, "phone_code_hash": sent.phone_code_hash}))
    print(f"code sent to {phone}; next: python login_step2.py <code>")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
