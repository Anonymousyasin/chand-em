#!/usr/bin/env python3
# chand_numbers.py - menu + CLI tool: Facebook signup from a phone-number list.
# python 3 / termux / reuses chand_bypass.py for browser, xlsx and records.
import argparse
import asyncio
import getpass
import json
import os
import queue
import random
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chand_bypass as cb

STATE_NAME = "number_runs.jsonl"
PREFS_NAME = "chand_numbers.json"


# ------------------------------------------------------------------ ui
W = 54

_LOG_LOCK = threading.RLock()
_TLS = threading.local()


def tagged_log(message):
    tag = getattr(_TLS, "tag", "")
    with _LOG_LOCK:
        print(f"{tag}{message}", flush=True)


def ensure_log_patch():
    if getattr(cb.log, "_numbers_tagged", False):
        return
    tagged_log._numbers_tagged = True
    cb.log = tagged_log


def auto_workers():
    cpus = os.cpu_count() or 2
    avail_mb = 1024
    try:
        with open("/proc/meminfo", "r") as handle:
            match = re.search(r"MemAvailable:\s+(\d+) kB", handle.read())
        if match:
            avail_mb = int(match.group(1)) // 1024
    except OSError:
        pass
    # one headless chrome worker is ~300 MB; keep 250 MB for the system
    by_ram = max(1, (avail_mb - 250) // 300)
    return max(1, min(cpus, by_ram, 6))


def hr():
    return "  " + cb.paint("─" * W, cb.Palette.RULE)


def brand(subtitle="phone list · sequential · termux"):
    print()
    print("  " + cb.paint("C H A N D", cb.Palette.BOLD, cb.Palette.CLAY)
          + "   " + cb.paint("N U M B E R S", cb.Palette.BOLD, cb.Palette.BONE))
    if subtitle:
        print("  " + cb.paint(subtitle, cb.Palette.DIM, cb.Palette.MUTED))


def heading(text):
    print()
    print("  " + cb.paint(" ".join(text.upper()), cb.Palette.BOLD, cb.Palette.BONE))


def kv(key, value, width=9):
    print(f"  {cb.paint(f'{key:<{width}}', cb.Palette.MUTED)} {cb.paint(str(value), cb.Palette.BONE)}")


def item(key, label, hint="", width=13):
    line = (f"  {cb.paint(f'{key:>2}', cb.Palette.BOLD, cb.Palette.CLAY)}"
           f"   {cb.paint(label if not hint else f'{label:<{width}}', cb.Palette.BONE)}")
    if hint:
        line += cb.paint(hint, cb.Palette.DIM, cb.Palette.MUTED)
    print(line)


def prompt(label, default=""):
    try:
        value = input(f"  {cb.paint('›', cb.Palette.CLAY)} "
                      f"{cb.paint(label + ' ', cb.Palette.MUTED)}").strip()
    except EOFError:
        return None
    return value or default


def prompt_int(label, default=1, low=1, high=100):
    value = prompt(label, str(default))
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        return default
    return max(low, min(high, number))


def short(path, limit=52):
    path = str(path or "")
    if len(path) <= limit:
        return path
    keep = max(6, (limit - 1) // 2)
    return path[:keep] + "…" + path[-(limit - 1 - keep):]


# ------------------------------------------------------------------ prefs
def prefs_path():
    return os.path.join(cb.FOLDER_PATH, PREFS_NAME)


def load_prefs():
    defaults = {
        "numbers": "",
        "xlsx_path": "",
        "engine": "auto",
        "retries": 1,
        "workers": 0,
        "delay": 0,
        "twofa": False,
        "show": False,
    }
    try:
        with open(prefs_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            defaults.update(data)
    except (OSError, json.JSONDecodeError):
        pass
    return defaults


def save_prefs(prefs):
    try:
        os.makedirs(os.path.dirname(prefs_path()) or ".", exist_ok=True)
        with open(prefs_path(), "w", encoding="utf-8") as handle:
            json.dump(prefs, handle, indent=2)
            handle.write("\n")
    except OSError as exc:
        print(f"  {cb.paint('could not save prefs', cb.Palette.CLAY)} {exc}")


# ------------------------------------------------------------------ number list
def load_numbers(path):
    numbers = []
    seen = set()
    with open(path, "r", encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            raw = line.strip()
            if not raw or raw.startswith("#"):
                continue
            digits = "".join(ch for ch in raw if ch.isdigit())
            if len(digits) < 7:
                continue
            number = "+" + digits
            if number in seen:
                continue
            seen.add(number)
            numbers.append(number)
    return numbers


def load_state(path):
    state = {}
    if not os.path.exists(path):
        return state
    with open(path, "r", encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            number = record.get("number")
            if number:
                state[number] = record
    return state


def save_state(path, record):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def state_path():
    return os.path.join(cb.FOLDER_PATH, STATE_NAME)


# ------------------------------------------------------------------ run
def ask_password():
    prompt = "password for all accounts (blank = random each) "
    try:
        if sys.stdin.isatty():
            return getpass.getpass("  › " + prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    try:
        return input("  › " + prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def number_feeder(count, workers=1):
    """Background producer: pulls fresh numbers from the Vexnum bot into a queue.

    Numbers are acquired just ahead of use, so a 15 minute lease never expires
    while a browser slot is still busy. Ends with one None sentinel per worker.
    """
    feed = queue.Queue()
    stop = threading.Event()

    def produce():
        try:
            import chand_em

            prefs = chand_em.load_prefs()

            async def work():
                source = chand_em.EmSource(prefs["em_dir"], prefs["service"])
                await source.connect()
                made = 0
                try:
                    while made < count and not stop.is_set():
                        numbers = await source.acquire()
                        if not numbers:
                            raise RuntimeError("no numbers from the bot")
                        for number in numbers:
                            if made >= count or stop.is_set():
                                break
                            feed.put(number)
                            made += 1
                finally:
                    await source.disconnect()

            asyncio.run(work())
        except Exception as exc:
            with _LOG_LOCK:
                print(f"  {cb.paint('number source stopped', cb.Palette.CLAY)} "
                      f"{cb.paint(type(exc).__name__ + ': ' + str(exc)[:160], cb.Palette.MUTED)}")
        finally:
            for _ in range(max(1, workers)):
                feed.put(None)

    threading.Thread(target=produce, daemon=True).start()
    return feed, stop


def run_numbers(numbers_file, password, xlsx_path="", engine="auto", limit=0, start=1,
                retries=1, delay=0, redo=False, show=False, twofa=False, dry_run=False,
                workers=0, feeder=None):
    cfg = cb.load_config()
    if xlsx_path:
        cfg["xlsx_path"] = xlsx_path
    cfg["engine"] = engine or "auto"
    cfg["xlsx"] = True
    cfg["confirm_mode"] = "landed"
    cfg["show"] = bool(show)
    cfg["twofa_enroll"] = bool(twofa)
    cb.apply_runtime(cfg)

    state = load_state(state_path())
    xlsx = cb.asset_path(cfg.get("xlsx_path", "exports/accounts.xlsx"))
    requested_workers = int(workers or 0)
    workers = max(1, requested_workers or auto_workers())

    if feeder is not None:
        numbers, pending = [], []
    else:
        numbers = load_numbers(numbers_file)
        pending = []
        for index, number in enumerate(numbers, 1):
            if index < start:
                continue
            if not redo and (state.get(number) or {}).get("uid"):
                continue
            pending.append(number)

    heading("run")
    print(hr())
    if feeder is not None:
        kv("numbers", f"auto · vexnum bot · {limit} wanted")
    else:
        kv("file", short(numbers_file))
        kv("numbers", f"{len(numbers)} in file · {len(pending)} to run")
    kv("workbook", f"{cb.xlsx_count(xlsx)} rows · {short(xlsx)}")
    kv("state", f"{len([r for r in state.values() if r.get('uid')])} done · {STATE_NAME}")
    kv("engine", cb.choose_engine(cfg))
    kv("workers", f"{workers} parallel" + (" (auto)" if not requested_workers else ""))
    kv("confirm", "off (landed only)")
    if dry_run:
        print(hr())
        for number in pending[:10]:
            kv("next", number)
        if len(pending) > 10:
            kv("...", f"{len(pending) - 10} more")
        return {"made": 0, "failed": 0, "attempts": 0, "seconds": 0, "xlsx": xlsx}

    shared = bool(password)
    kv("password", "shared" if shared else "random per account")
    print(hr())

    counters = {"made": 0, "failed": 0, "attempts": 0}
    started = time.time()
    if feeder is not None:
        work = feeder
        total = limit
    else:
        cap = limit or len(pending)
        work = queue.Queue()
        for number in pending[:cap]:
            work.put(number)
        total = work.qsize()
        for _ in range(workers):
            work.put(None)
    stop = threading.Event()
    ensure_log_patch()

    def worker(wid):
        _TLS.tag = f"  {cb.paint(f'w{wid}', cb.Palette.MUTED)} "
        while not stop.is_set():
            number = work.get()
            if number is None:
                return
            with _LOG_LOCK:
                print()
                done_count = counters["made"] + counters["failed"]
                print(f"{_TLS.tag} {cb.paint(number, cb.Palette.BONE)}"
                      f"  {cb.paint(f'{min(done_count + 1, total)}/{total}', cb.Palette.MUTED)}")
            for attempt in range(1, max(1, retries) + 1):
                with _LOG_LOCK:
                    counters["attempts"] += 1
                mailbox = cb.ManualMail(number)
                first, last, sex, dob = cb.pick_identity()
                account_password = password or cb.random_password()
                with _LOG_LOCK:
                    print(_TLS.tag + cb.field("identity", f"{first} {last} · attempt {attempt}"))
                try:
                    uid, status, cookies = cb.register_account(
                        mailbox, account_password, first, last, sex, dob,
                        interactive=False, confirm_mode="landed",
                        engine=cfg.get("engine", "auto"),
                    )
                except Exception as exc:
                    uid, status, cookies = "", "failed", {}
                    with _LOG_LOCK:
                        print(f"  {cb.paint('error', cb.Palette.CLAY)} "
                              f"{cb.paint(type(exc).__name__ + ': ' + str(exc)[:160], cb.Palette.MUTED)}")
                record = {
                    "number": number,
                    "uid": str(uid or ""),
                    "pass": account_password,
                    "status": status,
                    "ts": int(time.time()),
                }
                with _LOG_LOCK:
                    if uid:
                        cb.save_account(mailbox, account_password, first, last, uid, status, cookies, cfg)
                        save_state(state_path(), record)
                        counters["made"] += 1
                    else:
                        save_state(state_path(), record)
                        counters["failed"] += 1
                if uid:
                    break
                if attempt < retries:
                    wait = min(60, 15 * attempt)
                    with _LOG_LOCK:
                        print(f"  {cb.paint('backoff', cb.Palette.MUTED)} {wait}s then retry")
                    stop.wait(wait)
            stop.wait(delay if delay else random.uniform(1, 3))

    threads = [threading.Thread(target=worker, args=(index,), daemon=True)
               for index in range(1, workers + 1)]
    for thread in threads:
        thread.start()
    try:
        for thread in threads:
            while thread.is_alive():
                thread.join(0.4)
    except KeyboardInterrupt:
        stop.set()
        with _LOG_LOCK:
            print(f"\n  {cb.paint('interrupted · finishing open accounts', cb.Palette.MUTED)}")
        for thread in threads:
            thread.join()

    made, failed, attempts = counters["made"], counters["failed"], counters["attempts"]
    elapsed = max(1, int(time.time() - started))
    print()
    print(hr())
    print("  " + cb.paint("●", cb.Palette.MOSS) + "  "
          + cb.paint(f"{made} made", cb.Palette.BONE)
          + cb.paint(f" · {failed} failed · {attempts} attempts · {elapsed}s"
                     f" · {round(made / elapsed * 60, 1)}/min", cb.Palette.MUTED))
    kv("records", short(xlsx))
    return {"made": made, "failed": failed, "attempts": attempts, "seconds": elapsed, "xlsx": xlsx}


# ------------------------------------------------------------------ menu
def menu_view_xlsx(prefs):
    cfg = cb.load_config()
    target = cb.asset_path(prefs.get("xlsx_path") or cfg.get("xlsx_path", "exports/accounts.xlsx"))
    rows = cb.xlsx_read(target)
    heading("records")
    print(hr())
    kv("workbook", short(target))
    kv("rows", max(0, len(rows) - 1))
    print(hr())
    if len(rows) <= 1:
        print("  " + cb.paint("no records yet", cb.Palette.DIM, cb.Palette.MUTED))
        return
    for row in rows[1:][-8:]:
        cells = [str(value) for value in row] + [""] * 4
        uid, password, twofa, cookie = cells[:4]
        cookie = (cookie[:32] + "…") if len(cookie) > 33 else cookie
        print(f"  {cb.paint(f'{uid:<17}', cb.Palette.BONE)}"
              f" {cb.paint(f'{password:<15}', cb.Palette.SAND)}"
              f" {cb.paint(f'{(twofa or chr(45)):<8}', cb.Palette.MUTED)}"
              f" {cb.paint(cookie, cb.Palette.DIM, cb.Palette.MUTED)}")


def menu_settings(prefs):
    while True:
        heading("settings")
        print(hr())
        kv("numbers", short(prefs.get("numbers") or "not set"))
        kv("xlsx", short(prefs.get("xlsx_path") or "(config default)"))
        kv("engine", str(prefs.get("engine") or "auto"))
        kv("retries", prefs.get("retries", 1))
        kv("workers", prefs.get("workers") or f"auto ({auto_workers()})")
        kv("delay", f"{prefs.get('delay')}s" if prefs.get("delay") else "random 4-9s")
        kv("2fa", "on" if prefs.get("twofa") else "off")
        kv("browser", "visible" if prefs.get("show") else "headless")
        print(hr())
        print()
        item(1, "numbers file", "path to the phone list")
        item(2, "xlsx path", "workbook output")
        item(3, "retries", "attempts per number")
        item(4, "delay", "pause between accounts")
        item(5, "engine", "auto / chrome / firefox")
        item(6, "2fa", "generate a secret per account")
        item(7, "browser", "visible or headless")
        item(8, "workers", "parallel browsers (0 = auto)")
        item(0, "back")
        print()
        pick = prompt("choose")
        if pick is None:
            save_prefs(prefs)
            return
        if pick == "1":
            prefs["numbers"] = prompt("numbers file", prefs.get("numbers") or "")
        elif pick == "2":
            prefs["xlsx_path"] = prompt("xlsx path", prefs.get("xlsx_path") or "")
        elif pick == "3":
            prefs["retries"] = prompt_int("retries per number", int(prefs.get("retries", 1)), 1, 6)
        elif pick == "4":
            prefs["delay"] = prompt_int("delay seconds (0 = random)", int(prefs.get("delay", 0)), 0, 600)
        elif pick == "5":
            order = ["auto", "chrome", "firefox"]
            current = str(prefs.get("engine") or "auto")
            prefs["engine"] = order[(order.index(current) + 1) % len(order)] if current in order else "auto"
        elif pick == "6":
            prefs["twofa"] = not bool(prefs.get("twofa"))
        elif pick == "7":
            prefs["show"] = not bool(prefs.get("show"))
        elif pick == "8":
            prefs["workers"] = prompt_int("parallel workers (0 = auto)", int(prefs.get("workers", 0)), 0, 12)
        elif pick in ("0", "q", ""):
            save_prefs(prefs)
            return
        save_prefs(prefs)


def next_pending(prefs):
    numbers_file = prefs.get("numbers") or ""
    if not numbers_file or not os.path.exists(numbers_file):
        return ""
    state = load_state(state_path())
    for number in load_numbers(numbers_file):
        if not (state.get(number) or {}).get("uid"):
            return number
    return ""


def manual_account(prefs):
    heading("manual account")
    print(hr())
    number = prompt("number", next_pending(prefs))
    if not number:
        print(f"  {cb.paint('no number given', cb.Palette.CLAY)}")
        return
    digits = "".join(ch for ch in number if ch.isdigit())
    if len(digits) < 7:
        print(f"  {cb.paint('not a valid number', cb.Palette.CLAY)}")
        return
    number = "+" + digits
    default_first, default_last, sex, dob = cb.pick_identity()
    first = prompt("first name", default_first)
    last = prompt("last name", default_last)
    password = prompt("password", cb.random_password())
    identity = f"{first} {last}"

    cfg = cb.load_config()
    cfg["xlsx"] = True
    cfg["confirm_mode"] = "landed"
    cfg["show"] = bool(prefs.get("show"))
    cfg["engine"] = prefs.get("engine", "auto")
    cfg["twofa_enroll"] = bool(prefs.get("twofa"))
    cb.apply_runtime(cfg)
    print(hr())
    kv("number", number)
    kv("name", identity)
    kv("password", password)
    print(hr())

    mailbox = cb.ManualMail(number)
    try:
        uid, status, cookies = cb.register_account(
            mailbox, password, first, last, sex, dob,
            interactive=False, confirm_mode="landed",
            engine=cfg.get("engine", "auto"),
        )
    except Exception as exc:
        uid, status, cookies = "", "failed", {}
        print(f"  {cb.paint('error', cb.Palette.CLAY)} "
              f"{cb.paint(type(exc).__name__ + ': ' + str(exc)[:160], cb.Palette.MUTED)}")
    save_state(state_path(), {
        "number": number,
        "uid": str(uid or ""),
        "pass": password,
        "status": status,
        "ts": int(time.time()),
    })
    if uid:
        cb.save_account(mailbox, password, first, last, uid, status, cookies, cfg)
    else:
        print("  " + cb.paint("●", cb.Palette.CLAY) + "  "
              + cb.paint("no account landed", cb.Palette.MUTED))
    return uid


def menu():
    prefs = load_prefs()
    while True:
        os.system("clear")
        state = load_state(state_path())
        done = sum(1 for record in state.values() if record.get("uid"))
        cfg = cb.load_config()
        xlsx = cb.asset_path(prefs.get("xlsx_path") or cfg.get("xlsx_path", "exports/accounts.xlsx"))
        numbers = prefs.get("numbers") or ""
        engine = cb.choose_engine(prefs)
        ready = cb.chrome_ready() if engine == "chrome" else cb.firefox_ready()
        brand()
        print(hr())
        if numbers and os.path.exists(numbers):
            total = len(load_numbers(numbers))
            kv("numbers", f"{max(0, total - done)} to run · {os.path.basename(numbers)}")
        else:
            kv("numbers", "no file · pick one in settings")
        kv("workbook", f"{cb.xlsx_count(xlsx)} rows · {os.path.basename(xlsx)}")
        kv("records", f"{done} numbers done")
        kv("engine", f"{engine} · {'ready' if ready else 'driver missing'}")
        print(hr())
        print()
        item(1, "start run", "create accounts · password · count")
        item(2, "manual", "one account · name · password")
        item(3, "records", "view the xlsx workbook")
        item(4, "2fa code", "generate from a base32 secret")
        item(5, "settings", "paths · retries · engine")
        item(0, "exit")
        print()
        pick = prompt("select")
        if pick is None:
            return
        if pick == "1":
            mode = prompt("mode · 1 auto number (vexnum)  2 numbers file", "2")
            worker_count = max(1, int(prefs.get("workers") or 0) or auto_workers())
            if mode == "1":
                limit = prompt_int("how many accounts", 2, 1, 500)
                password = ask_password()
                feed, stop = number_feeder(limit, workers=worker_count)
                try:
                    run_numbers(
                        "", password,
                        xlsx_path=prefs.get("xlsx_path", ""),
                        engine=prefs.get("engine", "auto"),
                        limit=limit,
                        retries=int(prefs.get("retries", 1)),
                        workers=worker_count,
                        delay=float(prefs.get("delay", 0) or 0),
                        show=bool(prefs.get("show")),
                        twofa=bool(prefs.get("twofa")),
                        feeder=feed,
                    )
                finally:
                    stop.set()
                cb.press_enter()
                continue
            path = numbers
            if not path or not os.path.exists(path):
                path = prompt("numbers file", path)
            if not path or not os.path.exists(path):
                print(f"  {cb.paint('file not found', cb.Palette.CLAY)} {path}")
                cb.press_enter()
                continue
            prefs["numbers"] = path
            save_prefs(prefs)
            limit = prompt_int("how many accounts (0 = all)", 0, 0, 10000)
            password = ask_password()
            run_numbers(
                path, password,
                xlsx_path=prefs.get("xlsx_path", ""),
                engine=prefs.get("engine", "auto"),
                limit=limit,
                retries=int(prefs.get("retries", 1)),
                workers=worker_count,
                delay=float(prefs.get("delay", 0) or 0),
                show=bool(prefs.get("show")),
                twofa=bool(prefs.get("twofa")),
            )
            cb.press_enter()
        elif pick == "2":
            manual_account(prefs)
            cb.press_enter()
        elif pick == "3":
            menu_view_xlsx(prefs)
            cb.press_enter()
        elif pick == "4":
            cb.totp_tool(cb.load_config())
            cb.press_enter()
        elif pick == "5":
            menu_settings(prefs)
        elif pick in ("0", "q", "quit", "exit"):
            print(f"  {cb.paint('bye.', cb.Palette.MUTED)}")
            return


# ------------------------------------------------------------------ cli
def cli():
    parser = argparse.ArgumentParser(
        description="create facebook accounts one by one from a phone-number file")
    parser.add_argument("numbers", nargs="?", help="path to a file with one phone number per line")
    parser.add_argument("--password", default="", help="shared password (asked if omitted)")
    parser.add_argument("--xlsx-path", default="", help="workbook path override")
    parser.add_argument("--engine", choices=["auto", "chrome", "firefox"], default="")
    parser.add_argument("--proxy", default="", help="http/socks proxy for the browser, host:port")
    parser.add_argument("--proxy-file", default="", help="file of scheme://host:port proxies, rotated")
    parser.add_argument("--2fa", dest="twofa", action="store_true", help="generate a 2fa secret per account")
    parser.add_argument("--limit", type=int, default=0, help="stop after N accounts (0 = all)")
    parser.add_argument("--start", type=int, default=1, help="1-based index in the file to begin at")
    parser.add_argument("--retries", type=int, default=1, help="attempts per number (1 = no retry)")
    parser.add_argument("--workers", type=int, default=0, help="parallel browsers (0 = auto from ram/cpu)")
    parser.add_argument("--delay", type=float, default=0, help="fixed pause between accounts (default random 4-9s)")
    parser.add_argument("--redo", action="store_true", help="redo numbers already recorded as done")
    parser.add_argument("--show", action="store_true", help="show the browser window")
    parser.add_argument("--dry-run", action="store_true", help="parse the file and print the plan only")
    args = parser.parse_args()
    if not args.numbers:
        parser.error("numbers file required (run with no arguments for the menu)")

    if args.proxy:
        cb.PROXY = args.proxy.strip()
    if args.proxy_file:
        with open(args.proxy_file, "r", encoding="utf-8") as handle:
            cb.PROXY_POOL.extend(line.strip() for line in handle
                                 if line.strip() and not line.startswith("#"))

    password = args.password or ("" if args.dry_run else ask_password())
    run_numbers(
        args.numbers, password,
        xlsx_path=args.xlsx_path,
        engine=args.engine or "auto",
        limit=args.limit,
        start=args.start,
        retries=args.retries,
        workers=args.workers,
        delay=args.delay,
        redo=args.redo,
        show=args.show,
        twofa=args.twofa,
        dry_run=args.dry_run,
    )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        cli()
    else:
        try:
            menu()
        except KeyboardInterrupt:
            print(f"\n  {cb.paint('bye.', cb.Palette.MUTED)}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
