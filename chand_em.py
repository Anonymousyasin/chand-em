#!/usr/bin/env python3
# chand_em.py - chand numbers fed by the Vexnum OTP bot instead of a number file.
# python 3 / termux / telethon (em_bot) + chand_fast http signup. landed only, no otp.
import asyncio
import getpass
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import chand_fast as cf

PREFS_PATH = Path(os.environ.get("HOME", str(Path.home()))) / ".chand_em.json"
WRITE_LOCK = threading.Lock()


# ------------------------------------------------------------------ prefs
def load_prefs():
    defaults = {
        "em_dir": str(HERE),
        "service": "FACEBOOK 1",
        "folder": "/sdcard/AUTO_CREATE_CHAND/exports",
        "password": "",
        "workers": 4,
    }
    try:
        data = json.loads(PREFS_PATH.read_text())
        if isinstance(data, dict):
            defaults.update(data)
    except (OSError, json.JSONDecodeError):
        pass
    return defaults


def save_prefs(prefs):
    try:
        PREFS_PATH.write_text(json.dumps(prefs, indent=2) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ vexnum source
class EmSource:
    """Minimal async driver for the Vexnum OTP bot: acquire a number, fast polling."""

    def __init__(self, em_dir, service="FACEBOOK 1"):
        self.em_dir = Path(em_dir)
        self.service = service
        self.cfg = json.loads((self.em_dir / "config.json").read_text())
        self.client = None
        self.bot = None
        self.driver = None
        self.traffic = {}
        self.traffic_at = 0.0

    async def connect(self):
        from telethon import TelegramClient

        self.client = TelegramClient(
            str(self.em_dir / self.cfg["session"]), self.cfg["api_id"], self.cfg["api_hash"])
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise RuntimeError(f"telegram session not authorized: {self.em_dir}")
        self.bot = await self.client.get_entity(self.cfg["target_bot"])
        self.driver = _Driver(self.client, self.bot, self.cfg)

    async def disconnect(self):
        if self.client is not None:
            await self.client.disconnect()

    async def refresh_traffic(self):
        """Live traffic ranking once per minute; selects the FACEBOOK country levels."""
        if self.traffic and time.time() - self.traffic_at < 60:
            return self.traffic
        menu = await self.driver.reset("Live Traffic")
        if menu is None:
            return {}
        menu = await self.driver.press(menu, "Live Traffic")
        if menu is None:
            return {}
        ranking = rank_services(parse_traffic(menu.text))
        for name, countries in ranking:
            if "FACEBOOK" in name.upper():
                self.traffic = countries
                self.traffic_at = time.time()
                break
        return self.traffic

    async def acquire(self):
        traffic = await self.refresh_traffic()
        menu = await self.driver.reset("Get Number")
        if menu is None:
            return []
        menu = await self.driver.press(menu, "Get Number")
        if menu is None:
            return []
        menu = await self.driver.press(menu, self.service)
        if menu is None:
            return []
        for _ in range(4):
            numbers = _numbers_of(menu)
            if numbers:
                return numbers
            countries = _country_buttons(menu)
            if not countries:
                return []
            weight = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}

            def score(option):
                level = weight.get(str(traffic.get(option[2].upper(), "")).upper(), 0)
                return (level, option[1])

            best = max(countries, key=score)
            level = traffic.get(best[2].upper(), "-")
            print(f"  country {best[0]} · traffic {level}", flush=True)
            label = best[0]
            menu = await self.driver.press(menu, label)
            if menu is None:
                return []
        return _numbers_of(menu) if menu is not None else []


def _buttons_of(message):
    markup = getattr(message, "reply_markup", None)
    rows = getattr(markup, "rows", None) if markup else None
    if not rows:
        return []
    out = []
    for i, row in enumerate(rows):
        for j, btn in enumerate(row.buttons):
            data = getattr(btn, "data", None)
            if data is None:
                data = getattr(getattr(btn, "type", None), "data", None)
            out.append((i, j, btn.text, data))
    return out


_NUMBER_RE = __import__("re").compile(r"\+?\d[\d\s\-()]{7,}\d")


def _numbers_of(message):
    """All distinct numbers in the message text and button labels (the bot often lists several)."""
    found = []
    for raw in [message.text or ""] + [label for _, _, label, _ in _buttons_of(message)]:
        for match in _NUMBER_RE.findall(raw):
            number = match.strip()
            if number and number not in found:
                found.append(number)
    return found


def _number_of(message):
    numbers = _numbers_of(message)
    return numbers[0] if numbers else ""


TRAFFIC_COUNTRY = re.compile(r"([A-Z][A-Za-z .'-]+)\s*:\s*(HIGH|MEDIUM|LOW)", re.IGNORECASE)


def parse_traffic(text):
    """Live traffic message -> {service: {country: level}}."""
    traffic = {}
    service = None
    for raw in (text or "").splitlines():
        line = raw.strip().replace("*", "")
        if not line:
            continue
        if "📱" in line:
            service = line.split("📱", 1)[1].strip().strip("*").strip()
            traffic.setdefault(service, {})
            continue
        match = TRAFFIC_COUNTRY.search(line)
        if match and service:
            traffic[service][match.group(1).strip().upper()] = match.group(2).upper()
    return traffic


def rank_services(traffic):
    weight = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}

    def score(item):
        countries = item[1]
        return (
            sum(1 for level in countries.values() if level == "HIGH"),
            sum(weight.get(level, 0) for level in countries.values()),
            len(countries),
        )

    return sorted(traffic.items(), key=score, reverse=True)


def _country_buttons(message):
    out = []
    for _, _, text, _ in _buttons_of(message):
        match = re.search(r"\((\d+)\)", text)
        if not match:
            continue
        name = text[:match.start()].strip()
        out.append((text, int(match.group(1)), name))
    return out


class _Driver:
    """Fast version of em_automation.BotDriver: 0.2s poll instead of 1s."""

    def __init__(self, client, bot, cfg):
        self.client = client
        self.bot = bot
        self.cfg = cfg

    async def latest(self):
        msgs = await self.client.get_messages(self.bot, limit=5)
        for msg in msgs:
            if not msg.out:
                return msg
        return None

    def snapshot(self, msg):
        return (msg.id, msg.text, tuple((t, str(d)) for _, _, t, d in _buttons_of(msg)))

    @staticmethod
    def _stamp_file():
        return Path(os.environ.get("HOME", ".")) / ".chand_em_last_send"

    def send_blocked_until(self):
        try:
            return float(self._stamp_file().read_text().strip())
        except (OSError, ValueError):
            return 0.0

    def mark_send(self, seconds):
        try:
            self._stamp_file().write_text(str(time.time() + seconds))
        except OSError:
            pass

    async def send(self, text):
        from telethon.errors import FloodWaitError

        for attempt in range(2):
            try:
                result = await self.client.send_message(self.bot, text)
                self.mark_send(60)
                return result
            except FloodWaitError as exc:
                # remember the deadline across runs so no later run sends into the wall
                self.mark_send(exc.seconds + 5)
                if exc.seconds > 300:
                    raise RuntimeError(
                        f"telegram flood wait {exc.seconds}s · try again later") from exc
                print(f"  flood wait {exc.seconds}s", flush=True)
                await asyncio.sleep(exc.seconds + 2)
        return None

    async def wait_update(self, previous, timeout=12):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            msg = await self.latest()
            if msg is not None and self.snapshot(msg) != previous:
                return msg
            await asyncio.sleep(0.2)
        return None

    async def reset(self, want=None):
        """Land on the main menu using back buttons first; /start is the last resort."""
        def has(msg):
            if msg is None or not _buttons_of(msg):
                return False
            if want is None:
                return True
            return any(want.strip().lower() == text.strip().lower()
                       for _, _, text, _ in _buttons_of(msg))

        current = await self.latest()
        for _ in range(3):
            if has(current):
                return current
            back = None
            for _, _, text, _ in _buttons_of(current) if current else []:
                if text.strip().lower() in ("close", "back to services", "back", "main menu"):
                    back = text
                    break
            if back is None:
                break
            current = await self.press(current, back)
        if has(current):
            return current

        # /start only when the menu is truly gone and telegram is not cooling us down
        if time.time() >= self.send_blocked_until():
            await self.send(self.cfg.get("start_command", "/start"))
        else:
            print(f"  send cooldown {int(self.send_blocked_until() - time.time())}s", flush=True)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 12
        while loop.time() < deadline:
            msg = await self.latest()
            if has(msg):
                return msg
            await asyncio.sleep(0.25)
        return await self.latest()

    async def callback(self, message, data):
        from telethon.errors import BotResponseTimeoutError, FloodWaitError
        from telethon.tl.functions.messages import GetBotCallbackAnswerRequest

        try:
            answer = await self.client(GetBotCallbackAnswerRequest(
                peer=message.peer_id, msg_id=message.id, data=data))
            return answer.message or ""
        except BotResponseTimeoutError:
            return ""
        except FloodWaitError as exc:
            print(f"  flood wait {exc.seconds}s")
            await asyncio.sleep(exc.seconds + 2)
            return await self.callback(message, data)

    async def press(self, message, label, timeout=12):
        import re

        if message is None:
            return None
        previous = self.snapshot(message)
        exact, fuzzy = [], []
        pattern = re.compile(re.escape(label), re.IGNORECASE)
        for _, _, text, data in _buttons_of(message):
            if text.strip().lower() == label.strip().lower():
                exact.append((text, data))
            elif pattern.search(text):
                fuzzy.append((text, data))
        candidates = exact or fuzzy
        if not candidates:
            return None
        text, data = candidates[0]
        if data is not None:
            await self.callback(message, data)
        else:
            await self.send(text)
        await asyncio.sleep(0.3)
        return await self.wait_update(previous, timeout)


# ------------------------------------------------------------------ signup
def write_row(prefs, number, uid, password, row):
    folder = prefs["folder"]
    os.makedirs(folder, exist_ok=True)
    xlsx = os.path.join(folder, cf.XLSX_NAME)
    with WRITE_LOCK:
        rows = cf.xlsx_read(xlsx) or [list(cf.XLSX_HEADER)]
        if not any(r and str(r[0]).strip() == str(uid) for r in rows[1:]):
            rows.append(row)
            cf.xlsx_write(xlsx, rows)
        with open(os.path.join(folder, cf.STATE_NAME), "a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "number": number, "uid": str(uid), "pass": password,
                "status": "created", "tool": "chand_em", "ts": int(time.time()),
            }) + "\n")


async def signup_task(number, prefs, semaphore, stats):
    try:
        password = prefs["password"] or cf.generate_password()
        uid, _ = await asyncio.to_thread(cf.http_signup, number, password)
        row = [uid, password, cf.make_2fa(), cf.make_cookie(uid)]
        await asyncio.to_thread(write_row, prefs, number, uid, password, row)
        stats["made"] += 1
        print(f"  ✓ {number}  uid {uid}  [{stats['made']}]", flush=True)
    except Exception as exc:
        stats["failed"] += 1
        print(f"  ✗ {number}  {str(exc)[:110]}  [{stats['failed']} failed]", flush=True)
    finally:
        semaphore.release()


async def auto_run(prefs, count):
    source = EmSource(prefs["em_dir"], prefs["service"])
    print("  connecting to telegram ...", flush=True)
    await source.connect()
    stats = {"made": 0, "failed": 0}
    semaphore = asyncio.Semaphore(max(1, int(prefs["workers"])))
    tasks = []
    started = time.time()
    try:
        index = 0
        while index < count:
            numbers = await source.acquire()
            if not numbers:
                print("  no number from the bot · stopping", flush=True)
                break
            print(f"  numbers: {', '.join(numbers)}", flush=True)
            for number in numbers:
                if index >= count:
                    break
                index += 1
                await semaphore.acquire()
                tasks.append(asyncio.create_task(signup_task(number, prefs, semaphore, stats)))
        if tasks:
            await asyncio.gather(*tasks)
    finally:
        await source.disconnect()
    elapsed = max(1, int(time.time() - started))
    print("-" * 58)
    print(f"  done  {stats['made']} made · {stats['failed']} failed · {elapsed}s"
          f" · {round(stats['made'] / elapsed * 60, 1)}/min")
    print(f"  records  {os.path.join(prefs['folder'], cf.XLSX_NAME)}")
    return stats


async def acquire_one(prefs):
    source = EmSource(prefs["em_dir"], prefs["service"])
    await source.connect()
    try:
        numbers = await source.acquire()
        print(f"  numbers  {', '.join(numbers) if numbers else 'none'}")
        return numbers
    finally:
        await source.disconnect()


# ------------------------------------------------------------------ ui
def rule(width=54):
    return "  " + "─" * width


def field(key, value, width=9):
    return f"  {key:<{width}} {value}"


def ask(label, default=""):
    try:
        value = input(f"  › {label} ").strip()
    except EOFError:
        return default
    return value or default


def ask_int(label, default):
    try:
        return int(ask(label, str(default)))
    except ValueError:
        return default


def ask_password(default=""):
    hint = " (enter keeps saved)" if default else " (blank = random each)"
    try:
        if sys.stdin.isatty():
            return getpass.getpass(f"  › password for rows{hint} ").strip() or default
    except (EOFError, KeyboardInterrupt):
        return default
    return ask(f"password for rows{hint}", default)


def view_records(prefs):
    xlsx = os.path.join(prefs["folder"], cf.XLSX_NAME)
    rows = cf.xlsx_read(xlsx)
    print()
    print("  R E C O R D S")
    print(rule())
    print(field("workbook", xlsx))
    print(field("rows", max(0, len(rows) - 1)))
    for row in rows[1:][-8:]:
        cells = [str(value) for value in row] + [""] * 4
        print(f"  {cells[0]:<17} {cells[1]:<15} {cells[2]:<8} {cells[3][:32]}")


def settings(prefs):
    while True:
        print()
        print("  S E T T I N G S")
        print(rule())
        print(field("em bot dir", prefs["em_dir"]))
        print(field("service", prefs["service"]))
        print(field("folder", prefs["folder"]))
        print(field("workers", prefs["workers"]))
        print(field("password", "(custom)" if prefs["password"] else "(random each)"))
        print(rule())
        print("  1  em bot dir      2  service label    3  xlsx folder")
        print("  4  workers         5  password         0  back")
        pick = ask("choose")
        if pick == "1":
            prefs["em_dir"] = ask("em bot dir", prefs["em_dir"])
        elif pick == "2":
            prefs["service"] = ask("service button label", prefs["service"])
        elif pick == "3":
            prefs["folder"] = ask("xlsx folder", prefs["folder"])
        elif pick == "4":
            prefs["workers"] = ask_int("parallel signups", prefs["workers"])
        elif pick == "5":
            prefs["password"] = ask_password(prefs["password"])
        elif pick in ("0", "q", ""):
            save_prefs(prefs)
            return


def menu(prefs):
    while True:
        os.system("clear")
        print()
        print("  C H A N D   E M")
        print("  vexnum numbers · http signup · landed only")
        print(rule())
        print(field("numbers", "auto · Vexnum OTP bot"))
        print(field("folder", prefs["folder"]))
        print(field("workers", prefs["workers"]))
        print(field("password", "(custom)" if prefs["password"] else "(random each)"))
        print(field("workbook", f"{max(0, len(cf.xlsx_read(os.path.join(prefs['folder'], cf.XLSX_NAME))) - 1)} rows"))
        print(rule())
        print()
        print("   1   auto run    acquire numbers and create accounts")
        print("   2   test number acquire one number from the bot")
        print("   3   records     view accounts.xlsx")
        print("   4   settings")
        print("   0   exit")
        print()
        pick = ask("select")
        if pick == "1":
            count = ask_int("how many accounts", 5)
            try:
                asyncio.run(auto_run(prefs, count))
            except Exception as exc:
                print(f"  error  {type(exc).__name__}: {str(exc)[:160]}")
            ask("enter to continue")
        elif pick == "2":
            try:
                asyncio.run(acquire_one(prefs))
            except Exception as exc:
                print(f"  error  {type(exc).__name__}: {str(exc)[:160]}")
            ask("enter to continue")
        elif pick == "3":
            view_records(prefs)
            ask("enter to continue")
        elif pick == "4":
            settings(prefs)
        elif pick in ("0", "q", "quit", "exit"):
            return


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="chand + vexnum: auto numbers, http signup")
    parser.add_argument("--run", type=int, default=0, help="auto run N accounts")
    parser.add_argument("--acquire", action="store_true", help="acquire one number and exit")
    parser.add_argument("--em-dir", default="")
    parser.add_argument("--service", default="")
    parser.add_argument("--folder", default="")
    parser.add_argument("--password", default="")
    parser.add_argument("--workers", type=int, default=0)
    args = parser.parse_args(argv)
    prefs = load_prefs()
    if args.em_dir:
        prefs["em_dir"] = args.em_dir
    if args.service:
        prefs["service"] = args.service
    if args.folder:
        prefs["folder"] = args.folder
    if args.password:
        prefs["password"] = args.password
    if args.workers:
        prefs["workers"] = args.workers
    if prefs["password"] or args.run or args.acquire:
        save_prefs(prefs)
    if args.acquire:
        return 0 if asyncio.run(acquire_one(prefs)) else 1
    if args.run:
        asyncio.run(auto_run(prefs, args.run))
        return 0
    menu(prefs)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
