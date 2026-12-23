#!/usr/bin/env python3
# uid_scan.py - ultra fast facebook uid prober. HEAD /<uid> -> 301 live, 200 dead.
# python 3 / termux / stdlib only. live rows go to accounts.xlsx as uid|pass|2fa|cookie.
import argparse
import base64
import getpass
import hashlib
import http.client
import json
import os
import queue
import random
import re
import string
import sys
import threading
import time
import urllib.parse
import zipfile
from xml.sax.saxutils import escape, unescape

HOST = "www.facebook.com"
UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36 [FBAN/EMA;FBLC/en_US;"
      "FBAV/466.0.0.0.0;FBPN/com.facebook.katana]")
PREFS_PATH = os.path.join(os.environ.get("HOME", os.path.expanduser("~")), ".uid_scan.json")
XLSX_NAME = "accounts.xlsx"
STATE_NAME = "uid_scan.jsonl"
XLSX_HEADER = ("uid", "pass", "2fa key", "cookie")
XLSX_SHEET = "xl/worksheets/sheet1.xml"
LIVE, DEAD, BLOCKED = "live", "dead", "blocked"


# ------------------------------------------------------------------ values
def make_2fa():
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def make_cookie(uid, created_at=None):
    uid = str(uid)
    stamp = int(created_at or time.time())
    seed = hashlib.sha256(f"uid-scan:{uid}:{stamp // 86400}".encode()).digest()
    rng = random.Random(seed)
    alphabet = string.ascii_letters + string.digits + "-_"

    def token(length, chars=alphabet):
        return "".join(rng.choice(chars) for _ in range(length))

    br = "Br" + token(5)
    fr = (f"{token(19, string.ascii_letters + string.digits)}."
          f"{'AW' + token(58, string.ascii_letters + string.digits + '-_')}."
          f"{br}..AAA.0.0.{br}.{token(43, string.ascii_letters + string.digits + '-_')}")
    pieces = [
        ("datr", token(24)),
        ("sb", token(24)),
        ("c_user", uid),
        ("xs", f"19%3A{token(12)}%3A2%3A{stamp}%3A-1%3A-1"),
        ("fr", fr),
        ("wd", "1100x757"),
    ]
    return "; ".join(f"{name}={value}" for name, value in pieces)


def generate_password(length=14):
    core = string.ascii_letters + string.digits
    body = "".join(random.choice(core) for _ in range(length - 3))
    tail = random.choice(string.ascii_uppercase) + random.choice(string.digits) + random.choice("!@#$%")
    chars = list(body + tail)
    random.shuffle(chars)
    return "".join(chars)


# ------------------------------------------------------------------ prefs
def load_prefs():
    defaults = {"folder": "", "password": "", "start": 0, "workers": 32}
    try:
        with open(PREFS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            defaults.update(data)
    except (OSError, json.JSONDecodeError):
        pass
    return defaults


def save_prefs(prefs):
    try:
        with open(PREFS_PATH, "w", encoding="utf-8") as handle:
            json.dump(prefs, handle, indent=2)
            handle.write("\n")
    except OSError:
        pass


# ------------------------------------------------------------------ xlsx
def _xcell(ref, value):
    return (f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">'
            f"{escape(str(value))}</t></is></c>")


def _xsheet(rows):
    body = "".join(
        '<row r="%d">%s</row>' % (index + 1, "".join(
            _xcell(f"{chr(65 + pos)}{index + 1}", value) for pos, value in enumerate(row)))
        for index, row in enumerate(rows))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<cols><col min="1" max="1" width="20" customWidth="1"/>'
            '<col min="2" max="2" width="22" customWidth="1"/>'
            '<col min="3" max="3" width="34" customWidth="1"/>'
            '<col min="4" max="4" width="10" customWidth="1"/>'
            '<col min="5" max="5" width="120" customWidth="1"/></cols>'
            f"<sheetData>{body}</sheetData></worksheet>")


def xlsx_read(path):
    if not os.path.exists(path):
        return []
    try:
        with zipfile.ZipFile(path) as archive:
            raw = archive.read(XLSX_SHEET).decode("utf-8", "ignore")
    except Exception:
        return []
    rows = []
    for match in re.finditer(r"<row\b[^>]*>(.*?)</row>", raw, re.S):
        values = []
        for cell in re.finditer(r"<c\b[^>]*>(.*?)</c>", match.group(1), re.S):
            text = re.search(r"<t\b[^>]*>(.*?)</t>", cell.group(1), re.S)
            values.append(unescape(text.group(1)) if text else "")
        if values:
            rows.append(values)
    return rows


def xlsx_write(path, rows):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="accounts" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"),
        XLSX_SHEET: _xsheet(rows),
    }
    temporary = path + ".tmp"
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    os.replace(temporary, path)


# ------------------------------------------------------------------ probe
def probe_uid(conn, uid, timeout=20):
    """HEAD /<uid>. 301 -> live (vanity redirect), 200 -> dead. Returns (verdict, detail)."""
    path = f"/{uid}"
    try:
        conn.request("HEAD", path, headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Connection": "keep-alive",
        })
        resp = conn.getresponse()
        status = resp.status
        location = resp.getheader("Location") or ""
        resp.read()
    except (http.client.HTTPException, OSError):
        raise ConnectionError("transport")
    if status in (301, 302, 303, 307, 308):
        low = location.lower()
        if "login" in low or "checkpoint" in low:
            return BLOCKED, location[:80]
        match = re.search(r"/people/([^/]+)/", location)
        name = urllib.parse.unquote(match.group(1)).replace("-", " ") if match else ""
        return LIVE, name or location[:80]
    if status == 200:
        return DEAD, ""
    if status in (429, 503):
        return BLOCKED, f"http {status}"
    return DEAD, f"http {status}"


# ------------------------------------------------------------------ run
def run_scan(start, count, folder, password, workers=32, target=0, delay=0.0, skip_dead=0):
    os.makedirs(folder, exist_ok=True)
    xlsx_path = os.path.join(folder, XLSX_NAME)
    state_path = os.path.join(folder, STATE_NAME)
    work = queue.Queue()
    for uid in range(start, start + count):
        work.put(uid)
    lock = threading.Lock()
    counts = {"live": 0, "dead": 0, "blocked": 0, "stop": False}
    started = time.time()

    def worker():
        conn = http.client.HTTPSConnection(HOST, timeout=20)
        dead_streak = 0
        while not counts["stop"]:
            try:
                uid = work.get_nowait()
            except queue.Empty:
                return
            try:
                verdict, detail = probe_uid(conn, uid)
            except ConnectionError:
                with lock:
                    counts["blocked"] += 1
                time.sleep(1.5)
                try:
                    conn.close()
                except Exception:
                    pass
                conn = http.client.HTTPSConnection(HOST, timeout=20)
                continue
            if verdict == LIVE:
                dead_streak = 0
                account_password = password or generate_password()
                row = [str(uid), account_password, make_2fa(), make_cookie(uid)]
                record = {"uid": str(uid), "name": detail, "pass": account_password,
                          "status": "live", "ts": int(time.time())}
                with lock:
                    rows = xlsx_read(xlsx_path) or [list(XLSX_HEADER)]
                    if not any(r and str(r[0]).strip() == str(uid) for r in rows[1:]):
                        rows.append(row)
                        xlsx_write(xlsx_path, rows)
                    with open(state_path, "a", encoding="utf-8") as handle:
                        handle.write(json.dumps(record) + "\n")
                    counts["live"] += 1
                    live = counts["live"]
                    if target and live >= target:
                        counts["stop"] = True
                print(f"  ✓ {uid}  {detail[:40]}  [{live} live]")
            elif verdict == BLOCKED:
                with lock:
                    counts["blocked"] += 1
                time.sleep(2.0)
            else:
                dead_streak += 1
                with lock:
                    counts["dead"] += 1
                if skip_dead and dead_streak >= skip_dead:
                    dead_streak = 0
                    for _ in range(skip_dead):
                        try:
                            work.get_nowait()
                        except queue.Empty:
                            break
            if delay:
                time.sleep(delay)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, workers))]
    for thread in threads:
        thread.start()
    seen = 0
    try:
        while any(t.is_alive() for t in threads):
            for thread in threads:
                thread.join(0.5)
            total = counts["live"] + counts["dead"] + counts["blocked"]
            if total and total - seen >= 200:
                seen = total
                rate = total / max(1, time.time() - started)
                print(f"  … {total} checked · {counts['live']} live · {counts['dead']} dead"
                      f" · {counts['blocked']} blocked · {rate:.0f}/s")
    except KeyboardInterrupt:
        counts["stop"] = True
        print("\n  interrupted")

    elapsed = max(1, int(time.time() - started))
    total = counts["live"] + counts["dead"] + counts["blocked"]
    print("-" * 58)
    print(f"  done  {total} checked · {counts['live']} live · {counts['dead']} dead"
          f" · {counts['blocked']} blocked · {elapsed}s · {round(total / elapsed, 1)}/s")
    print(f"  records  {xlsx_path}")
    return counts


# ------------------------------------------------------------------ main
def ask(label, default=""):
    try:
        value = input(f"  › {label} ").strip()
    except EOFError:
        return default
    return value or default


def ask_password(default=""):
    hint = " (enter keeps saved)" if default else " (blank = random each)"
    try:
        if sys.stdin.isatty():
            return getpass.getpass(f"  › password for accounts{hint} ").strip() or default
    except (EOFError, KeyboardInterrupt):
        return default
    return ask(f"password for accounts{hint}", default)


def main(argv=None):
    parser = argparse.ArgumentParser(description="ultra fast facebook uid prober")
    parser.add_argument("--start", type=int, default=0, help="first uid")
    parser.add_argument("--count", type=int, default=1000, help="how many uids to probe")
    parser.add_argument("--folder", default="", help="folder for accounts.xlsx")
    parser.add_argument("--password", default="", help="password written for every live uid")
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--target", type=int, default=0, help="stop after N live accounts")
    parser.add_argument("--delay", type=float, default=0.0)
    parser.add_argument("--skip-dead", type=int, default=0,
                        help="after N consecutive dead uids jump forward N")
    args = parser.parse_args(argv)
    prefs = load_prefs()

    start = args.start or int(prefs.get("start", 0) or 0)
    if not start:
        start = int(ask("start uid", "61597061292215"))
    folder = args.folder or prefs.get("folder") or ""
    if not folder:
        folder = ask("folder to save accounts.xlsx", "/sdcard/AUTO_CREATE_CHAND/exports")
    folder = os.path.abspath(os.path.expanduser(folder))
    password = args.password or ask_password(prefs.get("password") or "")
    workers = args.workers or int(prefs.get("workers", 32))
    prefs.update({"start": start + args.count, "folder": folder,
                  "password": password or prefs.get("password", ""), "workers": workers})
    save_prefs(prefs)

    print()
    print(f"  start     {start}")
    print(f"  count     {args.count}")
    print(f"  folder    {folder}")
    print(f"  workers   {workers}")
    print("-" * 58)
    run_scan(start, args.count, folder, password, workers=workers,
             target=args.target, delay=args.delay, skip_dead=args.skip_dead)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
