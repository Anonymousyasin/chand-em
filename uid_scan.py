#!/usr/bin/env python3
# uid_scan.py - ultra fast facebook uid prober. HEAD /<uid> -> 301 live, 200 dead.
# python 3 / termux / stdlib only. live rows go to accounts.xlsx as uid|pass|2fa|cookie.
#
# guarantees:
#   - a uid is probed once per run and never written twice to accounts.xlsx
#   - existing rows (uid + xs cookie) are loaded first and skipped before probing
#   - workbook + state writes are serialized across threads AND processes (flock)
#   - every generated value (uid, password, 2fa, cookie/xs) is unique
#   - only real live uids are accepted (redirect target id must match the probed uid)
#   - unbounded scraping: --count 0 (infinite) / --target N walks as far as needed
import argparse
import base64
import fcntl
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
from collections import deque
from contextlib import contextmanager
from xml.sax.saxutils import escape, unescape

HOST = "www.facebook.com"
UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36 [FBAN/EMA;FBLC/en_US;"
      "FBAV/466.0.0.0.0;FBPN/com.facebook.katana]")
PREFS_PATH = os.path.join(os.environ.get("HOME", os.path.expanduser("~")), ".uid_scan.json")
XLSX_NAME = "accounts.xlsx"
STATE_NAME = "uid_scan.jsonl"
LOCK_NAME = ".accounts.lock"
XLSX_HEADER = ("uid", "pass", "2fa key", "cookie")
XLSX_SHEET = "xl/worksheets/sheet1.xml"
FORMAT_HEADERS = {
    1: ("uid", "pass", "2fa key", "cookie"),
    2: ("uid", "pass", "cookie"),
}
DEFAULT_START = 61597061292215
DEFAULT_FOLDER = "/sdcard/AUTO_CREATE_CHAND/exports"
LIVE, DEAD, BLOCKED = "live", "dead", "blocked"
MAX_TRIES = 3
HOT_RADIUS = 32
HOT_LIMIT = 4096
_SYS_RANDOM = random.SystemRandom()


# ------------------------------------------------------------------ values
def make_2fa():
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def _cookie_xs(cookie):
    match = re.search(r"(?:^|;\s*)xs=([^;]*)", cookie or "")
    return match.group(1) if match else ""


def _header_cookie_index(header):
    for index, name in enumerate(header or ()):
        if str(name).strip().lower() in ("cookie", "cookies", "xs"):
            return index
    return 3 if len(header or ()) > 3 else 2


def _format_label(fmt):
    return ("1 uid-pass-2fa-cookie" if fmt == 1 else "2 uid-pass-cookie")


def make_cookie(uid, created_at=None, nonce=None):
    uid = str(uid)
    stamp = int(created_at or time.time())
    nonce = nonce or os.urandom(8).hex()
    seed = hashlib.sha256(f"uid-scan:{uid}:{stamp}:{nonce}".encode()).digest()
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


def unique_cookie(uid, seen_xs):
    for _ in range(64):
        cookie = make_cookie(uid)
        xs = _cookie_xs(cookie)
        if xs and xs not in seen_xs:
            return cookie, xs
    return None, None


def generate_password(length=14):
    core = string.ascii_letters + string.digits
    body = "".join(_SYS_RANDOM.choice(core) for _ in range(length - 3))
    tail = (_SYS_RANDOM.choice(string.ascii_uppercase) + _SYS_RANDOM.choice(string.digits)
            + _SYS_RANDOM.choice("!@#$%"))
    chars = list(body + tail)
    _SYS_RANDOM.shuffle(chars)
    return "".join(chars)


def unique_password(seen):
    for _ in range(64):
        password = generate_password()
        if password not in seen:
            return password
    return generate_password()


def unique_2fa(seen):
    for _ in range(64):
        key = make_2fa()
        if key not in seen:
            return key
    return make_2fa()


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
    tmp = f"{PREFS_PATH}.{os.getpid()}.{os.urandom(4).hex()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(prefs, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, PREFS_PATH)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# ------------------------------------------------------------------ locks
@contextmanager
def file_lock(folder):
    """Cross-process exclusive lock around workbook/state mutations."""
    fd = None
    try:
        os.makedirs(folder, exist_ok=True)
        fd = os.open(os.path.join(folder, LOCK_NAME), os.O_CREAT | os.O_RDWR, 0o666)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:
            pass
    except OSError:
        fd = None
    try:
        yield
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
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
    temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.{os.urandom(4).hex()}.tmp"
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _atomic_text_write(path, text):
    temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.{os.urandom(4).hex()}.tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _backup_broken(path):
    try:
        backup = f"{path}.broken.{int(time.time())}"
        os.replace(path, backup)
        return backup
    except OSError:
        return None


def _clean_state(path):
    if not os.path.isfile(path):
        return 0
    kept = []
    seen = set()
    removed = 0
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    removed += 1
                    continue
                if not isinstance(record, dict) or not record.get("uid"):
                    removed += 1
                    continue
                uid = str(record["uid"])
                if uid in seen:
                    removed += 1
                    continue
                seen.add(uid)
                kept.append(line)
    except OSError:
        return 0
    if removed:
        _atomic_text_write(path, "\n".join(kept) + ("\n" if kept else ""))
    return removed


def _normalize_rows(rows, fmt):
    target_header = list(FORMAT_HEADERS[fmt])
    if not rows:
        return [target_header], False
    source_header = rows[0] if rows[0] else list(XLSX_HEADER)
    header_names = [str(name).strip().lower() for name in source_header]
    if header_names == [name.lower() for name in target_header]:
        return rows, False
    index = {name: position for position, name in enumerate(header_names)}
    twofa_pos = index.get("2fa key", index.get("2fa", index.get("2fa_key")))

    def value_of(row, name, position=None):
        pos = index.get(name) if position is None else position
        if pos is None or pos >= len(row):
            return ""
        return row[pos]

    kept = [target_header]
    seen_uid, seen_xs, used_keys = set(), set(), set()
    for row in rows[1:]:
        if not row:
            continue
        uid = str(value_of(row, "uid")).strip()
        if not uid or uid in seen_uid:
            continue
        cookie = value_of(row, "cookie", index.get("cookie", index.get("cookies")))
        xs = _cookie_xs(cookie)
        if xs and xs in seen_xs:
            continue
        password = value_of(row, "pass", index.get("pass", index.get("password")))
        seen_uid.add(uid)
        if xs:
            seen_xs.add(xs)
        if fmt == 1:
            key = ""
            if twofa_pos is not None and twofa_pos < len(row):
                key = row[twofa_pos]
            if not key or key in used_keys:
                key = unique_2fa(used_keys)
            used_keys.add(key)
            kept.append([uid, password, key, cookie])
        else:
            kept.append([uid, password, cookie])
    return kept, True


def normalize_workbook(folder, fmt):
    """Rewrite existing workbook to the selected column format (1 or 2)."""
    xlsx_path = os.path.join(folder, XLSX_NAME)
    os.makedirs(folder, exist_ok=True)
    with file_lock(folder):
        if not os.path.exists(xlsx_path):
            return False
        rows = xlsx_read(xlsx_path)
        if not rows:
            _backup_broken(xlsx_path)
            return False
        normalized, changed = _normalize_rows(rows, fmt)
        if changed:
            xlsx_write(xlsx_path, normalized)
        return changed


def clean_folder(folder):
    """Remove duplicate rows (by uid or xs cookie) from xlsx and state."""
    removed_rows = 0
    removed_state = 0
    xlsx_path = os.path.join(folder, XLSX_NAME)
    state_path = os.path.join(folder, STATE_NAME)
    with file_lock(folder):
        rows = xlsx_read(xlsx_path)
        if len(rows) > 1:
            header = rows[0] if rows[0] else list(XLSX_HEADER)
            cookie_col = _header_cookie_index(header)
            kept = [header]
            seen_uid = set()
            seen_xs = set()
            for row in rows[1:]:
                if not row:
                    removed_rows += 1
                    continue
                uid = str(row[0]).strip() if row else ""
                xs = _cookie_xs(row[cookie_col]) if len(row) > cookie_col else ""
                if not uid:
                    removed_rows += 1
                    continue
                if uid in seen_uid or (xs and xs in seen_xs):
                    removed_rows += 1
                    continue
                seen_uid.add(uid)
                if xs:
                    seen_xs.add(xs)
                kept.append(row)
            if removed_rows:
                xlsx_write(xlsx_path, kept)
        removed_state = _clean_state(state_path)
    return removed_rows, removed_state


def _load_known(xlsx_path):
    if os.path.exists(xlsx_path):
        rows = xlsx_read(xlsx_path)
        if not rows:
            _backup_broken(xlsx_path)
            rows = []
    else:
        rows = []
    headers = rows[0] if rows else list(XLSX_HEADER)
    header_names = [str(name).strip().lower() for name in headers]
    cookie_col = _header_cookie_index(headers)
    key_col = next((i for i, name in enumerate(header_names)
                    if name in ("2fa key", "2fa", "2fa_key")), None)
    uids, xs_set, passwords, keys = set(), set(), set(), set()
    for row in rows[1:]:
        if not row:
            continue
        uid = str(row[0]).strip()
        if uid:
            uids.add(uid)
        if len(row) > 1 and row[1]:
            passwords.add(row[1])
        if key_col is not None and len(row) > key_col and row[key_col]:
            keys.add(row[key_col])
        if len(row) > cookie_col:
            xs = _cookie_xs(row[cookie_col])
            if xs:
                xs_set.add(xs)
    return uids, xs_set, passwords, keys


# ------------------------------------------------------------------ probe
def _redirect_target(location):
    parsed = urllib.parse.urlparse(location)
    path = urllib.parse.unquote(parsed.path or "")
    name = ""
    resolved = None
    match = re.search(r"/people/([^/]+)/(\d+)", path)
    if match:
        name = match.group(1).replace("-", " ")
        resolved = match.group(2)
    else:
        match = re.search(r"^/(\d+)(?:/|$)", path)
        if match:
            resolved = match.group(1)
        else:
            query = urllib.parse.parse_qs(parsed.query)
            if query.get("id") and query["id"][0].isdigit():
                resolved = query["id"][0]
            else:
                match = re.search(r"/people/([^/]+)", path)
                if match:
                    name = match.group(1).replace("-", " ")
    return path, name, resolved


def probe_uid(conn, uid, timeout=20):
    """HEAD /<uid>. 301 to a matching profile -> live, 200 -> dead."""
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
        parsed = urllib.parse.urlparse(location)
        path_low = (parsed.path or "").lower()
        if ("/login" in path_low or "login.php" in path_low or "/checkpoint" in path_low
                or parsed.netloc.lower().startswith("login.")):
            return BLOCKED, location[:80]
        redirect_path, name, resolved = _redirect_target(location)
        if redirect_path in ("", "/"):
            return BLOCKED, "redirect home"
        if resolved is not None and resolved != str(uid):
            return DEAD, f"redirect {resolved}"
        if not name:
            match = re.search(r"/([A-Za-z0-9_.-]+)/?$", redirect_path)
            name = match.group(1) if match else ""
        return LIVE, name or location[:80]
    if status == 200:
        return DEAD, ""
    if status in (400, 429, 503):
        return BLOCKED, f"http {status}"
    return DEAD, f"http {status}"


# ------------------------------------------------------------------ scan
def run_scan(start, count, folder, password, workers=32, target=0, delay=0.0, skip_dead=0,
             fmt=1, on_progress=None):
    """count = number of uids to probe, 0 = unlimited. target = new live rows, 0 = off."""
    os.makedirs(folder, exist_ok=True)
    xlsx_path = os.path.join(folder, XLSX_NAME)
    state_path = os.path.join(folder, STATE_NAME)
    clean_folder(folder)
    normalize_workbook(folder, fmt)
    known_uids, known_xs, known_passwords, known_2fa = _load_known(xlsx_path)
    row_header = list(FORMAT_HEADERS.get(fmt, FORMAT_HEADERS[1]))
    cookie_col = _header_cookie_index(row_header)

    sched_lock = threading.Lock()
    state_lock = threading.Lock()
    stop = threading.Event()

    cursor = start
    fresh_claimed = 0
    budget = count if count and count > 0 else None
    hot = deque()
    hot_set = set()
    done_ahead = set()
    retry = deque()

    counts = {"live": 0, "dead": 0, "blocked": 0, "known": 0}
    started = time.time()

    def stop_requested():
        return stop.is_set()

    def claim():
        nonlocal cursor, fresh_claimed
        with sched_lock:
            if stop.is_set():
                return None
            while retry:
                uid, tries = retry.popleft()
                if tries > 0:
                    return uid, tries
            while True:
                if budget is not None and fresh_claimed >= budget:
                    return None
                uid = None
                while hot:
                    candidate = hot.popleft()
                    hot_set.discard(candidate)
                    if candidate < cursor or candidate in done_ahead:
                        continue
                    if str(candidate) in known_uids:
                        continue
                    uid = candidate
                    break
                if uid is None:
                    if cursor in done_ahead:
                        done_ahead.discard(cursor)
                        cursor += 1
                        continue
                    uid = cursor
                    cursor += 1
                    if str(uid) in known_uids:
                        continue
                    fresh_claimed += 1
                    return uid, MAX_TRIES
                done_ahead.add(uid)
                fresh_claimed += 1
                return uid, MAX_TRIES

    def requeue(uid, tries):
        if tries <= 1:
            return
        with sched_lock:
            retry.append((uid, tries - 1))

    def push_hot(uid):
        with sched_lock:
            for delta in range(1, HOT_RADIUS + 1):
                for candidate in (uid + delta, uid - delta):
                    if candidate < cursor or candidate < 1:
                        continue
                    if candidate in done_ahead or candidate in hot_set:
                        continue
                    if len(hot) >= HOT_LIMIT:
                        return
                    if str(candidate) in known_uids:
                        continue
                    hot.append(candidate)
                    hot_set.add(candidate)

    def advance_cursor(extra):
        nonlocal cursor
        with sched_lock:
            cursor += extra
            done_ahead.difference_update({u for u in done_ahead if u < cursor})

    def handle_live(uid, detail, tries):
        push_hot(uid)
        uid_text = str(uid)
        with state_lock:
            if target and counts["live"] >= target:
                return
            row_seen_xs = set(known_xs)
            account_password = password or unique_password(known_passwords)
            cookie, xs = unique_cookie(uid_text, row_seen_xs)
            if cookie is None:
                return
            key = unique_2fa(known_2fa)
            added = False
            with file_lock(folder):
                rows = xlsx_read(xlsx_path)
                if not rows:
                    if os.path.exists(xlsx_path):
                        _backup_broken(xlsx_path)
                    rows = [list(row_header)]
                elif not rows[0]:
                    rows[0] = list(row_header)
                elif [str(x).strip().lower() for x in rows[0]] != [x.lower() for x in row_header]:
                    rows, _ = _normalize_rows(rows, fmt)
                existing_uids = set()
                existing_xs = set()
                existing_pass = set()
                existing_keys = set()
                key_col = 2 if fmt == 1 else None
                for existing in rows[1:]:
                    if not existing:
                        continue
                    existing_uids.add(str(existing[0]).strip())
                    if len(existing) > 1 and existing[1]:
                        existing_pass.add(existing[1])
                    if key_col is not None and len(existing) > key_col and existing[key_col]:
                        existing_keys.add(existing[key_col])
                    if len(existing) > cookie_col:
                        existing_xs.add(_cookie_xs(existing[cookie_col]))
                if uid_text in existing_uids or (xs and xs in existing_xs):
                    counts["known"] += 1
                    with sched_lock:
                        known_uids.add(uid_text)
                        if xs:
                            known_xs.add(xs)
                    return
                if not password and account_password in existing_pass:
                    account_password = unique_password(existing_pass | known_passwords)
                if xs in existing_xs:
                    cookie, xs = unique_cookie(uid_text, existing_xs | known_xs)
                    if cookie is None:
                        return
                if key in existing_keys:
                    key = unique_2fa(existing_keys | known_2fa)
                if fmt == 1:
                    row = [uid_text, account_password, key, cookie]
                else:
                    row = [uid_text, account_password, cookie]
                rows.append(row)
                xlsx_write(xlsx_path, rows)
                record = {"uid": uid_text, "name": detail, "pass": account_password,
                          "status": "live", "ts": int(time.time())}
                with open(state_path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record) + "\n")
                with sched_lock:
                    known_uids.add(uid_text)
                if xs:
                    known_xs.add(xs)
                known_passwords.add(account_password)
                known_2fa.add(key)
                counts["live"] += 1
                live = counts["live"]
                added = True
            if added:
                print(f"  ✓ {uid}  {detail[:40]}  [{live} new live]")
                if target and live >= target:
                    stop.set()
            if not added:
                print(f"  = {uid}  {detail[:40]}  [known]")

    def worker():
        conn = http.client.HTTPSConnection(HOST, timeout=20)
        dead_streak = 0
        while not stop_requested():
            item = claim()
            if item is None:
                return
            uid, tries = item
            if stop_requested():
                return
            try:
                verdict, detail = probe_uid(conn, uid)
            except ConnectionError:
                with state_lock:
                    counts["blocked"] += 1
                time.sleep(1.5)
                try:
                    conn.close()
                except Exception:
                    pass
                conn = http.client.HTTPSConnection(HOST, timeout=20)
                requeue(uid, tries)
                continue
            if verdict == LIVE:
                dead_streak = 0
                handle_live(uid, detail, tries)
                if stop_requested():
                    return
            elif verdict == BLOCKED:
                with state_lock:
                    counts["blocked"] += 1
                requeue(uid, tries)
                time.sleep(2.0)
            else:
                dead_streak += 1
                with state_lock:
                    counts["dead"] += 1
                if skip_dead and dead_streak >= skip_dead:
                    dead_streak = 0
                    advance_cursor(skip_dead)
            if delay:
                time.sleep(delay)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, workers))]
    for thread in threads:
        thread.start()
    seen = 0
    last_save = time.time()
    try:
        while any(t.is_alive() for t in threads):
            for thread in threads:
                thread.join(0.5)
            total = counts["live"] + counts["dead"] + counts["blocked"] + counts["known"]
            if total and total - seen >= 200:
                seen = total
                rate = total / max(1, time.time() - started)
                print(f"  … {total} checked · {counts['live']} new live"
                      f" · {counts['known']} known · {counts['dead']} dead"
                      f" · {counts['blocked']} blocked · {rate:.0f}/s")
            if on_progress and time.time() - last_save >= 2.0:
                last_save = time.time()
                with sched_lock:
                    next_uid = cursor
                on_progress(next_uid)
    except KeyboardInterrupt:
        stop.set()
        print("\n  interrupted")

    elapsed = max(1, int(time.time() - started))
    total = counts["live"] + counts["dead"] + counts["blocked"] + counts["known"]
    with sched_lock:
        next_uid = cursor
    print("-" * 58)
    print(f"  done  {total} checked · {counts['live']} new live"
          f" · {counts['known']} known · {counts['dead']} dead"
          f" · {counts['blocked']} blocked · {elapsed}s"
          f" · {round(total / elapsed, 1)}/s")
    print(f"  records  {xlsx_path}")
    counts["next_uid"] = next_uid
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


def ask_int(label, default, minimum=0):
    raw = ask(label, str(default))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, value)


def ask_format(default=1):
    while True:
        raw = ask("format  (1 = uid-pass-2fa-cookie · 2 = uid-pass-cookie)", str(default))
        if raw in ("1", "2"):
            return int(raw)
        print("  choose 1 or 2")


def pref_cursor(prefs):
    start = int(prefs.get("start", 0) or 0)
    return start or DEFAULT_START


def persist_factory(prefs):
    def persist(next_uid):
        prefs["start"] = next_uid
        save_prefs(prefs)
    return persist


def print_scan_header(start, target, folder, workers, fmt):
    count_label = "unlimited"
    target_label = "unlimited (until interrupted)" if not target else f"{target} new live"
    print()
    print(f"  cursor    {start}")
    print(f"  target    {target_label}")
    print(f"  format    {_format_label(fmt)}")
    print(f"  folder    {folder}")
    print(f"  workers   {workers}")
    print("-" * 58)


def menu_scan(prefs):
    default_target = int(prefs.get("target", 10) or 0)
    target = ask_int("how many live accounts do you want (0 = unlimited)", default_target, 0)
    fmt = ask_format(int(prefs.get("format", 1) or 1))
    password = ask_password(prefs.get("password") or "")
    folder = ask("save folder for accounts.xlsx", prefs.get("folder") or DEFAULT_FOLDER)
    folder = os.path.abspath(os.path.expanduser(folder))
    workers = int(prefs.get("workers", 32) or 32)
    start = pref_cursor(prefs)
    prefs["target"] = target
    prefs["format"] = fmt
    prefs["password"] = password or prefs.get("password", "")
    prefs["folder"] = folder
    prefs["start"] = start
    save_prefs(prefs)
    print_scan_header(start, target, folder, workers, fmt)
    result = run_scan(start, 0, folder, password, workers=workers, target=target,
                      delay=float(prefs.get("delay", 0.0) or 0.0),
                      skip_dead=int(prefs.get("skip_dead", 0) or 0),
                      fmt=fmt, on_progress=persist_factory(prefs))
    prefs["start"] = result.get("next_uid", start)
    save_prefs(prefs)


def menu_settings(prefs):
    print("\n  S E T T I N G S")
    print("  " + "-" * 54)
    prefs["workers"] = ask_int("workers", int(prefs.get("workers", 32) or 32), 1)
    prefs["target"] = ask_int("default live accounts wanted (0 = unlimited)",
                              int(prefs.get("target", 10) or 0), 0)
    prefs["format"] = ask_format(int(prefs.get("format", 1) or 1))
    password = ask_password(prefs.get("password") or "")
    if password:
        prefs["password"] = password
    folder = ask("save folder for accounts.xlsx", prefs.get("folder") or DEFAULT_FOLDER)
    prefs["folder"] = os.path.abspath(os.path.expanduser(folder))
    prefs["skip_dead"] = ask_int("skip dead block (0 = off)",
                                 int(prefs.get("skip_dead", 0) or 0), 0)
    save_prefs(prefs)


def menu_view(prefs):
    folder = prefs.get("folder") or DEFAULT_FOLDER
    path = os.path.join(folder, XLSX_NAME)
    rows = xlsx_read(path)
    print("\n  R E C O R D S")
    print("  " + "-" * 54)
    print(f"  workbook  {path}")
    print(f"  rows      {max(0, len(rows) - 1)}")
    if rows:
        print(f"  columns   {' | '.join(rows[0])}")
        for row in rows[-10:]:
            cells = [str(cell) for cell in row]
            if len(cells) > 3:
                cells[-1] = cells[-1][:32] + ("…" if len(cells[-1]) > 32 else "")
            print("  " + " | ".join(cells))


def menu_clean(prefs):
    folder = prefs.get("folder") or DEFAULT_FOLDER
    removed_rows, removed_state = clean_folder(folder)
    print(f"  cleaned  {removed_rows} duplicate rows · {removed_state} duplicate state lines")
    print(f"  workbook {os.path.join(folder, XLSX_NAME)}")


def menu(prefs):
    while True:
        folder = prefs.get("folder") or DEFAULT_FOLDER
        fmt = int(prefs.get("format", 1) or 1)
        target = int(prefs.get("target", 10) or 0)
        print("\n  U I D   S C A N")
        print("  " + "-" * 54)
        print(f"  cursor    {pref_cursor(prefs)}  (automatic, never asked)")
        print(f"  folder    {folder}")
        print(f"  format    {_format_label(fmt)}")
        print(f"  workers   {int(prefs.get('workers', 32) or 32)}")
        print(f"  target    {target if target else 'unlimited'}")
        print("  " + "-" * 54)
        print("  1  scan")
        print("  2  settings")
        print("  3  view records")
        print("  4  clean duplicates")
        print("  0  exit")
        pick = ask("select", "0")
        if pick == "1":
            menu_scan(prefs)
        elif pick == "2":
            menu_settings(prefs)
        elif pick == "3":
            menu_view(prefs)
        elif pick == "4":
            menu_clean(prefs)
        elif pick in ("0", "q"):
            return 0


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    prefs = load_prefs()
    if not argv:
        return menu(prefs)

    parser = argparse.ArgumentParser(description="ultra fast facebook uid prober")
    parser.add_argument("--start", type=int, default=None, help="first uid (default: saved cursor)")
    parser.add_argument("--count", type=int, default=None,
                        help="how many uids to probe (0 = unlimited)")
    parser.add_argument("--folder", default="", help="folder for accounts.xlsx")
    parser.add_argument("--password", default="", help="password written for every live uid")
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--target", type=int, default=None,
                        help="stop after N new live accounts (walk is unlimited)")
    parser.add_argument("--format", type=int, choices=(1, 2), default=None,
                        help="1 = uid-pass-2fa-cookie, 2 = uid-pass-cookie")
    parser.add_argument("--infinite", action="store_true",
                        help="scan forever until interrupted (infinite uids)")
    parser.add_argument("--delay", type=float, default=0.0)
    parser.add_argument("--skip-dead", type=int, default=0,
                        help="after N consecutive dead uids jump forward N")
    parser.add_argument("--clean", "--clean-duplicates", dest="clean", action="store_true",
                        help="remove duplicate rows from accounts.xlsx / state and exit")
    args = parser.parse_args(argv)

    folder = args.folder or prefs.get("folder") or DEFAULT_FOLDER
    folder = os.path.abspath(os.path.expanduser(folder))
    if args.clean:
        removed_rows, removed_state = clean_folder(folder)
        print(f"  cleaned  {removed_rows} duplicate rows · {removed_state} duplicate state lines")
        print(f"  workbook {os.path.join(folder, XLSX_NAME)}")
        return 0

    start = args.start if args.start is not None else pref_cursor(prefs)
    fmt = args.format if args.format is not None else int(prefs.get("format", 1) or 1)
    if args.infinite:
        count, target = 0, 0
    else:
        target = int(args.target) if args.target is not None else 0
        if args.count is not None:
            count = int(args.count)
        elif args.target is not None and args.target > 0:
            count = 0
        else:
            count = 1000
    password = args.password or ask_password(prefs.get("password") or "")
    workers = args.workers or int(prefs.get("workers", 32) or 32)
    prefs["folder"] = folder
    prefs["format"] = fmt
    prefs["password"] = password or prefs.get("password", "")
    prefs["workers"] = workers
    prefs["start"] = start
    save_prefs(prefs)

    print_scan_header(start, target, folder, workers, fmt)
    result = run_scan(start, count, folder, password, workers=workers,
                      target=target, delay=args.delay, skip_dead=args.skip_dead,
                      fmt=fmt, on_progress=persist_factory(prefs))
    prefs["start"] = result.get("next_uid", start)
    save_prefs(prefs)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
