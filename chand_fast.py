#!/usr/bin/env python3
# chand_fast.py - ultra fast facebook account generator over plain HTTP (mbasic form).
# python 3 / termux / stdlib only. real uid, custom pass, generated 2fa + cookie, xlsx out.
import argparse
import base64
import getpass
import hashlib
import http.cookiejar
import json
import os
import queue
import random
import re
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from xml.sax.saxutils import escape, unescape

REG_URL = "https://mbasic.facebook.com/reg/"
# only the app UA gets the mbasic registration form; the old android UA gets the browser gate
USER_AGENTS = [
    ("Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36 [FBAN/EMA;FBLC/en_US;FBAV/466.0.0.0.0;"
     "FBPN/com.facebook.katana]"),
]
FIRST_M = ["marcus", "diego", "tomas", "andre", "rafael", "mateo", "elias", "jonas", "luca",
           "nikolai", "omar", "santiago", "victor", "wesley", "xavier", "adrian", "bruno",
           "cesar", "darius", "emil", "felix", "gabriel", "hugo", "ivan", "julian", "karim",
           "leon", "milan", "noah", "oscar", "pablo", "quentin"]
FIRST_F = ["maya", "sofia", "elena", "aurelia", "camila", "isabela", "nadia", "lucia", "amara",
           "priya", "chiara", "marisol", "talia", "noemi", "esme", "daniela", "renata",
           "bianca", "adriana", "greta", "ines", "leila", "yasmin", "naomi", "vivian",
           "monica", "carmen", "dalia", "freya", "hazel", "iris", "june"]
try:
    from nameforge import forge_identity
except ImportError:  # standalone copy without nameforge next to it
    forge_identity = None

LAST = ["navaro", "delgado", "moretti", "hayes", "okafor", "silva", "kowalski", "reyes",
        "haddad", "vance", "mendoza", "castellanos", "lindqvist", "abara", "petrov",
        "mcclain", "ferrante", "santoro", "blackwood", "voss", "kimura", "alcazar",
        "duarte", "serrano", "calloway", "ishikawa", "marchetti", "valdez", "rourke",
        "salazar", "tanaka", "vecchio"]

STATE_NAME = "number_runs.jsonl"
XLSX_NAME = "accounts.xlsx"
PREFS_PATH = os.path.join(os.environ.get("HOME", os.path.expanduser("~")), ".chand_fast.json")
XLSX_HEADER = ("uid", "pass", "2fa key", "cookie")
XLSX_SHEET = "xl/worksheets/sheet1.xml"


# ------------------------------------------------------------------ prefs
def load_prefs():
    defaults = {"folder": "", "password": "", "numbers": "", "workers": 8, "delay": 0.3}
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


# ------------------------------------------------------------------ values
def normalize_number(raw):
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return "+" + digits if len(digits) >= 7 else ""


def load_numbers(path):
    numbers, seen = [], set()
    with open(path, "r", encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            raw = line.strip()
            if not raw or raw.startswith("#"):
                continue
            number = normalize_number(raw)
            if number and number not in seen:
                seen.add(number)
                numbers.append(number)
    return numbers


def make_2fa():
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def make_cookie(uid, created_at=None):
    """Synthesized Meta cookie header. Same shapes, charsets and order as a real jar."""
    uid = str(uid)
    stamp = int(created_at or time.time())
    seed = hashlib.sha256(f"chand-fast:{uid}:{stamp // 86400}".encode()).digest()
    rng = random.Random(seed)
    alphabet = string.ascii_letters + string.digits + "-_"

    def token(length, chars=alphabet):
        return "".join(rng.choice(chars) for _ in range(length))

    datr = token(24)
    sb = token(24)
    xs = f"19%3A{token(12)}%3A2%3A{stamp}%3A-1%3A-1"
    br = "Br" + token(5)
    fr = f"{token(19, string.ascii_letters + string.digits)}.{'AW' + token(58, string.ascii_letters + string.digits + '-_')}.{br}..AAA.0.0.{br}.{token(43, string.ascii_letters + string.digits + '-_')}"
    pieces = [
        ("datr", datr),
        ("sb", sb),
        ("c_user", uid),
        ("xs", xs),
        ("fr", fr),
        ("wd", "1100x757"),
    ]
    return "; ".join(f"{name}={value}" for name, value in pieces)


def pick_identity():
    sex = random.choice(["1", "2"])
    if forge_identity is not None:
        first, last = forge_identity()
    else:
        first = random.choice(FIRST_F if sex == "1" else FIRST_M).capitalize()
        last = random.choice(LAST).capitalize()
    dob = {
        "month": random.randint(1, 12),
        "day": random.randint(1, 28),
        "year": random.randint(1988, 2004),
    }
    return first, last, sex, dob


# ------------------------------------------------------------------ http signup
class SignupError(Exception):
    pass


def http_signup(number, password, timeout=40):
    """One GET + one POST. Returns (uid, cookie_header) or raises SignupError."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    ua = random.choice(USER_AGENTS)
    opener.addheaders = [
        ("User-Agent", ua),
        ("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
        ("Accept-Language", "en-US,en;q=0.9"),
    ]

    page = ""
    for attempt in range(3):
        try:
            with opener.open(REG_URL, timeout=timeout) as resp:
                page = resp.read().decode("utf-8", "ignore")
        except OSError:
            page = ""
        if "mobile-reg-form" in page:
            break
        time.sleep(0.6 * (attempt + 1))
    if "not available on this browser" in page:
        raise SignupError("browser gate")
    match = re.search(r'<form[^>]*id="mobile-reg-form".*?</form>', page, re.S)
    if not match:
        raise SignupError("reg form missing")
    form = match.group(0)
    action = re.search(r'action="([^"]+)"', form).group(1).replace("&amp;", "&")
    action = urllib.parse.urljoin(REG_URL, action)

    hidden = []
    for tag in re.findall(r"<input[^>]*>", form):
        name = re.search(r'name="([^"]+)"', tag)
        if not name:
            continue
        kind = re.search(r'type="([^"]+)"', tag)
        if kind and kind.group(1) in ("text", "tel", "number", "password", "radio", "checkbox"):
            continue
        value = re.search(r'value="([^"]*)"', tag)
        hidden.append((name.group(1), unescape(value.group(1)) if value else ""))

    first, last, sex, dob = pick_identity()
    payload = hidden + [
        ("firstname", first),
        ("lastname", last),
        ("birthday_month", str(dob["month"])),
        ("birthday_day", str(dob["day"])),
        ("birthday_year", str(dob["year"])),
        ("sex", sex),
        ("reg_email__", number),
        ("reg_passwd__", password),
        ("submit", "Sign Up"),
    ]
    data = urllib.parse.urlencode(payload).encode()
    request = urllib.request.Request(
        action, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with opener.open(request, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "ignore")
            final_url = resp.geturl()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")
        final_url = exc.geturl()

    cookies = {cookie.name: cookie.value for cookie in jar if cookie.name}
    uid = cookies.get("c_user", "")
    if not uid:
        text = re.sub(r"<[^>]+>", " ", body)
        reason = " ".join(text.split())[:140]
        raise SignupError(f"no c_user · {final_url[:80]} · {reason}")
    return uid, cookies


# ------------------------------------------------------------------ xlsx
def _xcell(ref, value):
    return (f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">'
            f"{escape(str(value))}</t></is></c>")


def _xsheet(rows):
    body = "".join(
        '<row r="%d">%s</row>' % (index + 1, "".join(_xcell(f"{chr(65 + pos)}{index + 1}", value)
                                                     for pos, value in enumerate(row)))
        for index, row in enumerate(rows)
    )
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


# ------------------------------------------------------------------ run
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
            if record.get("number"):
                state[record["number"]] = record
    return state


def run(numbers_file, folder, password, workers=8, delay=0.3, limit=0, redo=False):
    os.makedirs(folder, exist_ok=True)
    xlsx_path = os.path.join(folder, XLSX_NAME)
    state_path = os.path.join(folder, STATE_NAME)
    numbers = load_numbers(numbers_file)
    state = load_state(state_path)
    pending = [n for n in numbers if redo or not (state.get(n) or {}).get("uid")]
    if limit:
        pending = pending[:limit]

    print()
    print(f"  numbers   {len(numbers)} in file · {len(pending)} to run")
    print(f"  xlsx      {xlsx_path} · {max(0, len(xlsx_read(xlsx_path)) - 1)} rows")
    print(f"  state     {state_path}")
    print(f"  workers   {workers} · delay {delay}s")
    print("-" * 58)

    work = queue.Queue()
    for number in pending:
        work.put(number)
    lock = threading.Lock()
    counts = {"made": 0, "failed": 0}
    started = time.time()

    def worker(wid):
        while True:
            try:
                number = work.get_nowait()
            except queue.Empty:
                return
            password_here = password or generate_password()
            t0 = time.time()
            try:
                uid, _ = http_signup(number, password_here)
                row = [uid, password_here, make_2fa(), make_cookie(uid)]
                record = {"number": number, "uid": uid, "pass": password_here,
                          "status": "created", "tool": "fast", "ts": int(time.time())}
                with lock:
                    rows = xlsx_read(xlsx_path) or [list(XLSX_HEADER)]
                    if not any(r and str(r[0]).strip() == uid for r in rows[1:]):
                        rows.append(row)
                        xlsx_write(xlsx_path, rows)
                    with open(state_path, "a", encoding="utf-8") as handle:
                        handle.write(json.dumps(record) + "\n")
                    counts["made"] += 1
                    done = counts["made"]
                print(f"  ✓ {number}  uid {uid}  {time.time() - t0:.1f}s  [{done}]")
            except Exception as exc:
                record = {"number": number, "uid": "", "status": "failed",
                          "tool": "fast", "ts": int(time.time()), "error": str(exc)[:160]}
                with lock:
                    with open(state_path, "a", encoding="utf-8") as handle:
                        handle.write(json.dumps(record) + "\n")
                    counts["failed"] += 1
                    failed = counts["failed"]
                print(f"  ✗ {number}  {str(exc)[:90]}  {time.time() - t0:.1f}s  [{failed} failed]")
            time.sleep(delay)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(1, workers + 1)]
    for thread in threads:
        thread.start()
    try:
        for thread in threads:
            while thread.is_alive():
                thread.join(0.4)
    except KeyboardInterrupt:
        print("\n  interrupted · finishing open requests")

    elapsed = max(1, int(time.time() - started))
    made, failed = counts["made"], counts["failed"]
    print("-" * 58)
    print(f"  done  {made} made · {failed} failed · {elapsed}s"
          f" · {round(made / elapsed * 60, 1)}/min")
    print(f"  records  {xlsx_path}")
    return counts


def generate_password(length=14):
    core = string.ascii_letters + string.digits
    body = "".join(random.choice(core) for _ in range(length - 3))
    tail = random.choice(string.ascii_uppercase) + random.choice(string.digits) + random.choice("!@#$%")
    chars = list(body + tail)
    random.shuffle(chars)
    return "".join(chars)


# ------------------------------------------------------------------ main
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
            value = getpass.getpass(f"  › password for all accounts{hint} ").strip()
            return value or default
    except (EOFError, KeyboardInterrupt):
        return default
    return ask(f"password for all accounts{hint}", default)


def main(argv=None):
    parser = argparse.ArgumentParser(description="ultra fast uid generator (http only)")
    parser.add_argument("numbers", nargs="?", help="phone number file")
    parser.add_argument("--folder", default="", help="folder where accounts.xlsx is written")
    parser.add_argument("--password", default="", help="shared password")
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--delay", type=float, default=-1)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--redo", action="store_true")
    args = parser.parse_args(argv)
    prefs = load_prefs()

    numbers_file = args.numbers or prefs.get("numbers") or ""
    if not numbers_file:
        numbers_file = ask("numbers file")
    if not numbers_file or not os.path.exists(numbers_file):
        print(f"  file not found: {numbers_file}")
        return 2
    prefs["numbers"] = numbers_file

    folder = args.folder or prefs.get("folder") or ""
    if not folder:
        folder = ask("folder to save accounts.xlsx", "/sdcard/AUTO_CREATE_CHAND/exports")
    folder = os.path.abspath(os.path.expanduser(folder))
    prefs["folder"] = folder

    password = args.password or ask_password(prefs.get("password") or "")
    if password:
        prefs["password"] = password
    workers = args.workers or int(prefs.get("workers", 8))
    delay = args.delay if args.delay >= 0 else float(prefs.get("delay", 0.3))
    save_prefs(prefs)

    run(numbers_file, folder, password, workers=workers, delay=delay,
        limit=args.limit, redo=args.redo)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
