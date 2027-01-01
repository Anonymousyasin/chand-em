# chand_bypass.py - standalone facebook/meta registration for 32-bit termux
# stdlib only. chrome-over-http, new meta react form, email otp, records.
import argparse
import base64
import email
import hashlib
import hmac
import imaplib
import json
import os
import platform
import random
import re
import shutil
import signal
import socket
import string
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from email.header import decode_header
from xml.sax.saxutils import escape, unescape

# ------------------------------------------------------------------ embedded android engine
ANDROID_EMBEDDED = False
_ANDROID = None
try:
    import chand_android as _ANDROID
    ANDROID_EMBEDDED = True
except Exception:
    _ANDROID = None

# ------------------------------------------------------------------ paths
HOME = os.environ.get("HOME", os.path.expanduser("~"))
FOLDER_PATH = os.environ.get("CHAND_HOME") or "/sdcard/AUTO_CREATE_CHAND"
if not os.path.isdir("/sdcard") and not os.environ.get("CHAND_HOME"):
    FOLDER_PATH = os.path.join(HOME, "AUTO_CREATE_CHAND")
try:
    os.makedirs(FOLDER_PATH, exist_ok=True)
    _probe = os.path.join(FOLDER_PATH, ".write_test")
    with open(_probe, "w") as _fh:
        _fh.write("ok")
    os.remove(_probe)
except OSError:
    FOLDER_PATH = os.path.join(HOME, "AUTO_CREATE_CHAND")
    os.makedirs(FOLDER_PATH, exist_ok=True)

CHROME_HOME = os.path.join(HOME, ".chand_profile")
PROFILE_DIR = os.path.join(CHROME_HOME, "profile")
CACHE_DIR = os.path.join(CHROME_HOME, "cache")
os.makedirs(PROFILE_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)
CD_LOG = os.path.join(FOLDER_PATH, "cd.log")
GD_LOG = os.path.join(FOLDER_PATH, "gd.log")


def _bin_dirs():
    dirs, seen = [], set()

    def add(value):
        if not value:
            return
        try:
            folder = os.path.abspath(os.path.expanduser(str(value)))
        except Exception:
            return
        if folder not in seen and os.path.isdir(folder):
            seen.add(folder)
            dirs.append(folder)

    for part in (os.environ.get("PATH") or "").split(os.pathsep):
        add(part)
    for var in ("PREFIX", "TERMUX_PREFIX", "TERMUX_PREFIX_DIR"):
        value = os.environ.get(var)
        if value:
            add(os.path.join(value, "bin"))
    try:
        add(os.path.join(sys.prefix, "bin"))
    except Exception:
        pass
    for exe in (sys.executable, os.path.realpath(sys.executable)):
        if exe:
            add(os.path.dirname(exe))
    for root in (
        "/data/data/com.termux/files/usr",
        "/data/user/0/com.termux/files/usr",
        "/data/data/ai.antigem/files/usr",
        "/data/user/0/ai.antigem/files/usr",
    ):
        add(os.path.join(root, "bin"))
    return dirs


def _which(*names):
    for name in names:
        found = shutil.which(name)
        if found and os.access(found, os.X_OK):
            return found
    for folder in _bin_dirs():
        for name in names:
            candidate = os.path.join(folder, name)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return ""


CHROMEDRIVER_PATH = (
    os.environ.get("CHROMEDRIVER_PATH")
    or _which("chromedriver", "chromium-driver")
    or "/data/data/com.termux/files/usr/bin/chromedriver"
)
CHROME_BIN = (
    os.environ.get("CHROME_BIN")
    or _which("chromium-browser", "chromium", "chrome")
    or "/data/data/com.termux/files/usr/bin/chromium-browser"
)
FIREFOX_BIN = (
    os.environ.get("FIREFOX_BIN")
    or _which("firefox")
    or "/data/data/com.termux/files/usr/bin/firefox"
)
GECKODRIVER_PATH = (
    os.environ.get("GECKODRIVER_PATH")
    or _which("geckodriver")
    or "/data/data/com.termux/files/usr/bin/geckodriver"
)


def binary_version(path):
    if not path or not os.access(path, os.X_OK):
        return ""
    try:
        result = subprocess.run(
            [path, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=12, text=True,
        )
        lines = (result.stdout or "").strip().splitlines()
        return lines[0].strip() if lines else ""
    except Exception:
        return ""


def version_major(text):
    match = re.search(r"(\d+)\.\d+", text or "")
    return int(match.group(1)) if match else 0


CHROME_VERSION = binary_version(CHROME_BIN)
DRIVER_VERSION = binary_version(CHROMEDRIVER_PATH)
FIREFOX_VERSION = binary_version(FIREFOX_BIN)
GECKO_VERSION = binary_version(GECKODRIVER_PATH)
CHROME_MAJOR = version_major(CHROME_VERSION)
DRIVER_MAJOR = version_major(DRIVER_VERSION)
FIREFOX_MAJOR = version_major(FIREFOX_VERSION)
LOW_SPEC = platform.machine().lower() in ("armv7l", "armv8l", "i686", "i386")

# ------------------------------------------------------------------ config
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
REG_URL = "https://www.facebook.com/reg/"
PROXY = os.environ.get("CHAND_PROXY", "").strip()
PROXY_POOL = []
PROXY_POOL_INDEX = 0


def next_proxy():
    """Round-robins the --proxy-file pool; falls back to the single --proxy."""
    global PROXY_POOL_INDEX
    if not PROXY_POOL:
        return PROXY
    entry = PROXY_POOL[PROXY_POOL_INDEX % len(PROXY_POOL)]
    PROXY_POOL_INDEX += 1
    return entry
HEADLESS = os.environ.get("CHAND_HEADLESS", "auto").strip().lower()
JS_HEAP = os.environ.get("CHAND_JS_HEAP", "192")
CODE_RE = re.compile(r"(?<!\d)(\d{5,6})(?!\d)")
CODE_RE_8 = re.compile(r"(?<!\d)(\d{8})(?!\d)")
CODE_RE_8_ONLY = re.compile(r"(?<![\d-])(\d{8})(?![\d-])")
FEEDBACK_RE = re.compile(r"(confirm|verification).{0,30}code|code.{0,30}(email|sent)", re.I)

# ------------------------------------------------------------------ menu ui
BANNER = r"""
   _____ _   _          _   _ _____
  / ____| | | |   /\   | \ | |  __ \
 | |    | |_| |  /  \  |  \| | |  | |
 | |    |  _  | / /\ \ | . ` | |  | |
 | |____| | | |/ ____ \| |\  | |__| |
  \_____|_| |_/_/    \_\_| \_|_____/
"""


class Palette:
    CLAY = "\033[38;5;130m"
    MOSS = "\033[38;5;65m"
    SAND = "\033[38;5;180m"
    BONE = "\033[38;5;230m"
    MUTED = "\033[38;5;138m"
    RULE = "\033[38;5;137m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RESET = "\033[0m"


_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def paint(text, *styles):
    if not _COLOR or not styles:
        return str(text)
    return "".join(styles) + str(text) + Palette.RESET


def rule(width=58):
    return paint("-" * width, Palette.RULE)


def section(title, hint=""):
    line = f"  {paint(title, Palette.BOLD, Palette.BONE)}"
    if hint:
        line += f"  {paint(hint, Palette.DIM, Palette.MUTED)}"
    return line


def field(key, value, width=13):
    return f"  {paint(f'{key:<{width}}', Palette.MUTED)} {paint(value, Palette.BONE)}"


def ask(prompt, default=""):
    arrow = paint(">", Palette.CLAY)
    text = paint(prompt, Palette.SAND)
    try:
        value = input(f"  {arrow} {text}").strip()
    except EOFError:
        return default
    return value or default


def ask_int(prompt, default=1, low=1, high=100):
    value = ask(prompt, str(default))
    try:
        number = int(value)
    except ValueError:
        return default
    return max(low, min(high, number))


def press_enter():
    ask(paint("enter to continue", Palette.DIM))


CONFIG_PATH = os.path.join(FOLDER_PATH, "chand_config.json")
DEFAULT_CONFIG = {
    "mail": "mailtm",
    "confirm_mode": "landed",
    "otp_timeout": 240,
    "count": 1,
    "show": False,
    "headless": "auto",
    "engine": "auto",
    "reuse_attempts": 2,
    "xlsx": True,
    "xlsx_path": "exports/accounts.xlsx",
    "profile_picture": False,
    "pfp_dir": "profiles/pfp",
    "twofa_enroll": False,
    "twofa_store": "state/2fa.json",
}


def asset_path(value):
    value = str(value or "")
    if os.path.isabs(value):
        return value
    return os.path.join(FOLDER_PATH, value)


def load_config():
    data = {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            merged = dict(DEFAULT_CONFIG)
            merged.update(data)
            if merged.get("mail") not in ("mailtm", "imap", "manual"):
                merged["mail"] = "mailtm"
            if merged.get("confirm_mode") not in ("landed", "email"):
                merged["confirm_mode"] = "landed"
            if merged.get("engine") not in ("auto", "blood", "chrome", "firefox"):
                merged["engine"] = "auto"
            return merged
    except (OSError, json.JSONDecodeError):
        pass
    return dict(DEFAULT_CONFIG)


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump(cfg, handle, indent=2)
            handle.write("\n")
    except OSError as exc:
        log(f"[!] could not save config: {exc}")


def apply_runtime(cfg):
    global HEADLESS
    HEADLESS = "0" if cfg.get("show") else str(cfg.get("headless") or "auto")


def headless_flag():
    mode = str(HEADLESS or "auto").lower()
    if mode in ("0", "off", "false", "no"):
        return ""
    if mode in ("1", "true", "yes", "auto", ""):
        mode = "old" if CHROME_MAJOR and CHROME_MAJOR < 132 else "new"
    return "--headless" if mode == "old" else "--headless=new"


def chrome_ready():
    return bool(CHROME_BIN and CHROMEDRIVER_PATH
                and os.access(CHROME_BIN, os.X_OK)
                and os.access(CHROMEDRIVER_PATH, os.X_OK))


def firefox_ready():
    return bool(FIREFOX_BIN and GECKODRIVER_PATH
                and os.access(FIREFOX_BIN, os.X_OK)
                and os.access(GECKODRIVER_PATH, os.X_OK))


def blood_ready():
    try:
        import chand_blood
        return chand_blood.ready()
    except Exception:
        return False


def engine_ready(engine):
    if engine == "blood":
        return blood_ready()
    if engine == "firefox":
        return firefox_ready()
    return chrome_ready()


def choose_engine(cfg=None):
    if ANDROID_EMBEDDED:
        return "firefox"
    wanted = str((cfg or {}).get("engine") or "auto").lower()
    if wanted == "blood":
        if blood_ready():
            return "blood"
        return "chrome" if chrome_ready() else ("firefox" if firefox_ready() else "blood")
    if wanted == "firefox":
        return "firefox" if firefox_ready() else "chrome"
    if wanted == "chrome":
        return "chrome" if chrome_ready() else ("firefox" if firefox_ready() else "chrome")
    # auto: blood first, then legacy engines
    if blood_ready():
        return "blood"
    # firefox on 32-bit (chromium renderer traps on facebook JS there)
    if LOW_SPEC and firefox_ready():
        return "firefox"
    if chrome_ready():
        return "chrome"
    if firefox_ready():
        return "firefox"
    return "chrome"


def firefox_headless_flag():
    mode = str(HEADLESS or "auto").lower()
    if mode in ("0", "off", "false", "no"):
        return ""
    return "-headless"


def session_dead(exc):
    text = str(exc).lower()
    return (
        "invalid session id" in text
        or "no such session" in text
        or "session deleted" in text
        or "chrome not reachable" in text
        or "disconnected" in text
        or "marionette" in text
        or "browser has closed" in text
        or "connection refused" in text
    )


# ------------------------------------------------------------------ xlsx
XLSX_HEADER = ("uid", "pass", "2fa", "cookies")
XLSX_SHEET = "xl/worksheets/sheet1.xml"


def _xcell(ref, value):
    return (
        f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">'
        f"{escape(str(value))}</t></is></c>"
    )


def _xrow(index, values):
    cells = "".join(
        _xcell(f"{chr(65 + position)}{index}", value)
        for position, value in enumerate(values)
    )
    return f'<row r="{index}">{cells}</row>'


def _xsheet(rows):
    body = "".join(_xrow(index + 1, row) for index, row in enumerate(rows))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<cols><col min="1" max="1" width="20" customWidth="1"/>'
        '<col min="2" max="2" width="22" customWidth="1"/>'
        '<col min="3" max="3" width="34" customWidth="1"/>'
        '<col min="4" max="4" width="120" customWidth="1"/></cols>'
        f"<sheetData>{body}</sheetData></worksheet>"
    )


def xlsx_write(path, rows):
    target = os.path.abspath(path)
    parent = os.path.dirname(target) or "."
    if os.path.isfile(parent):
        os.rename(parent, parent + f".file_{int(time.time())}")
    os.makedirs(parent, exist_ok=True)
    if os.path.isdir(target):
        os.rename(target, target + f".old_{int(time.time())}")
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="accounts" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        ),
        XLSX_SHEET: _xsheet(rows),
    }
    temporary = target + ".tmp"
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    os.replace(temporary, target)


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


def xlsx_append(path, uid, password, cookie_header, twofa_secret=""):
    uid = str(uid or "").strip()
    password = str(password or "")
    twofa_secret = str(twofa_secret or "")
    cookie_header = str(cookie_header or "")
    rows = xlsx_read(path)
    header = [str(value).strip().lower() for value in (rows[0] if rows else [])]
    if not rows:
        rows = [list(XLSX_HEADER)]
    elif header[:4] != list(XLSX_HEADER):
        # Keep every workbook on the single four-column account format.
        rows[0] = list(XLSX_HEADER)
        rows[1:] = [list(row[:4]) + [""] * (4 - len(row[:4])) for row in rows[1:]]
    if uid:
        if any(row and str(row[0]).strip() == uid for row in rows[1:]):
            return False
    elif cookie_header:
        if any(
            len(row) >= 4 and str(row[3]) == cookie_header for row in rows[1:]
        ):
            return False
    rows.append([uid, password, twofa_secret, cookie_header])
    xlsx_write(path, rows)
    return True


def xlsx_count(path):
    return max(0, len(xlsx_read(path)) - 1)


def xlsx_merge(target, sources, dedupe=True):
    order = []
    merged = []
    seen = set()
    used = []
    for source in sources:
        rows = xlsx_read(source)
        if not rows:
            continue
        used.append(source)
        header = [str(value).strip() for value in rows[0]]
        for column in header:
            if column and column not in order:
                order.append(column)
        for row in rows[1:]:
            record = {
                header[index]: row[index]
                for index in range(min(len(header), len(row)))
                if header[index]
            }
            key = str(record.get("uid") or record.get("email") or "").strip()
            if not key:
                key = json.dumps(record, sort_keys=True)
            if dedupe and key in seen:
                continue
            seen.add(key)
            merged.append(record)
    if not order:
        order = list(XLSX_HEADER)
    xlsx_write(target, [order] + [[record.get(column, "") for column in order] for record in merged])
    return {"target": target, "sources": used, "rows": len(merged)}


# ------------------------------------------------------------------ page uid/cookies
UID_JS = r"""
const out = {};
const add = (name, value, score) => {
  const m = String(value || '').trim().match(/^\d{5,20}$/);
  if (!m) return;
  let bonus = score;
  if (/^1000\d{11,}$/.test(m[0])) bonus += 5;
  out.candidates = out.candidates || [];
  out.candidates.push({ name: name, uid: m[0], score: bonus });
};
const scan = (name, text, score, patterns) => {
  if (!text) return;
  for (const pat of patterns) {
    const m = String(text).match(pat);
    if (m && m[1]) {
      add(name, m[1], score);
      return;
    }
  }
};
try {
  const raw = String(document.cookie || '');
  const m = raw.match(/(?:^|;\s*)c_user=([^;]+)/);
  if (m) add('cookie', decodeURIComponent(m[1]), 110);
  out.cookie_uid = m ? decodeURIComponent(m[1]) : '';
} catch (e) {}
try {
  const meta = document.getElementById('__eqmc');
  const m = String(meta && meta.textContent || '').match(/__user=(\d{5,20})/);
  if (m) add('meta', m[1], 105);
} catch (e) {}
try {
  const stored = sessionStorage.getItem('__chand_uid') || '';
  const m = stored.match(/(\d{5,20})/);
  if (m) add('session', m[1], 115);
} catch (e) {}
try {
  const direct = String(window.__chandUid || '');
  const m = direct.match(/(\d{5,20})/);
  if (m) add('window', m[1], 118);
} catch (e) {}
try {
  const keys = ['__user', 'user_id', 'userid', 'uid', 'actor_id', 'fbid',
    'profile_id', 'account_id', 'viewer_id'];
  const fields = document.querySelectorAll('input[name], meta[name], meta[property]');
  for (const el of fields) {
    const key = String(el.getAttribute('name') || el.getAttribute('property') || '').toLowerCase();
    if (keys.indexOf(key) === -1) continue;
    const value = el.getAttribute('content') || el.value || '';
    add('field:' + key, value, 108);
  }
} catch (e) {}
const strong = [
  /"c_user"\s*:\s*"?(\d{5,20})/,
  /"__user"\s*:\s*"?(\d{5,20})/,
  /"actor_id"\s*:\s*"?(\d{5,20})/,
];
const medium = [
  /"(?:user_id|userId|userID|USER_ID|profile_id|profileId|account_id|accountId|uid|fbid|facebook_id|viewer_id|viewerId)"\s*:\s*"?(\d{5,20})/,
  /"user"\s*:\s*\{[^{}]{0,300}?"id"\s*:\s*"?(\d{5,20})/,
];
const links = [
  /profile\.php\?id=(\d{5,20})/,
  /[?&](?:__user|user_id|userid|uid|account_id|profile_id)=(\d{5,20})/,
];
const sources = [];
try { sources.push(['page', document.documentElement ? document.documentElement.outerHTML : '', 90]); } catch (e) {}
try { sources.push(['gql', JSON.stringify(window.__gql || []), 100]); } catch (e) {}
try { sources.push(['net', JSON.stringify(window.__net || []), 100]); } catch (e) {}
try {
  const urls = performance.getEntriesByType('resource').map((e) => e.name).join('\n');
  sources.push(['resources', urls, 60]);
} catch (e) {}
try { sources.push(['location', String(location.href || ''), 85]); } catch (e) {}
try { sources.push(['referrer', String(document.referrer || ''), 70]); } catch (e) {}
for (const [name, text, score] of sources) {
  scan(name, text, score + 10, strong);
  scan(name, text, score, medium);
  scan(name, text, score - 10, links);
}
const seen = new Set();
const candidates = (out.candidates || []).filter((item) => {
  if (seen.has(item.uid)) return false;
  seen.add(item.uid);
  return true;
}).sort((a, b) => b.score - a.score);
out.candidates = candidates.slice(0, 8);
out.uid = candidates.length ? candidates[0].uid : '';
out.html_uid = candidates.length && candidates[0].name !== 'cookie'
  ? candidates[0].uid : '';
return JSON.stringify(out);
"""


def _page_uid(wd):
    try:
        data = json.loads(str(wd.execute(UID_JS) or "{}"))
    except Exception:
        data = {}
    value = str(data.get("uid") or "").strip()
    if value.isdigit():
        return value
    for key in ("cookie_uid", "html_uid", "meta_uid", "session_uid"):
        value = str(data.get(key) or "").strip()
        if value.isdigit():
            return value
    return ""


def collect_cookies(wd):
    try:
        jar = wd.cookie_dict()
    except Exception:
        jar = {}
    if not isinstance(jar, dict):
        jar = {}
    cookies = {}
    for name, value in jar.items():
        if not name or value is None:
            continue
        key = str(name)
        text = str(value)
        if key not in cookies or (not cookies[key] and text):
            cookies[key] = text
    try:
        raw = str(wd.execute("return document.cookie || '';") or "")
    except Exception:
        raw = ""
    for part in raw.split(";"):
        name, sep, value = part.strip().partition("=")
        name = name.strip()
        if name and sep and name not in cookies:
            cookies[name] = value.strip()
        elif name and sep and name in cookies and not cookies[name] and value.strip():
            cookies[name] = value.strip()
    # Keep Facebook's session cookies in a stable, familiar order.
    preferred = ("fr", "wd", "datr", "c_user", "sb", "xs", "dpr", "m_sess",
                 "presence", "locale", "spin", "sb", "datr")
    ordered = {}
    for name in preferred:
        if name in cookies and name not in ordered:
            ordered[name] = cookies[name]
    for name in sorted(cookies):
        if name not in ordered:
            ordered[name] = cookies[name]
    return ordered


# ------------------------------------------------------------------ totp
B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def normalize_secret(secret):
    raw = "".join(ch for ch in (secret or "").upper() if ch in B32 or ch == "=")
    raw = raw.rstrip("=")
    return raw + "=" * ((-len(raw)) % 8)


def decode_secret(secret):
    return base64.b32decode(normalize_secret(secret), casefold=True)


def is_secret(value):
    try:
        decode_secret(value)
        return len(normalize_secret(value).rstrip("=")) >= 16
    except Exception:
        return False


def generate_secret(length=20):
    raw = base64.b32encode(os.urandom(max(10, int(length)))).decode("ascii")
    return raw.rstrip("=")


def hotp(secret, counter, digits=6, algorithm="SHA1"):
    key = decode_secret(secret)
    digest = hmac.new(key, struct.pack(">Q", int(counter)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** int(digits))).zfill(int(digits))


def totp(secret, moment=None, period=30, digits=6):
    moment = time.time() if moment is None else moment
    return hotp(secret, int(moment // int(period)), digits)


def totp_info(secret, period=30, digits=6):
    moment = time.time()
    left = int(period) - (moment % int(period))
    return {
        "code": totp(secret, moment, period, digits),
        "period": int(period),
        "remaining": left,
        "progress": round(1 - left / float(period), 4),
    }


class SecretStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save(self, data):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, self.path)

    def put(self, key, record):
        key = str(key or "").strip()
        if not key:
            return None
        data = self.load()
        data[key] = dict(record)
        self.save(data)
        return data[key]

    def find(self, uid="", email=""):
        uid = str(uid or "").strip()
        email = (email or "").strip().lower()
        data = self.load()
        for key in (uid, email):
            if key and key in data:
                return data[key]
        for record in data.values():
            if not isinstance(record, dict):
                continue
            if uid and str(record.get("uid") or "") == uid:
                return record
            if email and str(record.get("account") or "").lower() == email:
                return record
        return None

    def count(self):
        return len(self.load())


# ------------------------------------------------------------------ avatar
AVATAR_PALETTES = [
    ((242, 235, 221), (163, 74, 42)),
    ((235, 227, 210), (78, 91, 63)),
    ((247, 232, 219), (176, 106, 74)),
    ((232, 229, 213), (101, 118, 86)),
    ((243, 222, 208), (140, 62, 51)),
    ((225, 232, 226), (58, 96, 82)),
    ((246, 238, 223), (183, 130, 66)),
    ((228, 220, 214), (94, 74, 62)),
]


def _png(path, width, height, rows):
    raw = b"".join(b"\x00" + row for row in rows)

    def chunk(kind, payload):
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def make_avatar(path, seed, size=256):
    digest = hashlib.sha256(str(seed).encode()).digest()
    background, accent = AVATAR_PALETTES[digest[0] % len(AVATAR_PALETTES)]
    second = AVATAR_PALETTES[digest[1] % len(AVATAR_PALETTES)][1]
    cx1 = size * (0.25 + digest[5] / 255 * 0.5)
    cy1 = size * (0.22 + digest[6] / 255 * 0.3)
    cx2 = size * (0.3 + digest[7] / 255 * 0.4)
    cy2 = size * (0.55 + digest[8] / 255 * 0.3)
    r1 = size * (0.20 + digest[2] / 255 * 0.18)
    r2 = size * (0.12 + digest[3] / 255 * 0.16)
    rows = []
    for y in range(size):
        row = bytearray()
        tint = y / max(1, size - 1)
        base = tuple(int(background[i] * (1 - tint * 0.25) + accent[i] * tint * 0.18) for i in range(3))
        for x in range(size):
            red, green, blue = base
            d1 = ((x - cx1) ** 2 + (y - cy1) ** 2) ** 0.5
            d2 = ((x - cx2) ** 2 + (y - cy2) ** 2) ** 0.5
            if d1 < r1:
                alpha = 0.55 * (1 - d1 / r1)
                red, green, blue = (
                    int(red + (accent[0] - red) * alpha),
                    int(green + (accent[1] - green) * alpha),
                    int(blue + (accent[2] - blue) * alpha),
                )
            if d2 < r2:
                alpha = 0.45 * (1 - d2 / r2)
                red, green, blue = (
                    int(red + (second[0] - red) * alpha),
                    int(green + (second[1] - green) * alpha),
                    int(blue + (second[2] - blue) * alpha),
                )
            row.extend((max(0, min(255, red)), max(0, min(255, green)), max(0, min(255, blue))))
        rows.append(bytes(row))
    return _png(path, size, size, rows)


def ensure_avatar(directory, identity, size=256):
    stem = re.sub(r"[^a-z0-9]+", "_", (identity or "").lower())[:60] or "account"
    path = os.path.join(directory, stem + ".png")
    if not os.path.exists(path):
        make_avatar(path, identity or stem, size)
    return path

FIRST_M = ["marcus", "diego", "tomas", "andre", "rafael", "mateo", "elias", "jonas",
           "luca", "nikolai", "omar", "santiago", "victor", "wesley", "xavier", "adrian",
           "bruno", "cesar", "darius", "emil", "felix", "gabriel", "hugo", "ivan",
           "julian", "karim", "leon", "milan", "noah", "oscar", "pablo", "quentin"]
FIRST_F = ["maya", "sofia", "elena", "aurelia", "camila", "isabela", "nadia", "lucia",
           "amara", "priya", "chiara", "marisol", "talia", "noemi", "esme", "daniela",
           "renata", "bianca", "adriana", "greta", "ines", "leila", "yasmin", "naomi",
           "vivian", "monica", "carmen", "dalia", "freya", "hazel", "iris", "june"]
LAST = ["navaro", "delgado", "moretti", "hayes", "okafor", "silva", "kowalski", "reyes",
        "haddad", "vance", "mendoza", "castellanos", "lindqvist", "abara", "petrov",
        "mcclain", "ferrante", "santoro", "blackwood", "voss", "kimura", "alcazar",
        "duarte", "serrano", "calloway", "ishikawa", "marchetti", "valdez", "rourke",
        "salazar", "tanaka", "vecchio"]

# ------------------------------------------------------------------ util
def log(message):
    print(message, flush=True)


def _random_login(length=12):
    alphabet = string.ascii_lowercase + string.digits
    return "".join(random.choice(alphabet) for _ in range(length))


def random_password(length=14):
    core = string.ascii_letters + string.digits
    body = "".join(random.choice(core) for _ in range(length - 3))
    tail = random.choice(string.ascii_uppercase) + random.choice(string.digits) + random.choice("!@#$%")
    chars = list(body + tail)
    random.shuffle(chars)
    return "".join(chars)


def pick_identity():
    sex = random.choice(["1", "2"])
    try:
        from nameforge import forge_identity
        first, last = forge_identity()
    except Exception:
        first = random.choice(FIRST_F if sex == "1" else FIRST_M).capitalize()
        last = random.choice(LAST).capitalize()
    return first, last, sex, {
        "month": random.randint(1, 12),
        "day": random.randint(1, 28),
        "year": random.randint(1988, 2004),
    }


def http_json(method, url, body=None, headers=None, timeout=20):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": DESKTOP_UA,
    }
    hdrs.update(headers or {})
    request = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "ignore")
            try:
                return response.status, json.loads(raw)
            except json.JSONDecodeError:
                return response.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw
    except (urllib.error.URLError, socket.timeout, OSError) as exc:
        return 0, {"error": str(exc)}


def _flatten(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return (
            value.get("hydra:member")
            or value.get("items")
            or value.get("msgs")
            or value.get("messages")
            or value.get("emails")
            or []
        )
    return []


def _html_text(raw):
    raw = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw or "", flags=re.S | re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", raw)


def _code_from(text, sender="facebook"):
    text = _html_text(text or "")
    if sender and sender not in text.lower():
        return ""
    match = CODE_RE.search(text) or CODE_RE_8.search(text)
    return match.group(1) if match else ""


def _decode_header(value):
    chunks = []
    for chunk, enc in decode_header(value or ""):
        chunks.append(chunk.decode(enc or "utf-8", "ignore") if isinstance(chunk, bytes) else chunk)
    return "".join(chunks)


def _imap_body(message):
    parts = message.walk() if message.is_multipart() else [message]
    for part in parts:
        if part.get_content_type() == "text/plain":
            return (part.get_payload(decode=True) or b"").decode(
                part.get_content_charset() or "utf-8", "ignore")
    for part in parts:
        if part.get_content_type() == "text/html":
            raw = (part.get_payload(decode=True) or b"").decode(
                part.get_content_charset() or "utf-8", "ignore")
            return _html_text(raw)
    return ""

# ------------------------------------------------------------------ mail.tm
MAILTM_API = "https://api.mail.tm"
_seen_codes = set()


class MailTM:
    name = "mailtm"

    def __init__(self):
        self.email = ""
        self.password = ""
        self.token = ""

    def create(self):
        log("[*] creating mail.tm inbox ...")
        status, data = http_json("GET", f"{MAILTM_API}/domains")
        domains = [d for d in _flatten(data) if d.get("isActive", True) and not d.get("isPrivate")]
        if status != 200 or not domains:
            return False
        for domain in domains[:3]:
            login = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(12))
            self.email = f"{login}@{domain['domain']}"
            self.password = random_password(16)
            status, _ = http_json(
                "POST", f"{MAILTM_API}/accounts",
                {"address": self.email, "password": self.password},
            )
            if status in (200, 201):
                break
        else:
            return False
        status, data = http_json(
            "POST", f"{MAILTM_API}/token",
            {"address": self.email, "password": self.password},
        )
        if status != 200 or not isinstance(data, dict) or not data.get("token"):
            return False
        self.token = data["token"]
        return True

    def messages(self):
        status, data = http_json(
            "GET", f"{MAILTM_API}/messages",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        return _flatten(data) if status == 200 else []

    def full(self, mid):
        status, data = http_json(
            "GET", f"{MAILTM_API}/messages/{mid}",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        return data if status == 200 and isinstance(data, dict) else {}

    def poll(self, timeout):
        deadline = time.time() + timeout
        seen = set()
        while time.time() < deadline:
            for msg in self.messages():
                mid = msg.get("id")
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                full = self.full(mid)
                blob = json.dumps(full).lower()
                if "facebook" not in blob and "meta" not in blob:
                    continue
                code = _code_from(blob, sender="")
                if code and code not in _seen_codes:
                    _seen_codes.add(code)
                    return code
            time.sleep(1.5)
        return ""

# ------------------------------------------------------------------ inboxes.com
class Inboxes:
    name = "inboxes"
    base = "https://inboxes.com/api/v2"

    def __init__(self):
        self.email = ""
        self.password = "(none)"
        self.uid = ""

    def create(self):
        log("[*] creating inboxes.com inbox ...")
        status, data = http_json(
            "POST", f"{self.base}/inbox", {},
            headers={"Accept": "application/json, text/plain, */*"}, timeout=25)
        if status != 200 or not isinstance(data, dict):
            return False
        self.email = data.get("inbox") or data.get("email") or ""
        return bool(self.email)

    def _messages(self):
        from urllib.parse import quote
        status, data = http_json(
            "GET", f"{self.base}/inbox/{quote(self.email, safe='@')}",
            headers={"Accept": "application/json, text/plain, */*"}, timeout=25)
        return _flatten(data) if status == 200 else []

    def poll(self, timeout):
        from urllib.parse import quote
        deadline = time.time() + timeout
        seen = set()
        while time.time() < deadline:
            for msg in self._messages():
                mid = str(msg.get("id") or msg.get("uid") or msg.get("_id") or "")
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                blob = json.dumps(msg).lower()
                if not msg.get("content") and not msg.get("body") and not msg.get("text"):
                    status, full = http_json(
                        "GET", f"{self.base}/message/{quote(mid, safe='')}",
                        headers={"Accept": "application/json, text/plain, */*"}, timeout=25)
                    blob += " " + json.dumps(full).lower()
                if "facebook" not in blob and "meta" not in blob:
                    continue
                code = _code_from(blob, sender="")
                if code and code not in _seen_codes:
                    _seen_codes.add(code)
                    return code
            time.sleep(2)
        return ""

# ------------------------------------------------------------------ guerrilla
class GuerrillaMail:
    name = "guerrilla"
    base = "https://api.guerrillamail.com/ajax.php"

    def __init__(self):
        self.email = ""
        self.password = ""
        self.sid = ""

    def create(self):
        log("[*] creating guerrillamail inbox ...")
        status, data = http_json(
            "GET", f"{self.base}?f=get_email_address&ip=127.0.0.1&agent=chand", timeout=20)
        if not isinstance(data, dict) or not data.get("email_addr") or not data.get("sid_token"):
            return False
        self.email = data["email_addr"]
        self.sid = data["sid_token"]
        self.password = "(none)"
        return True

    def poll(self, timeout):
        deadline = time.time() + timeout
        seen = set()
        while time.time() < deadline:
            status, data = http_json(
                "GET", f"{self.base}?f=check_email&seq=0&sid_token={self.sid}", timeout=20)
            for msg in _flatten(data) if isinstance(data, dict) else []:
                mid = str(msg.get("mail_id") or "")
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                status, full = http_json(
                    "GET", f"{self.base}?f=fetch_email&email_id={mid}&sid_token={self.sid}", timeout=20)
                blob = json.dumps(full).lower()
                if "facebook" not in blob and "meta" not in blob:
                    continue
                code = _code_from(blob, sender="")
                if code and code not in _seen_codes:
                    _seen_codes.add(code)
                    return code
            time.sleep(2)
        return ""

# ------------------------------------------------------------------ http inboxes
GRABMAIL_DOMAINS = ("grabmail.io", "mixozia.com", "linqmail.com")


class HttpMail:
    """Inbox backed by the app's provider rotation: maildrop, temp-mail.io,
    temp-mail.org, tempmail.plus, inboxkitten, grabmail. Picked with --http-provider."""

    name = "http"

    def __init__(self, provider="maildrop"):
        self.provider = provider
        self.email = ""
        self.address = ""
        self.password = ""
        self.token = ""
        self.pin = ""
        self.checked = set()

    def create(self):
        provider = self.provider
        log(f"[*] creating {provider} inbox ...")
        if provider == "maildrop":
            self.email = _random_login(12) + "@maildrop.cc"
            self.password = random_password(16)
            return True
        if provider == "temp-mail.io":
            status, data = http_json(
                "POST", "https://api.internal.temp-mail.io/api/v3/email/new",
                {"min_name_length": 10, "max_name_length": 10})
            if status in (200, 201) and isinstance(data, dict) and data.get("email"):
                self.email = data["email"]
                self.token = data.get("token", "")
                self.password = random_password(16)
                return True
            return False
        if provider == "temp-mail.org":
            status, data = http_json("POST", "https://web2.temp-mail.org/mailbox", {})
            if status in (200, 201) and isinstance(data, dict) and data.get("mailbox"):
                self.email = data["mailbox"]
                self.token = data.get("token", "")
                self.password = random_password(16)
                return True
            return False
        if provider == "tempmail.plus":
            self.email = _random_login(12) + "@rover.info"
            self.pin = str(random.randint(1000, 9999))
            self.password = random_password(16)
            status, _ = http_json(
                "GET", f"https://tempmail.plus/api/mails?email={self.email}&epin={self.pin}")
            return status == 200
        if provider == "inboxkitten":
            self.email = _random_login(12) + "@inboxkitten.com"
            self.password = random_password(16)
            status, _ = http_json(
                "GET", "https://inboxkitten.com/api/v1/mail/list?recipient="
                       + self.email.split("@")[0])
            return status == 200
        if provider in ("grabmail", "grabmail-direct"):
            domain = GRABMAIL_DOMAINS[random.randrange(len(GRABMAIL_DOMAINS))]
            primary = _random_login(12) + "@" + domain
            self.password = random_password(16)
            status, data = http_json(
                "GET", "https://grabmail.io/api/v1/mailbox?address="
                       + urllib.parse.quote(primary))
            if status != 200 or not isinstance(data, dict):
                return False
            alias = str(data.get("alias") or "")
            self.address = primary
            self.email = alias if (provider == "grabmail" and alias) else primary
            log(f"[*] grabmail {self.email} (poll {self.address})")
            return True
        return False

    def _blob(self):
        provider = self.provider
        if provider == "maildrop":
            alias = self.email.split("@")[0]
            status, data = http_json(
                "POST", "https://api.maildrop.cc/graphql",
                {"query": f'query {{ inbox(mailbox:"{alias}") {{ id subject data html }} }}'})
            return json.dumps(data).lower() if status == 200 else ""
        if provider == "temp-mail.io":
            status, data = http_json(
                "GET", f"https://api.internal.temp-mail.io/api/v3/email/{self.email}/messages")
            return json.dumps(data).lower() if status == 200 else ""
        if provider == "temp-mail.org":
            status, data = http_json(
                "GET", "https://web2.temp-mail.org/messages",
                headers={"Authorization": f"Bearer {self.token}"})
            return json.dumps(data).lower() if status == 200 else ""
        if provider == "tempmail.plus":
            status, data = http_json(
                "GET", f"https://tempmail.plus/api/mails?email={self.email}&epin={self.pin}")
            if status != 200:
                return ""
            blob = json.dumps(data)
            for mid in re.findall(r'"mail_id":(\d+)', blob)[:5]:
                if mid in self.checked:
                    continue
                self.checked.add(mid)
                _, full = http_json(
                    "GET", f"https://tempmail.plus/api/mails/{mid}"
                           f"?email={self.email}&epin={self.pin}")
                blob += " " + json.dumps(full)
            return blob.lower()
        if provider == "inboxkitten":
            status, data = http_json(
                "GET", "https://inboxkitten.com/api/v1/mail/list?recipient="
                       + self.email.split("@")[0])
            return json.dumps(data).lower() if status == 200 else ""
        if provider in ("grabmail", "grabmail-direct"):
            poll_addr = self.address or self.email
            status, data = http_json(
                "GET", "https://grabmail.io/api/v1/mailbox?address="
                       + urllib.parse.quote(poll_addr))
            if status != 200 or not isinstance(data, dict):
                return ""
            messages = data.get("messages") or []
            blob = json.dumps(messages)
            for item in messages[:5]:
                mid = str(item.get("id") or "")
                if not mid or mid in self.checked:
                    continue
                self.checked.add(mid)
                _, full = http_json(
                    "GET", f"https://grabmail.io/api/v1/message/{urllib.parse.quote(mid)}"
                           f"?mailbox={urllib.parse.quote(poll_addr)}")
                blob += " " + json.dumps(full)
            return blob.lower()
        return ""

    def poll(self, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            code = _code_from(self._blob(), sender="")
            if code and code not in _seen_codes:
                _seen_codes.add(code)
                return code
            time.sleep(2)
        return ""


# ------------------------------------------------------------------ manual
class ManualMail:
    name = "manual"
    manual = True

    def __init__(self, email=""):
        self.email = email
        self.password = "(manual)"

    def create(self):
        return bool(self.email)

    def poll(self, timeout):
        return ""


# ------------------------------------------------------------------ imap
class IMAPMail:
    name = "imap"

    def __init__(self, user, password, host="imap.gmail.com"):
        self.email = user
        self.password = password
        self.host = host

    def create(self):
        if not (self.email and self.password):
            return False
        log(f"[*] using imap inbox {self.email}")
        return True

    def poll(self, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                box = imaplib.IMAP4_SSL(self.host, 993)
                box.login(self.email, self.password)
                box.select("INBOX")
                typ, data = box.search(None, "ALL")
                ids = data[0].split()[-20:] if typ == "OK" else []
                for mid in reversed(ids):
                    typ, hdr_data = box.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT TO)])")
                    if typ != "OK" or not hdr_data or not hdr_data[0]:
                        continue
                    hdr = email.message_from_bytes(hdr_data[0][1])
                    sender = (_decode_header(hdr.get("From", "")) + " " +
                              _decode_header(hdr.get("Subject", ""))).lower()
                    if "facebook" not in sender and "meta" not in sender:
                        continue
                    recipient = _decode_header(hdr.get("To", "")).lower()
                    if self.email.lower() not in recipient:
                        continue
                    typ, body_data = box.fetch(mid, "(BODY.PEEK[])")
                    if typ != "OK" or not body_data or not body_data[0]:
                        continue
                    body = email.message_from_bytes(body_data[0][1])
                    match = CODE_RE.search(_imap_body(body)) or CODE_RE_8.search(_imap_body(body))
                    if match:
                        code = match.group(1)
                        if code not in _seen_codes:
                            _seen_codes.add(code)
                            box.logout()
                            return code
                box.logout()
            except Exception:
                pass
            time.sleep(3)
        return ""

# ------------------------------------------------------------------ webdriver
class _WD:
    KEY = "element-6066-11e4-a52e-4f735466cecf"

    def __init__(self, base, engine="chrome"):
        self.base = base.rstrip("/")
        self.engine = engine
        self.session_id = None

    def _s(self, path):
        return f"/session/{self.session_id}{path}"

    def _req(self, method, path, body=None, timeout=90):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = response.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8", "ignore")
            error = RuntimeError(f"{method} {path} -> {exc.code}: {payload[:200]}")
            error.status = exc.code
            raise error
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            return {"raw": payload}

    def alive(self):
        if not self.session_id:
            return False
        try:
            self._req("GET", self._s("/url"), timeout=5)
            return True
        except Exception:
            return False

    def new_session(self, profile=None, cache=None):
        profile = profile or PROFILE_DIR
        cache = cache or CACHE_DIR
        if self.engine == "firefox":
            args = ["-no-remote"]
            flag = firefox_headless_flag()
            if flag:
                args.extend([flag, "--width=1100", "--height=900"])
            capabilities = {
                "capabilities": {
                    "alwaysMatch": {
                        "browserName": "firefox",
                        "pageLoadStrategy": "eager",
                        "moz:firefoxOptions": {
                            "binary": FIREFOX_BIN,
                            "args": args,
                            "prefs": {
                                "permissions.default.image": 2,
                                "dom.ipc.processCount": 1 if LOW_SPEC else 4,
                                "browser.startup.page": 0,
                                "browser.startup.homepage": "about:blank",
                                "browser.shell.checkDefaultBrowser": False,
                                "browser.sessionstore.resume_from_crash": False,
                                "toolkit.telemetry.enabled": False,
                                "toolkit.telemetry.reportingpolicy.firstRun": False,
                                "datareporting.policy.dataSubmissionEnabled": False,
                                "media.peerconnection.enabled": False,
                                "dom.webnotifications.enabled": False,
                                "geo.enabled": False,
                                "network.prefetch-next": False,
                                "network.dns.disablePrefetch": True,
                                "network.dns.disableIPv6": True,
                                "intl.accept_languages": "en-US, en",
                            },
                        },
                    }
                }
            }
            response = self._req("POST", "/session", capabilities, timeout=120)
        else:
            args = [
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                f"--js-flags=--max-old-space-size={128 if LOW_SPEC else JS_HEAP} --max-semi-space-size=4",
                "--renderer-process-limit=1",
                "--disable-features=NetworkServiceInProcess2,TranslateUI,VizDisplayCompositor",
                "--disable-blink-features=AutomationControlled",
                f"--user-data-dir={profile}",
                f"--disk-cache-dir={cache}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-default-apps",
                "--disable-component-extensions-with-background-pages",
                "--disable-background-networking",
                "--disable-logging",
                "--log-level=3",
                "--disable-session-crashed-bubble",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--blink-settings=imagesEnabled=false",
                "--disable-remote-fonts",
                "--mute-audio",
                "--hidescrollbars",
                "--window-size=1100,900",
                f"--user-agent={DESKTOP_UA}",
                "--disable-breakpad",
                "--disable-crash-reporter",
                "--noerrdialogs",
                "--disable-component-update",
                "--disable-domain-reliability",
                "--disable-sync",
                "--metrics-recording-only",
                "--no-pings",
            ]
            if PROXY:
                args.append(f"--proxy-server={PROXY}")
            args.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
            if LOW_SPEC:
                args.extend(["--single-process", "--no-zygote"])
            flag = headless_flag()
            if flag:
                args.append(flag)
            capabilities = {
                "capabilities": {
                    "alwaysMatch": {
                        "browserName": "chrome",
                        "pageLoadStrategy": "none",
                        "goog:loggingPrefs": {"performance": "ALL"},
                        "goog:chromeOptions": {"binary": CHROME_BIN, "args": args},
                    }
                }
            }
            response = self._req("POST", "/session", capabilities, timeout=90)
        self.session_id = (
            response.get("value", {}).get("sessionId") or response.get("sessionId")
        )
        if not self.session_id:
            raise RuntimeError("session create failed")
        if self.engine != "firefox":
            try:
                self._req("POST", self._s("/chromium/send_command"), {
                    "cmd": "Page.addScriptToEvaluateOnNewDocument",
                    "params": {"source": STEALTH_JS},
                }, timeout=10)
            except Exception as exc:
                log(f"[!] stealth inject failed: {type(exc).__name__}: {exc}")
        try:
            self._req("POST", self._s("/timeouts"),
                      {"pageLoad": 60000, "script": 30000, "implicit": 0}, timeout=10)
        except Exception:
            pass
        return self.session_id

    def nav(self, url):
        return self._req("POST", self._s("/url"), {"url": url}, timeout=90)

    def find(self, selector, timeout=25, using="css selector"):
        end = time.time() + timeout
        start = time.time()
        last = None
        while time.time() < end:
            try:
                value = self._req(
                    "POST", self._s("/element"),
                    {"using": using, "value": selector}, timeout=15,
                ).get("value", {})
                if self.KEY in value:
                    return value[self.KEY]
            except Exception as exc:
                if session_dead(exc):
                    raise RuntimeError(f"browser session died: {str(exc)[:140]}") from exc
                last = exc
            waited = time.time() - start
            time.sleep(0.07 if waited < 0.8 else (0.16 if waited < 3 else 0.3))
        return None

    def _act(self, selector, action, using="css selector", tries=8, timeout=10):
        for _ in range(tries):
            element = self.find(selector, timeout=timeout, using=using)
            if not element:
                time.sleep(0.4)
                continue
            try:
                return action(element)
            except Exception as exc:
                if "stale" in str(exc).lower() or "detached" in str(exc).lower():
                    time.sleep(0.4)
                    continue
                raise
        return None

    def click(self, selector, using="css selector", timeout=10):
        return self._act(
            selector,
            lambda e: self._req("POST", self._s(f"/element/{e}/click"), {}, timeout=25),
            using=using, timeout=timeout,
        )

    def text(self, selector, using="css selector", timeout=10):
        return self._act(
            selector,
            lambda e: self._req("GET", self._s(f"/element/{e}/text"), timeout=15).get("value", ""),
            using=using, timeout=timeout,
        )

    def attr(self, selector, name, using="css selector", timeout=10):
        return self._act(
            selector,
            lambda e: self._req(
                "GET", self._s(f"/element/{e}/attribute/{name}"), timeout=15).get("value"),
            using=using, timeout=timeout,
        )

    def send(self, selector, value, using="css selector", timeout=10):
        return self._act(
            selector,
            lambda e: self._req(
                "POST", self._s(f"/element/{e}/value"), {"text": value}, timeout=15),
            using=using, timeout=timeout,
        )

    def send_visible(self, selector, value, using="css selector", timeout=15):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            for element in self.find_all(selector, using=using, timeout=5) or []:
                if not self.displayed(element, timeout=4):
                    continue
                try:
                    self._req(
                        "POST", self._s(f"/element/{element}/value"),
                        {"text": value}, timeout=15,
                    )
                    return True
                except Exception as exc:
                    last = exc
                    if "not interactable" not in str(exc).lower():
                        raise
            time.sleep(0.4)
        if last is not None:
            raise last
        return False

    def click_visible(self, selector, using="css selector", timeout=10):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            for element in self.find_all(selector, using=using, timeout=5) or []:
                if not self.displayed(element, timeout=4):
                    continue
                try:
                    self._req("POST", self._s(f"/element/{element}/click"), {}, timeout=20)
                    return True
                except Exception as exc:
                    last = exc
                    message = str(exc).lower()
                    if "not interactable" in message or "stale" in message:
                        continue
                    raise
            time.sleep(0.4)
        if last is not None:
            raise last
        return False

    def displayed(self, element, timeout=8):
        try:
            return bool(self._req(
                "GET", self._s(f"/element/{element}/displayed"), timeout=timeout
            ).get("value"))
        except Exception:
            return False

    def find_visible(self, selectors, timeout=20):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for selector in selectors:
                element = self.find(selector, timeout=3)
                if element and self.displayed(element):
                    return selector, element
            time.sleep(0.3)
        return None, None

    def find_all(self, selector, using="css selector", timeout=10):
        try:
            values = self._req(
                "POST", self._s("/elements"),
                {"using": using, "value": selector}, timeout=timeout,
            ).get("value", []) or []
        except Exception:
            return []
        return [value[self.KEY] for value in values if isinstance(value, dict) and self.KEY in value]

    def value_of(self, element, timeout=8):
        try:
            return self._req(
                "GET", self._s(f"/element/{element}/attribute/value"), timeout=timeout
            ).get("value") or ""
        except Exception:
            return ""

    def press(self, keys):
        actions = []
        for key in keys:
            actions.append({"type": "keyDown", "value": key})
            actions.append({"type": "keyUp", "value": key})
        return self._req("POST", self._s("/actions"),
                         {"actions": [{"type": "key", "id": "kb", "actions": actions}]}, timeout=25)

    def body(self):
        text = self.text("body", timeout=5)
        return text or ""

    def url(self):
        try:
            return self._req("GET", self._s("/url"), timeout=8).get("value", "") or ""
        except Exception:
            return ""

    def execute(self, script, args=None):
        return self._req(
            "POST", self._s("/execute/sync"),
            {"script": script, "args": args or []}, timeout=20,
        ).get("value")

    def execute_async(self, script, args=None, timeout=40):
        return self._req(
            "POST", self._s("/execute/async"),
            {"script": script, "args": args or []}, timeout=timeout,
        ).get("value")

    def ready_state(self):
        try:
            return str(self.execute(
                "return (document.title || '-') + ' | loading=' + document.readyState + "
                "' | chars=' + (document.body ? String(document.body.innerText.length) : '-1') + "
                "' | ' + location.href;"
            ) or "")
        except Exception:
            return ""

    def cookies(self):
        try:
            return self._req("GET", self._s("/cookie"), timeout=15).get("value", []) or []
        except Exception:
            return []

    def cookie_dict(self):
        return {c.get("name"): c.get("value") for c in self.cookies() if c.get("name")}

    def screenshot(self, path):
        try:
            data = self._req("GET", self._s("/screenshot"), timeout=25).get("value", "")
            if data:
                with open(path, "wb") as handle:
                    handle.write(base64.b64decode(data))
                return True
        except Exception:
            pass
        return False

    def quit(self):
        try:
            self._req("DELETE", self._s(""), timeout=10)
        except Exception:
            pass


ANDROID_JS_HELPERS = r"""
function __chandQuery(u, s) {
  if (u === 'xpath') {
    const r = document.evaluate(s, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
    const a = [];
    for (let i = 0; i < r.snapshotLength; i++) a.push(r.snapshotItem(i));
    return a;
  }
  return Array.prototype.slice.call(document.querySelectorAll(s));
}
function __chandAt(u, s, i) {
  const a = __chandQuery(u, s);
  const el = a[i];
  if (!el) throw new Error('stale element reference');
  return el;
}
function __chandVis(e) {
  return !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
}
function __chandSet(el, value) {
  try { el.focus(); } catch (e) {}
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const desc = Object.getOwnPropertyDescriptor(proto, 'value');
  const text = String(value);
  if (desc && desc.set) desc.set.call(el, text); else el.value = text;
  el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  try { el.dispatchEvent(new FocusEvent('blur', { bubbles: true })); } catch (e) {}
}
"""

ANDROID_COUNT_JS = ANDROID_JS_HELPERS + r"""
return __chandQuery(arguments[0], arguments[1]).length;
"""

ANDROID_CLICK_JS = ANDROID_JS_HELPERS + r"""
const el = __chandAt(arguments[0], arguments[1], arguments[2]);
try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
if (el.disabled) throw new Error('element not interactable');
el.click();
return true;
"""

ANDROID_TEXT_JS = ANDROID_JS_HELPERS + r"""
const el = __chandAt(arguments[0], arguments[1], arguments[2]);
return (el.innerText || el.textContent || '').trim();
"""

ANDROID_ATTR_JS = ANDROID_JS_HELPERS + r"""
const el = __chandAt(arguments[0], arguments[1], arguments[2]);
const name = arguments[3];
if (name === 'value') return el.value == null ? '' : String(el.value);
const out = el.getAttribute(name);
return out == null ? null : String(out);
"""

ANDROID_SEND_JS = ANDROID_JS_HELPERS + r"""
const el = __chandAt(arguments[0], arguments[1], arguments[2]);
if (el.disabled || el.readOnly) throw new Error('element not interactable');
__chandSet(el, arguments[3]);
return true;
"""

ANDROID_SHOWN_JS = ANDROID_JS_HELPERS + r"""
const el = __chandAt(arguments[0], arguments[1], arguments[2]);
return __chandVis(el);
"""

ANDROID_PRESS_JS = ANDROID_JS_HELPERS + r"""
const keys = arguments[0] || [];
const el = document.activeElement;
for (const key of keys) {
  if (key === '\ue007') {
    if (el) {
      try { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true })); } catch (e) {}
      try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true })); } catch (e) {}
    }
    const form = (el && el.form) || document.querySelector('form');
    if (form && form.requestSubmit) { try { form.requestSubmit(); } catch (e) {} }
    const btn = Array.prototype.slice.call(document.querySelectorAll('button, [role=button]'))
      .find((b) => __chandVis(b) && /continue|confirm|next|submit/i.test(b.innerText || ''));
    if (btn) btn.click();
  } else if (/^[0-9]$/.test(key) && el && 'value' in el) {
    const next = String(el.value || '') + key;
    __chandSet(el, next);
    try { el.dispatchEvent(new KeyboardEvent('keydown', { key: key, bubbles: true, cancelable: true })); } catch (e) {}
    try { el.dispatchEvent(new KeyboardEvent('keyup', { key: key, bubbles: true, cancelable: true })); } catch (e) {}
  } else if (key === '\ue00c' && el) {
    try { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, cancelable: true })); } catch (e) {}
    try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, cancelable: true })); } catch (e) {}
  }
}
return true;
"""


class AndroidWD(_WD):
    """WebDriver-shaped facade over the embedded GeckoView engine."""

    KEY = "element-6066-11e4-a52e-4f735466cecf"

    def __init__(self, base=None, engine="firefox", lane="fb0"):
        super().__init__("android://embedded", engine)
        self.session_id = "android"
        self.engine = "firefox"
        self.lane = str(lane or "fb0")

    def _s(self, path):
        return path

    def _handle(self, using, selector, index):
        raw = json.dumps({"u": using, "s": selector, "i": index}, separators=(",", ":"))
        return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")

    def _decode(self, handle):
        pad = "=" * ((-len(handle)) % 4)
        try:
            data = json.loads(base64.urlsafe_b64decode(handle + pad).decode("utf-8"))
            return str(data["u"]), str(data["s"]), int(data["i"])
        except Exception as exc:
            raise RuntimeError("stale element reference") from exc

    def _js(self, script, args=None, timeout=25):
        return _ANDROID.exec_js(self.lane, script, json.dumps(args or []), int(timeout * 1000))

    def _js_async(self, script, args=None, timeout=40):
        return _ANDROID.exec_js(self.lane, script, json.dumps(args or []),
                                int(timeout * 1000), True)

    def _req(self, method, path, body=None, timeout=90):
        body = body or {}
        if not ANDROID_EMBEDDED or _ANDROID is None:
            raise RuntimeError("embedded engine unavailable")

        if path.endswith("/url"):
            if method == "POST":
                _ANDROID.navigate(self.lane, str(body.get("url") or ""))
                return {"value": None}
            return {"value": _ANDROID.url(self.lane)}

        if path.endswith("/cookie"):
            if method == "DELETE":
                _ANDROID.clear_cookies(self.lane)
                return {"value": None}
            return {"value": _ANDROID.cookies(self.lane)}

        if path.endswith("/execute/sync"):
            script = str(body.get("script") or "")
            args = body.get("args") or []
            return {"value": self._js(script, args, timeout=timeout)}

        if path.endswith("/execute/async"):
            script = str(body.get("script") or "")
            args = body.get("args") or []
            return {"value": self._js_async(script, args, timeout=timeout)}

        if path.endswith("/actions"):
            keys = []
            for group in (body.get("actions") or []):
                for action in (group.get("actions") or []):
                    if action.get("type") == "keyDown":
                        keys.append(str(action.get("value") or ""))
            return {"value": self._js(ANDROID_PRESS_JS, [keys], timeout=timeout)}

        if path.endswith("/element"):
            using = str(body.get("using") or "css selector")
            selector = str(body.get("value") or "")
            count = int(self._js(ANDROID_COUNT_JS, [using, selector], timeout=timeout) or 0)
            if count < 1:
                return {"value": {}}
            return {"value": {self.KEY: self._handle(using, selector, 0)}}

        if path.endswith("/elements"):
            using = str(body.get("using") or "css selector")
            selector = str(body.get("value") or "")
            count = int(self._js(ANDROID_COUNT_JS, [using, selector], timeout=timeout) or 0)
            return {"value": [{self.KEY: self._handle(using, selector, index)}
                              for index in range(min(count, 400))]}

        match = re.search(r"/element/([^/]+)/(.+)$", path)
        if match:
            using, selector, index = self._decode(urllib.parse.unquote(match.group(1)))
            action = match.group(2)
            if action == "click":
                return {"value": self._js(ANDROID_CLICK_JS, [using, selector, index], timeout=timeout)}
            if action == "text":
                return {"value": self._js(ANDROID_TEXT_JS, [using, selector, index], timeout=timeout)}
            if action.startswith("attribute/"):
                name = urllib.parse.unquote(action.split("/", 1)[1])
                return {"value": self._js(ANDROID_ATTR_JS, [using, selector, index, name], timeout=timeout)}
            if action == "displayed":
                return {"value": bool(self._js(ANDROID_SHOWN_JS, [using, selector, index], timeout=timeout))}
            if action == "value":
                text = str(body.get("text") or "")
                return {"value": self._js(ANDROID_SEND_JS, [using, selector, index, text], timeout=timeout)}
            raise RuntimeError(f"unsupported element action: {action}")

        if path.endswith("/screenshot"):
            return {"value": ""}

        if method == "DELETE":
            return {"value": None}

        raise RuntimeError(f"unsupported embedded command: {method} {path}")

    def new_session(self, profile=None, cache=None):
        _ANDROID.reset(self.lane)
        self.session_id = "android"
        return self.session_id

    def alive(self):
        try:
            return bool(_ANDROID.alive(self.lane))
        except Exception:
            return False

    def screenshot(self, path):
        return False

    def quit(self):
        pass


def WD(base=None, engine="chrome", lane="fb0"):
    if ANDROID_EMBEDDED:
        return AndroidWD(base, engine, lane)
    if engine == "blood":
        import chand_blood
        return chand_blood.WD(base, engine, lane)
    return _WD(base, engine)

# ------------------------------------------------------------------ driver
def clean_profile_locks():
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile"):
        path = os.path.join(PROFILE_DIR, name)
        try:
            if os.path.lexists(path):
                os.remove(path)
        except OSError:
            pass


def stop_process_group(proc):
    if not proc:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=4)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def start_chromedriver():
    clean_profile_locks()
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    port = holder.getsockname()[1]
    holder.close()
    debug_log = bool(os.environ.get("CHAND_DEBUG_LOG", "").strip())
    log_path = CD_LOG if debug_log else os.devnull
    handle = open(log_path, "a")
    driver_args = [CHROMEDRIVER_PATH, f"--port={port}", "--log-path=/dev/null"]
    driver_args.append("--verbose" if debug_log else "--silent")
    try:
        proc = subprocess.Popen(
            driver_args,
            stdout=handle, stderr=handle,
            start_new_session=True,
        )
    except Exception:
        handle.close()
        raise
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/status", timeout=1) as response:
                if response.status == 200:
                    return proc, base, handle
        except Exception:
            time.sleep(0.25)
    stop_process_group(proc)
    handle.close()
    raise RuntimeError("chromedriver never answered /status")


def start_geckodriver():
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    port = holder.getsockname()[1]
    holder.close()
    debug_log = bool(os.environ.get("CHAND_DEBUG_LOG", "").strip())
    handle = open(GD_LOG if debug_log else os.devnull, "a")
    driver_args = [GECKODRIVER_PATH, "--port", str(port), "--log", "debug" if debug_log else "fatal"]
    try:
        proc = subprocess.Popen(
            driver_args,
            stdout=handle, stderr=handle,
            start_new_session=True,
        )
    except Exception:
        handle.close()
        raise
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/status", timeout=1) as response:
                if response.status == 200:
                    return proc, base, handle
        except Exception:
            time.sleep(0.25)
    stop_process_group(proc)
    handle.close()
    raise RuntimeError("geckodriver never answered /status")


def start_driver(engine):
    if ANDROID_EMBEDDED:
        return None, "android", None
    if engine == "blood":
        import chand_blood
        try:
            server = chand_blood.ensure_server()
        except Exception as exc:
            raise RuntimeError(f"blood browser unavailable: {exc}") from exc
        return None, server["base"], None
    if engine == "firefox":
        if not FIREFOX_BIN or not os.access(FIREFOX_BIN, os.X_OK):
            raise RuntimeError(
                "firefox not found; install it (pkg install firefox) or set FIREFOX_BIN"
            )
        if not GECKODRIVER_PATH or not os.access(GECKODRIVER_PATH, os.X_OK):
            raise RuntimeError(
                "geckodriver not found; install it (pkg install geckodriver) or set GECKODRIVER_PATH"
            )
        return start_geckodriver()
    if not CHROME_BIN or not os.access(CHROME_BIN, os.X_OK):
        raise RuntimeError(
            "chromium not found; install it (pkg install chromium) or set CHROME_BIN"
        )
    if not CHROMEDRIVER_PATH or not os.access(CHROMEDRIVER_PATH, os.X_OK):
        raise RuntimeError(
            "chromedriver not found; install it (pkg install chromedriver) or set CHROMEDRIVER_PATH"
        )
    return start_chromedriver()

# ------------------------------------------------------------------ registration
UP = "\ue013"
DOWN = "\ue015"
HOME_KEY = "\ue011"
ENTER = "\ue007"

LOWER = "'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'"
SUBMIT_XPATH = (
    "//*[self::div or self::button][@role='button' or self::button]"
    f"[translate(normalize-space(.),{LOWER})='submit']"
)
CONTINUE_XPATH = (
    f"//*[self::button or @role='button'][translate(normalize-space(.),{LOWER})='continue']"
)
RESEND_MENU_XPATH = (
    "//*[self::button or @role='button']"
    f"[contains(translate(normalize-space(.),{LOWER}),'didn')]"
)
RESEND_ITEM_XPATH = (
    f"//*[translate(normalize-space(.),{LOWER})='resend confirmation code']"
)
CODE_FIELDS = (
    'input[placeholder*="confirmation code" i]',
    'input[aria-label*="confirmation code" i]',
    'input[placeholder*="code" i]',
    'input[autocomplete="one-time-code"]',
    'input[name="code"]',
    'input[type="tel"]',
    'input[type="number"]',
)
CODE_CONTINUE_XPATH = (
    "//*[self::button or @role='button' or self::div]"
    "[contains(translate(normalize-space(.)," + LOWER + "),'continue')"
    " or contains(translate(normalize-space(.)," + LOWER + "),'confirm')"
    " or contains(translate(normalize-space(.)," + LOWER + "),'next')]"
)


BULK_FILL_JS = r"""
const payload = arguments[0] || {};
const set = (sel, value) => {
  const el = document.querySelector(sel);
  if (!el) return false;
  try { el.focus(); } catch (e) {}
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const desc = Object.getOwnPropertyDescriptor(proto, 'value');
  if (desc && desc.set) desc.set.call(el, value); else el.value = value;
  el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: value }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  try { el.dispatchEvent(new FocusEvent('blur', { bubbles: true })); } catch (e) {}
  return el.value === value;
};
const results = {};
for (const key of Object.keys(payload)) results[key] = set(payload[key][0], payload[key][1]);
const email = document.querySelector('input[autocomplete="email"]');
return { fields: results, email: email ? email.value : '' };
"""

STEALTH_JS = r"""
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
window.chrome = window.chrome || {};
window.chrome.runtime = window.chrome.runtime || {};
window.chrome.app = window.chrome.app || { isInstalled: false };
window.chrome.csi = window.chrome.csi || function () { return {}; };
window.chrome.loadTimes = window.chrome.loadTimes || function () { return {}; };
const _query = window.navigator.permissions && window.navigator.permissions.query;
if (_query) {
  window.navigator.permissions.query = (p) =>
    p && p.name === 'notifications'
      ? Promise.resolve({ state: Notification.permission, onchange: null })
      : _query.call(window.navigator.permissions, p);
}
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });
Object.defineProperty(navigator, 'deviceMemory', { get: () => 8 });
const _getParameter = WebGLRenderingContext.prototype.getParameter;
WebGLRenderingContext.prototype.getParameter = function (p) {
  if (p === 37445) return 'Intel Inc.';
  if (p === 37446) return 'Intel Iris OpenGL Engine';
  return _getParameter.call(this, p);
};
"""

SUBMIT_JS = r"""
const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
const btn = [...document.querySelectorAll('[role=button], button')].filter(vis)
  .find((e) => (e.innerText || '').trim().toLowerCase() === 'submit');
if (!btn) return false;
btn.click();
return true;
"""


MONTHS = ["January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]

COMBO_LABELS = {
    "day": ("Select day", "Day", "Birthday day"),
    "month": ("Select month", "Month", "Birthday month"),
    "year": ("Select year", "Year", "Birthday year"),
    "gender": ("Gender", "Select your gender"),
}

COMBO_READ_JS = r"""
const specs = {
  day: ['Select day', 'Day', 'Birthday day'],
  month: ['Select month', 'Month', 'Birthday month'],
  year: ['Select year', 'Year', 'Birthday year'],
  gender: ['Gender', 'Select your gender'],
};
const bad = new Set([
  'day', 'month', 'year', 'gender', 'date of birth', 'birthday',
  'select day', 'select month', 'select year', 'select your gender',
  'select your date of birth', 'select your gender.',
]);
const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const strip = (raw) => {
  const lines = String(raw || '').split('\n').map(norm).filter(Boolean);
  const out = [];
  for (let line of lines) {
    let low = line.toLowerCase();
    if (bad.has(low) || low.startsWith('select ')) continue;
    for (const label of ['Select day', 'Select month', 'Select year', 'Day', 'Month', 'Year', 'Gender', 'Select your gender']) {
      const lowLabel = label.toLowerCase();
      if (low.startsWith(lowLabel + ' ')) {
        const rest = line.slice(label.length).trim();
        if (rest) { line = rest; low = rest.toLowerCase(); }
      }
    }
    if (!line || bad.has(low) || low.startsWith('select ')) continue;
    out.push(line);
  }
  return out.length ? out[out.length - 1] : '?';
};
const read = (labels) => {
  for (const label of labels) {
    const el = document.querySelector('[aria-label="' + label + '"]');
    if (!el) continue;
    if (el.tagName === 'SELECT') {
      const opt = el.options[el.selectedIndex];
      const text = opt ? norm(opt.textContent) : '';
      return text && !bad.has(text.toLowerCase()) ? text : '?';
    }
    const value = strip(el.innerText || el.textContent || '');
    if (value !== '?') return value;
  }
  return '?';
};
const nativeDate = () => {
  const el = document.querySelector('input[autocomplete="bday"], input[name="birthday"], input[type="date"]');
  if (!el || !(el.offsetWidth || el.offsetHeight || el.getClientRects().length)) return null;
  const raw = String(el.value || '').trim();
  const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const months = ['January', 'February', 'March', 'April', 'May', 'June',
                  'July', 'August', 'September', 'October', 'November', 'December'];
  const idx = parseInt(m[2], 10) - 1;
  if (idx < 0 || idx > 11) return null;
  return [String(parseInt(m[3], 10)), months[idx], m[1]];
};
let d = read(specs.day);
let mo = read(specs.month);
let y = read(specs.year);
if (d === '?' || mo === '?' || y === '?') {
  const nd = nativeDate();
  if (nd) {
    if (d === '?') d = nd[0];
    if (mo === '?') mo = nd[1];
    if (y === '?') y = nd[2];
  }
}
const g = read(specs.gender);
return [d, mo, y, g].join('/');
"""

DOB_WAIT_JS = r"""
const done = arguments[arguments.length - 1];
const budget = Number(arguments[0] || 2200);
const grace = Number(arguments[1] || 1100);
const t0 = Date.now();
const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
const combos = () => {
  for (const label of ['Select day', 'Select month', 'Select year', 'Gender']) {
    const el = document.querySelector('[aria-label="' + label + '"]');
    if (!el || !vis(el)) return false;
  }
  return true;
};
const dateInput = () => {
  const el = document.querySelector('input[autocomplete="bday"], input[name="birthday"], input[type="date"]');
  return el && vis(el) ? el : null;
};
const tick = () => {
  if (combos()) return done('combos');
  if (dateInput() && Date.now() - t0 >= grace) return done('date');
  if (Date.now() - t0 > budget) return done('none');
  setTimeout(tick, 20);
};
tick();
"""

NATIVE_DATE_JS = r"""
const value = String(arguments[0] || '');
const el = document.querySelector('input[autocomplete="bday"], input[name="birthday"], input[type="date"]');
if (!el) return '';
try { el.focus(); } catch (e) {}
const desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
if (desc && desc.set) desc.set.call(el, value); else el.value = value;
try {
  el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: value }));
} catch (e) {
  el.dispatchEvent(new Event('input', { bubbles: true }));
}
el.dispatchEvent(new Event('change', { bubbles: true }));
try { el.dispatchEvent(new FocusEvent('blur', { bubbles: true })); } catch (e) {}
return String(el.value || '');
"""

COMBO_NATIVE_JS = r"""
const labels = arguments[0] || [];
const aliases = (arguments[1] || []).map((s) => String(s).replace(/\s+/g, ' ').trim().toLowerCase());
const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim().toLowerCase();
for (const label of labels) {
  const el = document.querySelector('[aria-label="' + label + '"]');
  if (!el || el.tagName !== 'SELECT') continue;
  const hit = Array.from(el.options).find((o) =>
    aliases.includes(norm(o.textContent)) || aliases.includes(norm(o.value)));
  if (!hit) continue;
  const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
  if (desc && desc.set) desc.set.call(el, hit.value); else el.value = hit.value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
}
return false;
"""

COMBO_PICK_JS = r"""
const args = Array.prototype.slice.call(arguments);
const done = args.pop();
const labels = (args[0] || [])
  .map((s) => String(s).replace(/\s+/g, ' ').trim().toLowerCase())
  .filter(Boolean);
const aliases = (args[1] || [])
  .map((s) => String(s).replace(/\s+/g, ' ').trim().toLowerCase())
  .filter(Boolean);
const budget = Math.max(1800, Number(args[2] || 3500));
const t0 = Date.now();
const softDeadline = t0 + budget;
const grace = 1200;
const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const low = (s) => norm(s).toLowerCase();
const labelSet = new Set(labels);
const badLabels = new Set(labels.concat([
  'day', 'month', 'year', 'gender', 'date of birth', 'birthday',
  'select day', 'select month', 'select year', 'select your gender',
]));
const isOwnLabel = (t) => {
  const l = low(t);
  return badLabels.has(l) || l.startsWith('select ');
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const findCombo = () => {
  const all = Array.from(document.querySelectorAll('[aria-label], select'));
  let cands = all.filter((el) => {
    if (el.getAttribute('role') === 'listbox') return false;
    if (!labelSet.has(low(el.getAttribute('aria-label')))) return false;
    return vis(el);
  });
  if (!cands.length) {
    cands = all.filter((el) => el.getAttribute('role') !== 'listbox' &&
      labelSet.has(low(el.getAttribute('aria-label'))));
  }
  cands.sort((a, b) => {
    const score = (e) => (e.tagName === 'SELECT' ? 3 : 0) +
      (e.getAttribute('role') === 'combobox' ? 2 : 0) +
      (e.getAttribute('aria-haspopup') ? 1 : 0);
    return score(b) - score(a);
  });
  return cands[0] || null;
};
const displayValue = (combo) => {
  if (!combo) return '';
  if (combo.tagName === 'SELECT') {
    const opt = combo.options[combo.selectedIndex];
    const text = opt ? norm(opt.textContent) : '';
    return text && !isOwnLabel(text) ? text : '';
  }
  const raw = combo.innerText || combo.textContent || '';
  const lines = String(raw).split('\n').map(norm).filter(Boolean);
  let value = '';
  for (const line of lines) {
    if (isOwnLabel(line)) continue;
    value = line;
  }
  return value;
};
const aliasMatch = (text) => aliases.includes(low(text));
const fire = (el) => {
  try { el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
  try { el.focus && el.focus(); } catch (e) {}
  const types = ['pointerover', 'pointerenter', 'pointerdown', 'mousedown',
                 'pointerup', 'mouseup', 'click'];
  for (const type of types) {
    let ev;
    try {
      if (type.startsWith('pointer')) {
        ev = new PointerEvent(type, {
          bubbles: type !== 'pointerenter', cancelable: true, view: window,
          button: 0, buttons: type === 'pointerdown' ? 1 : 0,
          pointerId: 1, pointerType: 'mouse', isPrimary: true,
        });
      } else {
        ev = new MouseEvent(type, {
          bubbles: true, cancelable: true, view: window,
          button: 0, buttons: type === 'mousedown' ? 1 : 0,
        });
      }
      el.dispatchEvent(ev);
    } catch (e) {}
  }
};
const optionsAll = () => Array.from(document.querySelectorAll('[role=option], option'));
const hiddenLb = (o) => {
  const lb = o && o.closest ? o.closest('[role=listbox]') : null;
  return !!(lb && lb.getAttribute('aria-hidden') === 'true');
};
const visibleOptions = () => optionsAll().filter((o) => vis(o) && !hiddenLb(o));
const optionMatches = (o) => {
  const txt = low(o.textContent);
  if (aliases.includes(txt)) return true;
  const al = low(o.getAttribute('aria-label'));
  if (al && aliases.includes(al)) return true;
  const ti = low(o.getAttribute('title'));
  return !!(ti && aliases.includes(ti));
};
const findMatching = () => {
  const matched = optionsAll().filter(optionMatches);
  if (!matched.length) return null;
  const visible = matched.filter((o) => vis(o) && !hiddenLb(o));
  if (visible.length) return visible[0];
  const allowed = matched.filter((o) => !hiddenLb(o));
  return allowed[0] || null;
};
const scrollBoxes = (opt) => {
  const seen = new Set();
  const boxes = [];
  const add = (node) => {
    if (!node || seen.has(node) || node === document.body || node === document.documentElement) return;
    if (node.scrollHeight > node.clientHeight + 4) { seen.add(node); boxes.push(node); }
  };
  let node = opt ? opt.parentElement : null;
  let hops = 0;
  while (node && node !== document.body && hops < 8) { add(node); node = node.parentElement; hops += 1; }
  const lb = opt && opt.closest ? opt.closest('[role=listbox]') : null;
  if (lb) {
    add(lb);
    for (const child of Array.from(lb.querySelectorAll('*'))) {
      if (child.scrollHeight > child.clientHeight + 4) add(child);
    }
  }
  return boxes;
};
const bringIntoView = (opt) => {
  try { opt.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
  for (const box of scrollBoxes(opt)) {
    try {
      const hr = opt.getBoundingClientRect();
      const br = box.getBoundingClientRect();
      if (!hr.height && !hr.width) continue;
      const target = box.scrollTop + (hr.top - br.top) - (box.clientHeight - hr.height) / 2;
      box.scrollTop = Math.max(0, Math.min(box.scrollHeight - box.clientHeight, target));
    } catch (e) {}
  }
};
(async () => {
  try {
    let combo = null;
    const findEnd = Math.min(softDeadline, t0 + 1800);
    while (true) {
      combo = findCombo();
      if (combo) break;
      if (Date.now() >= findEnd) return done('');
      await sleep(45);
    }
    if (combo.tagName === 'SELECT') {
      const hit = Array.from(combo.options).find((o) =>
        aliasMatch(o.textContent) || aliasMatch(o.value));
      if (!hit) return done('');
      try {
        const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
        if (desc && desc.set) desc.set.call(combo, hit.value); else combo.value = hit.value;
      } catch (e) { combo.value = hit.value; }
      combo.dispatchEvent(new Event('input', { bubbles: true }));
      combo.dispatchEvent(new Event('change', { bubbles: true }));
      return done(norm(hit.textContent));
    }
    for (let attempt = 0; attempt < 3; attempt++) {
      combo = findCombo() || combo;
      let shown = displayValue(combo);
      if (aliasMatch(shown)) return done(shown);
      if (Date.now() > softDeadline + grace) break;
      const expanded = combo.getAttribute('aria-expanded') === 'true' || visibleOptions().length > 0;
      if (!expanded) {
        fire(combo);
        const waitUntil = Date.now() + 900;
        let opened = false;
        while (Date.now() < waitUntil) {
          await sleep(45);
          combo = findCombo() || combo;
          shown = displayValue(combo);
          if (aliasMatch(shown)) return done(shown);
          if (combo.getAttribute('aria-expanded') === 'true' || visibleOptions().length > 0) {
            opened = true;
            break;
          }
        }
        if (!opened) continue;
      }
      let clicks = 0;
      let lastScroll = 0;
      let wrapped = false;
      const searchEnd = Math.min(Date.now() + 3200, softDeadline + grace);
      while (Date.now() < searchEnd) {
        combo = findCombo() || combo;
        shown = displayValue(combo);
        if (aliasMatch(shown)) return done(shown);
        const openOpts = visibleOptions();
        const isOpen = combo.getAttribute('aria-expanded') === 'true' || openOpts.length > 0;
        if (!isOpen) {
          if (clicks > 0) break;
          if (Date.now() - t0 > 350) break;
        }
        const hit = findMatching();
        if (hit && vis(hit) && !hiddenLb(hit)) {
          bringIntoView(hit);
          const text = norm(hit.textContent);
          fire(hit);
          clicks += 1;
          const checkEnd = Date.now() + 650;
          while (Date.now() < checkEnd) {
            await sleep(45);
            const c2 = findCombo() || combo;
            const v2 = displayValue(c2);
            if (aliasMatch(v2)) return done(v2);
            const stillOpen = c2.getAttribute('aria-expanded') === 'true' || visibleOptions().length > 0;
            if (!stillOpen) break;
          }
          const c3 = findCombo() || combo;
          const v3 = displayValue(c3);
          if (aliasMatch(v3)) return done(v3);
          if (c3.getAttribute('aria-expanded') !== 'true' && visibleOptions().length === 0) break;
          if (clicks >= 2) break;
          continue;
        }
        if (openOpts.length && Date.now() - lastScroll >= 60) {
          lastScroll = Date.now();
          const boxes = scrollBoxes(openOpts[0]);
          for (const box of boxes) {
            const max = box.scrollHeight - box.clientHeight;
            if (max <= 0) continue;
            if (box.scrollTop >= max - 2) {
              if (!wrapped) { box.scrollTop = 0; wrapped = true; }
            } else {
              box.scrollTop = Math.min(max, box.scrollTop + Math.max(140, Math.floor(box.clientHeight * 0.8)));
            }
          }
        } else if (hit) {
          bringIntoView(hit);
        }
        await sleep(50);
      }
      if (Date.now() > softDeadline + grace) break;
    }
    const finalCombo = findCombo();
    const finalValue = displayValue(finalCombo);
    return done(aliasMatch(finalValue) ? finalValue : '');
  } catch (e) {
    return done('');
  }
})();
"""

DOB_DEBUG_JS = r"""
const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const look = /^(select (day|month|year|your gender)|day|month|year|gender)$/i;
const combos = [];
const seen = new Set();
for (const el of document.querySelectorAll('[aria-label], select')) {
  const lab = norm(el.getAttribute('aria-label'));
  if (!look.test(lab) || seen.has(el)) continue;
  seen.add(el);
  combos.push({
    label: lab,
    tag: el.tagName,
    role: el.getAttribute('role'),
    expanded: el.getAttribute('aria-expanded'),
    vis: vis(el),
    text: norm(el.innerText || el.value || '').slice(0, 40),
  });
  if (combos.length >= 8) break;
}
const opts = Array.from(document.querySelectorAll('[role=option]'));
const openOpts = opts.filter((o) => vis(o));
const dateEl = document.querySelector('input[autocomplete="bday"], input[name="birthday"], input[type="date"]');
return JSON.stringify({
  url: location.href.slice(0, 100),
  combos: combos,
  options: opts.length,
  openOptions: openOpts.length,
  sample: openOpts.slice(0, 12).map((o) => norm(o.textContent)),
  date: dateEl ? String(dateEl.value || '') : '',
});
"""


OPTION_PICK_JS = r"""
const args = Array.prototype.slice.call(arguments);
const done = args.pop();
const aliases = (args[0] || [])
  .map((s) => String(s).replace(/\s+/g, ' ').trim().toLowerCase())
  .filter(Boolean);
const budget = Number(args[1] || 1600);
const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const low = (s) => norm(s).toLowerCase();
const matches = (el) => {
  const texts = [el.innerText, el.textContent, el.getAttribute('aria-label'), el.getAttribute('title')];
  return texts.some((t) => aliases.includes(low(t)));
};
const t0 = Date.now();
let lastScroll = 0;
let wrapped = false;
const tick = () => {
  const opts = Array.from(document.querySelectorAll('[role=option]'));
  let direct = null;
  for (const o of opts) {
    const txt = low(o.textContent);
    if (!aliases.includes(txt)) continue;
    if (!direct) direct = o;
    if (vis(o)) { direct = o; break; }
  }
  if (direct) {
    try { direct.click(); } catch (e) {}
    return done(norm(direct.textContent));
  }
  const visible = opts.filter(vis);
  if (visible.length && Date.now() - lastScroll > 30) {
    const seen = new Set();
    const boxes = [];
    const add = (node) => {
      if (!node || seen.has(node) || node === document.body || node === document.documentElement) return;
      if (node.scrollHeight > node.clientHeight + 8) { seen.add(node); boxes.push(node); }
    };
    const box = document.querySelector('[role=listbox]');
    if (box) add(box);
    let node = visible[0].parentElement;
    let hops = 0;
    while (node && node !== document.body && hops < 6) { add(node); node = node.parentElement; hops += 1; }
    for (const scrollBox of boxes) {
      const max = scrollBox.scrollHeight - scrollBox.clientHeight;
      if (max <= 0) continue;
      if (scrollBox.scrollTop >= max - 2) {
        if (!wrapped) { scrollBox.scrollTop = 0; wrapped = true; }
      } else {
        scrollBox.scrollTop = Math.min(max, scrollBox.scrollTop + Math.max(180, Math.floor(scrollBox.clientHeight * 1.2)));
      }
    }
    lastScroll = Date.now();
  }
  if (Date.now() - t0 > budget) return done('');
  setTimeout(tick, 15);
};
tick();
"""


def _combo_norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _combo_aliases(key, value):
    name = str(value)
    if key == "month" and len(name) >= 3:
        base = name[:3].lower()
        out = [name, name[:3]]
        if base == "sep":
            out.extend(["sept", "sept.", "sep."])
        return list(dict.fromkeys(out))
    if key == "day":
        out = [name]
        if name.isdigit():
            out.append(name.zfill(2))
        return out
    return [name]


def _combo_value_ok(key, actual, wanted):
    a = _combo_norm(actual)
    w = _combo_norm(wanted)
    if not a or a == "?" or a.startswith("select ") or a in (
            "day", "month", "year", "gender", "date of birth", "birthday"):
        return False
    if key == "month":
        return a == w or (len(a) >= 3 and len(w) >= 3 and a[:3] == w[:3])
    if key == "day":
        return a.lstrip("0") == w.lstrip("0")
    return a == w


def _combo_click_fallback(wd, labels):
    for label in labels:
        try:
            combo_id = wd.find(f'[aria-label="{label}"]', timeout=0.9)
        except Exception:
            combo_id = None
        if combo_id:
            try:
                wd._req("POST", wd._s(f"/element/{combo_id}/click"), {}, timeout=15)
                return True
            except Exception:
                return False
    return False


def _select_combo(wd, key, value):
    labels = COMBO_LABELS[key]
    aliases = _combo_aliases(key, value)
    budget = 6000 if key == "year" else 4500
    timeout = max(7.5, budget / 1000.0 + 5.0)
    try:
        picked = wd.execute_async(
            COMBO_PICK_JS, [list(labels), aliases, budget],
            timeout=timeout,
        )
    except Exception:
        picked = ""
    return bool(picked and _combo_value_ok(key, picked, value))


def _combo_parts(text):
    return [part.strip() for part in str(text or "").split("/")]


def _combo_ready(parts):
    if len(parts) != 4:
        return False
    for part in parts:
        low = part.strip().lower()
        if not low or low == "?" or low in ("day", "month", "year") or low.startswith("select"):
            return False
    return True


def select_combo(wd, label, value):
    """Backward-compatible single picker used by older callers."""
    key = "day" if "day" in label.lower() else ("month" if "month" in label.lower()
          else ("year" if "year" in label.lower() else "gender"))
    return str(value) if _select_combo(wd, key, value) else ""


def fill_form(wd, first, last, address, password, sex, dob):
    filled = wd._req(
        "POST", wd._s("/execute/sync"),
        {"script": BULK_FILL_JS, "args": [{
            "first": ['input[autocomplete="given-name"]', first],
            "last": ['input[autocomplete="family-name"]', last],
            "email": ['input[autocomplete="email"]', address],
            "password": ['input[autocomplete="new-password"]', password],
        }]},
        timeout=25,
    ).get("value") or {}
    wanted = {
        "day": str(int(dob["day"])),
        "month": MONTHS[max(0, min(11, dob["month"] - 1))],
        "year": str(int(dob["year"])),
        "gender": "Female" if str(sex) == "1" else "Male",
    }
    keys = ("day", "month", "year", "gender")
    iso = f"{int(dob['year']):04d}-{int(dob['month']):02d}-{int(dob['day']):02d}"
    try:
        mode = wd.execute_async(DOB_WAIT_JS, [2200, 1100], timeout=6.0) or "none"
    except Exception:
        mode = "none"

    def read_parts():
        return _combo_parts(wd.execute(COMBO_READ_JS) or "")

    def ready_and_ok(parts):
        return _combo_ready(parts) and all(
            _combo_value_ok(keys[i], parts[i], wanted[keys[i]]) for i in range(4))

    def native_value():
        try:
            return str(wd.execute(r"""
const el = document.querySelector('input[autocomplete="bday"], input[name="birthday"], input[type="date"]');
if (!el || !(el.offsetWidth || el.offsetHeight || el.getClientRects().length)) return '';
return String(el.value || '');
""") or "")
        except Exception:
            return ""

    if mode == "date":
        try:
            wd.execute(NATIVE_DATE_JS, [iso])
        except Exception:
            pass
        if native_value() == iso:
            parts = read_parts()
            if not (len(parts) == 4 and _combo_value_ok("gender", parts[3], wanted["gender"])):
                _select_combo(wd, "gender", wanted["gender"])
                parts = read_parts()
            gender_ok = len(parts) == 4 and _combo_value_ok("gender", parts[3], wanted["gender"])
            if gender_ok and native_value() == iso:
                combo_text = f"{wanted['day']}/{wanted['month']}/{wanted['year']}/{wanted['gender']}"
                log(f"[*] dob {combo_text}")
                email_value = filled.get("email") or ""
                if address not in email_value:
                    raise RuntimeError("email field did not take")
                return True
        mode = "combos"

    dob_started = time.time()
    for round_no in range(2):
        if time.time() - dob_started > 35.0:
            break
        parts = read_parts()
        if ready_and_ok(parts):
            break
        for index, key in enumerate(keys):
            if time.time() - dob_started > 35.0:
                break
            current = parts[index] if index < len(parts) else "?"
            if _combo_value_ok(key, current, wanted[key]):
                continue
            _select_combo(wd, key, wanted[key])
        deadline = time.time() + 0.9
        while time.time() < deadline:
            parts = read_parts()
            if ready_and_ok(parts):
                break
            time.sleep(0.08)
        if ready_and_ok(parts):
            break
    combo_text = wd.execute(COMBO_READ_JS) or ""
    parts = _combo_parts(combo_text)
    if not ready_and_ok(parts):
        debug = ""
        try:
            debug = str(wd.execute(DOB_DEBUG_JS) or "")
        except Exception as exc:
            debug = f"debug error: {type(exc).__name__}: {str(exc)[:100]}"
        log(f"[!] dob not set: {combo_text} | {debug[:800]}")
        raise RuntimeError(f"dob not set: {combo_text}")
    log(f"[*] dob {combo_text}")
    email_value = filled.get("email") or ""
    if address not in email_value:
        raise RuntimeError("email field did not take")
    return True


def on_confirm_page(wd):
    url = wd.url().lower()
    if "confirmemail" in url:
        return True
    body = wd.body().lower()
    return "confirmation code" in body or "confirm your account" in body


def dump_confirm(wd, reason=""):
    try:
        lines = [f"reason: {reason}", f"url: {wd.url()}", "", "body:", wd.body()[:6000], "", "inputs:"]
        for element in wd.find_all("input", timeout=8):
            parts = []
            for name in ("type", "name", "id", "placeholder", "aria-label", "autocomplete", "value", "maxlength"):
                try:
                    value = wd._req("GET", wd._s(f"/element/{element}/attribute/{name}"), timeout=6).get("value") or ""
                except Exception:
                    value = ""
                if value:
                    parts.append(f"{name}={value!r}")
            shown = False
            try:
                shown = bool(wd._req("GET", wd._s(f"/element/{element}/displayed"), timeout=6).get("value"))
            except Exception:
                pass
            lines.append(f"  {'visible' if shown else 'hidden'} " + " ".join(parts))
        path = os.path.join(FOLDER_PATH, "confirm_debug.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        log(f"[!] confirm debug -> {path}")
    except Exception as exc:
        log(f"[!] confirm debug failed: {exc}")


def fill_code(wd, code):
    selector, element = wd.find_visible(CODE_FIELDS, timeout=20)
    if not selector:
        for fallback in ('input[type="text"]', 'input:not([type])'):
            for candidate in wd.find_all(fallback, timeout=5):
                if wd.displayed(candidate):
                    selector, element = fallback, candidate
                    break
            if selector:
                break
    if not selector:
        dump_confirm(wd, "code input missing")
        raise RuntimeError("code input not found")
    log(f"[*] code field {selector}")
    wd.click_visible(selector, timeout=10)
    time.sleep(0.4)
    wd.send_visible(selector, code)
    time.sleep(0.8)
    typed = wd.value_of(element)
    if not typed or len(re.sub(r"\D", "", typed)) < 4:
        log("[!] field still empty, typing digits by key events")
        wd.press(list(code))
        time.sleep(0.8)
        typed = wd.value_of(element)
    if not typed:
        dump_confirm(wd, "code field did not take")
        raise RuntimeError("code field did not take")
    try:
        wd.click(CODE_CONTINUE_XPATH, using="xpath", timeout=8)
    except Exception:
        pass
    time.sleep(1.2)
    if on_confirm_page(wd):
        try:
            wd.press([ENTER])
        except Exception:
            pass
        time.sleep(2)
    return True


def request_new_code(wd):
    try:
        wd.click(RESEND_MENU_XPATH, using="xpath")
        time.sleep(1.2)
        wd.click(RESEND_ITEM_XPATH, using="xpath")
        log("[*] resend requested")
        return True
    except Exception:
        return False


def manual_code(address, timeout=120):
    if not sys.stdin.isatty():
        return ""
    log(f"[?] paste the code sent to {address} (blank = skip)")
    try:
        code = input("code> ").strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    return re.sub(r"\D", "", code)


def wait_code(mailbox, address, timeout=180):
    if mailbox is None or getattr(mailbox, "manual", False):
        return manual_code(address, timeout)
    log("[*] waiting for confirmation mail ...")
    deadline = time.time() + timeout
    step = max(10, int(timeout // 3))
    while time.time() < deadline:
        code = mailbox.poll(min(step, max(1, int(deadline - time.time()))))
        if code:
            log(f"[+] code from mail: {code}")
            return code
    return ""


ERROR_SIGNS = (
    "couldn't create your account",
    "couldn’t create your account",
    "we couldn't create",
    "email address may be invalid",
    "email address is invalid",
    "something went wrong",
    "please try again later",
    "we limit how often",
    "too many attempts",
)


def read_body(wd):
    try:
        return wd.body().lower()
    except Exception:
        return ""


def page_error(body):
    for sign in ERROR_SIGNS:
        if sign in body:
            return sign
    return ""


def _android_stopped():
    if ANDROID_EMBEDDED and _ANDROID is not None:
        try:
            return bool(_ANDROID.stopped())
        except Exception:
            return False
    return False


def register_account(mailbox, password, first, last, sex, dob, interactive=True, otp_timeout=240,
                     confirm_mode="landed", engine="auto", lane="fb0"):
    proc = handle = wd = None
    uid = ""
    temp_profile = ""
    temp_cache = ""
    lane = str(lane or "fb0")
    engine = choose_engine({"engine": engine})
    t0 = time.time()

    def phase(label):
        log(f"[*] {label} {time.time() - t0:.1f}s")

    try:
        log(f"[*] engine {engine}")
        proc, base, handle = start_driver(engine)
        phase("driver up")
        wd = WD(base, engine, lane=lane)
        if not ANDROID_EMBEDDED:
            temp_profile = os.path.join(CHROME_HOME, f"reg_{int(time.time())}_{random.randint(1000, 9999)}")
            temp_cache = os.path.join(temp_profile, "cache")
            os.makedirs(temp_cache, exist_ok=True)
        form_ready = False

        def fresh_browser():
            nonlocal proc, handle, base, wd
            try:
                if wd is not None:
                    wd.quit()
            except Exception:
                pass
            if engine == "blood":
                _, base, _ = start_driver("blood")
            elif proc is None or proc.poll() is not None:
                if handle is not None:
                    try:
                        handle.close()
                    except Exception:
                        pass
                proc, base, handle = start_driver(engine)
            wd = WD(base, engine, lane=lane)
            wd.new_session(profile=temp_profile, cache=temp_cache)
            return wd

        fresh_browser()
        phase("session ready")
        log("[*] cleared old facebook cookies")
        for attempt in range(1, 4):
            if not wd.alive():
                log("[*] browser session dead, rebuilding")
                fresh_browser()
            log(f"[*] opening {REG_URL} (try {attempt}/3)")
            try:
                wd.nav(REG_URL)
            except Exception as exc:
                log(f"[!] nav error: {type(exc).__name__}: {str(exc)[:160]}")
                if session_dead(exc):
                    try:
                        fresh_browser()
                        wd.nav(REG_URL)
                    except Exception as exc2:
                        log(f"[!] nav retry failed: {type(exc2).__name__}: {str(exc2)[:160]}")
            try:
                if wd.find('input[autocomplete="given-name"]', timeout=50):
                    form_ready = True
                    phase("form ready")
                    break
            except Exception as exc:
                log(f"[!] wait error: {str(exc)[:160]}")
                try:
                    fresh_browser()
                    wd.nav(REG_URL)
                except Exception:
                    pass
            url = wd.url()
            body = read_body(wd)
            state = wd.ready_state()
            log(f"[!] form not rendered url={url[:90]} state={state[:100]} body={body[:120]!r}")
            if "chrome-error" in url or "chrome-error" in state:
                log("[!] chromium error page - page never loaded (flags/binary issue)")
            if "login" in url.lower() or "checkpoint" in url.lower():
                try:
                    wd._req("DELETE", wd._s("/cookie"), timeout=10)
                except Exception:
                    pass
            time.sleep(4)
        if not form_ready:
            raise RuntimeError("registration form never rendered")
        fill_form(wd, first, last, mailbox.email, password, sex, dob)
        phase("form filled")
        poll_gap = 0.08 if engine == "blood" else 0.25
        log("[*] submitting form")
        try:
            wd.execute(r"""
window.__gql = window.__gql || [];
window.__net = window.__net || [];
const grab = (url, status, text) => {
  const body = String(text || '').slice(0, 9000);
  const item = {url: String(url || '').slice(0, 300), status: status, body: body};
  if (String(url || '').indexOf('/api/graphql') !== -1) window.__gql.push(item);
  if (window.__net.length < 48) window.__net.push(item);
  const pats = [
    /"c_user"\s*:\s*"?(\d{5,20})/,
    /"__user"\s*:\s*"?(\d{5,20})/,
    /"actor_id"\s*:\s*"?(\d{5,20})/,
    /"(?:user_id|userId|userID|profile_id|account_id|uid|fbid)"\s*:\s*"?(\d{5,20})/
  ];
  for (const pat of pats) {
    const m = body.match(pat);
    if (m) {
      try { sessionStorage.setItem('__chand_uid', m[1]); } catch (e) {}
      try { window.__chandUid = m[1]; } catch (e) {}
      break;
    }
  }
};
const of = window.fetch;
window.fetch = function() {
  const a = arguments;
  const url = typeof a[0] === 'string' ? a[0] : (a[0] && a[0].url);
  return of.apply(this, a).then((r) => {
    try {
      r.clone().text().then((t) => grab(url, r.status, t), () => {});
    } catch (e) {}
    return r;
  });
};
const xo = XMLHttpRequest.prototype.open;
XMLHttpRequest.prototype.open = function(method, url) {
  this.__chandUrl = url;
  return xo.apply(this, arguments);
};
const xs = XMLHttpRequest.prototype.send;
XMLHttpRequest.prototype.send = function() {
  this.addEventListener('load', function() {
    try { grab(this.__chandUrl, this.status, this.responseText); } catch (e) {}
  });
  return xs.apply(this, arguments);
};
return 'gql hook';
""")
        except Exception as exc:
            log(f"[!] gql hook failed: {exc}")
        submitted = False
        try:
            if wd.execute(SUBMIT_JS) or wd.click_visible(SUBMIT_XPATH, using="xpath", timeout=12):
                submitted = True
        except Exception:
            pass
        # fast poll: keep watching, re-fire the button while time remains
        started_submit = time.time()
        next_fire = 2
        poll_tick = 0
        while time.time() - started_submit < 8:
            poll_tick += 1
            if _android_stopped():
                raise RuntimeError("stopped")
            if poll_tick % 4 == 0 and collect_cookies(wd).get("c_user"):
                break
            url = wd.url().lower()
            if "/reg" not in url and "/r.php" not in url:
                break
            if page_error(read_body(wd)):
                break
            if time.time() - started_submit > next_fire:
                if on_confirm_page(wd):
                    break
                try:
                    gql = wd.execute("return JSON.stringify(window.__gql || []);")
                    log(f"[gql] {str(gql or '')[:400]}")
                except Exception:
                    pass
                log("[!] submit did not advance · firing again")
                try:
                    if not wd.execute(SUBMIT_JS):
                        wd.press([ENTER])
                except Exception:
                    pass
                next_fire += 4
            time.sleep(poll_gap)

        phase("submitted")

        fast = (confirm_mode or "landed") == "landed"
        confirm_seen = False
        confirm_at = 0.0
        deadline = time.time() + (35 if fast else 75)
        tick = 0
        while time.time() < deadline:
            tick += 1
            if _android_stopped():
                raise RuntimeError("stopped")
            if tick % 40 == 0 and not wd.alive():
                raise RuntimeError("browser session died after submit")
            if tick % 4 == 0:
                cookies = collect_cookies(wd)
                if cookies.get("c_user"):
                    uid = cookies["c_user"]
                    phase(f"uid {uid} landed")
                    return uid, "created", cookies
            if tick % 2 == 0:
                url = wd.url().lower()
                body = read_body(wd)
                if page_error(body):
                    raise RuntimeError(f"signup rejected: {page_error(body)}")
                if on_confirm_page(wd):
                    if not confirm_seen:
                        confirm_seen = True
                        confirm_at = time.time()
                        log("[*] otp verification page reached")
                    if fast:
                        uid = _page_uid(wd)
                        if uid:
                            cookies = collect_cookies(wd)
                            cookies["c_user"] = uid
                            log(f"[+] uid {uid} landed")
                            return uid, "created", cookies
                        if confirm_at and time.time() - confirm_at >= 1.5:
                            cookies = collect_cookies(wd)
                            uid = str(cookies.get("c_user") or "").strip()
                            if uid:
                                cookies["c_user"] = uid
                                log(f"[+] uid {uid} landed")
                                return uid, "created", cookies
                            log(f"[*] otp page reached · saving pass and {len(cookies)} cookie(s) [{', '.join(cookies.keys())}]")
                            return "", "otp", cookies
                    else:
                        break
            time.sleep(poll_gap)

        cookies = collect_cookies(wd)
        url = wd.url().lower()
        if cookies.get("c_user"):
            uid = cookies["c_user"]
            log(f"[+] uid {uid} landed")
            return uid, "created", cookies

        if fast and (confirm_seen or on_confirm_page(wd)):
            uid = _page_uid(wd)
            if uid:
                cookies["c_user"] = uid
                log(f"[+] uid {uid} landed")
                return uid, "created", cookies
            log(f"[*] otp page reached · saving pass and {len(cookies)} cookie(s) [{', '.join(cookies.keys())}]")
            return "", "otp", cookies
        if not confirm_seen and not on_confirm_page(wd):
            raise RuntimeError(f"signup did not advance (url={url[:80]})")

        log("[*] confirmation page reached")
        body = wd.body()
        if "confirmation code" not in body.lower() and "confirm your account" not in body.lower():
            log("[!] unexpected confirmation page")
        code = wait_code(mailbox, mailbox.email, timeout=otp_timeout)
        if not code:
            if request_new_code(wd):
                code = wait_code(mailbox, mailbox.email, timeout=max(120, otp_timeout // 2))
        if not code and interactive:
            code = manual_code(mailbox.email)
        if code:
            fill_code(wd, code)
            confirm_rounds = 120 if engine == "blood" else 35
            confirm_gap = 0.5 if engine == "blood" else 2
            for _ in range(confirm_rounds):
                cookies = collect_cookies(wd)
                if cookies.get("c_user") and not on_confirm_page(wd):
                    uid = cookies["c_user"]
                    log(f"[+] uid {uid} confirmed")
                    return uid, "confirmed", cookies
                time.sleep(confirm_gap)
            cookies = collect_cookies(wd)
            body = wd.body()
            if "incorrect" in body.lower() or "wrong" in body.lower():
                log("[!] code rejected")
            if not cookies.get("c_user"):
                page_uid = _page_uid(wd)
                if page_uid:
                    cookies["c_user"] = page_uid
            if cookies.get("c_user"):
                uid = cookies["c_user"]
                log(f"[!] still on confirmation page, saving uid {uid} as unconfirmed")
                return uid, "unconfirmed", cookies
            raise RuntimeError("confirmation did not complete")
        cookies = collect_cookies(wd)
        if not cookies.get("c_user"):
            page_uid = _page_uid(wd)
            if page_uid:
                cookies["c_user"] = page_uid
        if cookies.get("c_user"):
            uid = cookies["c_user"]
            log(f"[!] no code, saving uid {uid} as unconfirmed")
            return uid, "unconfirmed", cookies
        log(f"[!] no code, saving pass and {len(cookies)} cookie(s) as unconfirmed [{', '.join(cookies.keys())}]")
        return "", "unconfirmed", cookies
    except Exception as exc:
        log(f"[!] registration error: {type(exc).__name__}: {exc}")
        if wd and not ANDROID_EMBEDDED:
            wd.screenshot(os.path.join(FOLDER_PATH, f"fail_{int(time.time())}.png"))
        return uid, "failed", {}
    finally:
        if wd:
            wd.quit()
        if proc:
            stop_process_group(proc)
        if handle:
            try:
                handle.close()
            except Exception:
                pass
        if temp_profile:
            shutil.rmtree(temp_profile, ignore_errors=True)

# ------------------------------------------------------------------ records
def show_account(record):
    if ANDROID_EMBEDDED and _ANDROID is not None:
        try:
            _ANDROID.record(record)
        except Exception:
            pass
    status = str(record.get("status") or "")
    print()
    print(f"  {paint(f'{status:<12}', status_style(status))} {paint(str(record.get('email') or '?'), Palette.BONE)}")
    for key in ("uid", "url", "fb pass", "2fa key", "2fa code", "cookie", "xlsx"):
        value = record.get(key)
        if value:
            print(field(key, str(value)))
    print()


def save_account(mailbox, password, first, last, uid, status, cookies, cfg=None):
    cfg = cfg or {}
    if isinstance(cookies, dict):
        cookie_list = [
            {"name": name, "value": value}
            for name, value in cookies.items() if name
        ]
    else:
        cookie_list = [
            cookie for cookie in (cookies or [])
            if isinstance(cookie, dict) and cookie.get("name")
        ]
    items = [(cookie.get("name"), cookie.get("value") or "") for cookie in cookie_list]
    header = "; ".join(f"{name}={value}" for name, value in items)
    if isinstance(status, bool):
        status = "confirmed" if status else ("unconfirmed" if uid else "failed")
    if status not in ("confirmed", "created", "unconfirmed", "otp", "failed"):
        status = "unconfirmed" if uid else "failed"
    record = {
        "status": status,
        "email": mailbox.email,
        "fb pass": password,
        "name": f"{first} {last}",
        "uid": str(uid or ""),
        "cookie": header,
    }
    saveable = account_saved(uid, status)
    if saveable:
        if cfg.get("twofa_enroll"):
            secret = generate_secret()
            record["2fa key"] = secret
            record["2fa code"] = totp(secret)
        if cfg.get("xlsx", True):
            target = asset_path(cfg.get("xlsx_path", "exports/accounts.xlsx"))
            try:
                written = xlsx_append(target, uid, password, header, record.get("2fa key", ""))
                record["xlsx"] = target if written else f"{target} (duplicate)"
            except Exception as exc:
                record["xlsx"] = f"failed: {type(exc).__name__}: {exc}"
                log(f"[!] xlsx append failed: {type(exc).__name__}: {exc}")
        if uid:
            record["url"] = f"https://www.facebook.com/profile.php?id={uid}"
    show_account(record)
    return status


SAVED_STATUSES = ("confirmed", "created", "otp", "unconfirmed")


def account_saved(uid, status):
    return bool(str(uid or "").strip()) or str(status or "").strip().lower() in SAVED_STATUSES

# ------------------------------------------------------------------ main
def make_mailbox(kind, imap_user, imap_pass, imap_host):
    if kind == "http":
        box = HttpMail(os.environ.get("CHAND_HTTP_PROVIDER", "maildrop"))
        return box if box.create() else None
    if kind == "imap" and imap_user and imap_pass:
        box = IMAPMail(imap_user, imap_pass, imap_host)
        if box.create():
            return box
    provider = MailTM()
    try:
        if provider.create():
            return provider
    except Exception as exc:
        log(f"[!] mailtm failed: {type(exc).__name__}: {exc}")
    return None


def start_mailbox(kind, imap_user="", imap_pass="", imap_host="imap.gmail.com"):
    box = {}

    def work():
        try:
            box["mailbox"] = make_mailbox(kind, imap_user, imap_pass, imap_host)
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return PendingMailbox(thread, box)


class PendingMailbox:
    """Lazy mailbox: inbox creation runs in the background while the browser boots."""

    def __init__(self, thread, box):
        self._thread = thread
        self._box = box
        self._mailbox = None

    def resolve(self, timeout=120):
        if self._mailbox is not None:
            return self._mailbox
        self._thread.join(timeout)
        if self._box.get("error"):
            raise self._box["error"]
        self._mailbox = self._box.get("mailbox")
        return self._mailbox

    def __getattr__(self, name):
        mailbox = self.resolve()
        if mailbox is None:
            raise RuntimeError("no inbox provider answered")
        return getattr(mailbox, name)


def accounts_path():
    return asset_path(load_config().get("xlsx_path", "exports/accounts.xlsx"))


def read_accounts():
    rows = xlsx_read(accounts_path())
    if not rows:
        return []
    header = [str(value).strip().lower() for value in rows[0]]
    records = []
    for row in rows[1:]:
        record = {}
        for index, value in enumerate(row):
            record[header[index] if index < len(header) else str(index)] = value
        if any(str(value).strip() for value in record.values()):
            records.append(record)
    return records


def account_stats():
    rows = read_accounts()
    return len(rows), 0, len(rows), 0, 0


def status_style(status):
    return {
        "confirmed": Palette.MOSS,
        "created": Palette.MOSS,
        "otp": Palette.MOSS,
        "unconfirmed": Palette.SAND,
        "failed": Palette.CLAY,
    }.get(status, Palette.BONE)


def view_accounts():
    print()
    print(section("accounts", "workbook rows"))
    print(rule())
    rows = read_accounts()
    if not rows:
        print(f"  {paint('no records yet', Palette.MUTED)}")
        return
    print(field("total", str(len(rows))))
    print(field("workbook", accounts_path()))
    print(rule())
    for rec in rows[-15:]:
        uid = rec.get("uid", "")
        print()
        print(f"  {paint('recorded', Palette.MOSS)} {paint(uid or '?', Palette.BONE)}")
        if uid:
            print(field("uid", uid))
            if uid.isdigit():
                print(field("url", f"https://www.facebook.com/profile.php?id={uid}"))
        print(field("fb pass", rec.get("pass", "-")))
        print(field("2fa", rec.get("2fa") or rec.get("2fa key") or "-"))
        print(field("cookies", rec.get("cookies") or rec.get("cookie") or "-"))
    if len(rows) > 15:
        print(f"\n  {paint(f'... showing last 15 of {len(rows)}', Palette.DIM, Palette.MUTED)}")


def quick_create(cfg, target, shared_password=""):
    apply_runtime(cfg)
    cap = max(target * max(1, int(cfg.get("reuse_attempts", 2))) + 2, target)
    made = confirmed_total = created_total = attempts = 0
    misses = 0
    started = time.time()
    while made < target and attempts < cap:
        attempts += 1
        print()
        print(rule())
        print(f"  {paint(f'[{made + 1}/{target}]', Palette.MUTED)} attempt {attempts}/{cap}")
        mailbox = None
        try:
            mailbox = start_mailbox(
                cfg.get("mail", "mailtm"),
                os.environ.get("CHAND_IMAP_USER", ""),
                os.environ.get("CHAND_IMAP_PASS", ""),
                os.environ.get("CHAND_IMAP_HOST", "imap.gmail.com"),
            )
            print(field("inbox", "creating in background ..."))
            first, last, sex, dob = pick_identity()
            password = shared_password or random_password()
            print(field("name", f"{first} {last}"))
            print(field("password", password))
            uid, status, cookies = register_account(
                mailbox, password, first, last, sex, dob,
                interactive=sys.stdin.isatty(), otp_timeout=int(cfg.get("otp_timeout", 240)),
                confirm_mode=cfg.get("confirm_mode", "landed"),
                engine=cfg.get("engine", "auto"),
            )
            status = save_account(mailbox, password, first, last, uid, status, cookies, cfg)
            if account_saved(uid, status):
                made += 1
                if status == "confirmed":
                    confirmed_total += 1
                if status == "created":
                    created_total += 1
                misses = 0
                if made < target:
                    time.sleep(random.uniform(4, 8))
            else:
                misses += 1
                print(f"  {paint('miss', Palette.CLAY)} {paint('record logged', Palette.MUTED)}")
                if made < target:
                    wait = min(45, 8 * misses)
                    print(f"  {paint('backoff', Palette.MUTED)} {wait}s")
                    time.sleep(wait)
        except KeyboardInterrupt:
            print(f"\n  {paint('interrupted', Palette.MUTED)}")
            break
        except Exception as exc:
            misses += 1
            print(f"  {paint('error', Palette.CLAY)} {paint(type(exc).__name__ + ': ' + str(exc), Palette.MUTED)}")
            time.sleep(min(30, 6 * misses))
    elapsed = max(1, round(time.time() - started))
    return {
        "made": made,
        "confirmed": confirmed_total,
        "created": created_total,
        "target": target,
        "attempts": attempts,
        "seconds": elapsed,
        "per_minute": round(made / elapsed * 60, 1) if made else 0,
    }


def auto_create(cfg):
    print()
    print(section("quick create", "temp inbox · sequential · records on"))
    print(rule())
    target = ask_int("how many accounts", int(cfg.get("count", 1)), 1, 100)
    cfg["count"] = target
    save_config(cfg)
    shared_password = ask("password for all (blank = random each)")
    print(
        f"  {paint(str(target), Palette.BONE)} account(s) · {paint(cfg.get('mail', 'auto'), Palette.MUTED)}"
        f" · {paint('landed' if cfg.get('confirm_mode', 'landed') == 'landed' else 'otp ' + str(cfg.get('otp_timeout', 240)) + 's', Palette.MUTED)}"
    )
    result = quick_create(cfg, target, shared_password)
    print()
    print(rule())
    made_line = f"{result['made']}/{result['target']} accounts"
    print(
        f"  {paint('done', Palette.MOSS)}  {paint(made_line, Palette.BONE)}"
        f"  {paint(str(result['confirmed']) + ' verified', Palette.MUTED)}"
        f"  {paint(str(result['created']) + ' landed', Palette.MUTED)}"
        f"  {paint(str(result['attempts']) + ' attempts', Palette.MUTED)}"
        f"  {paint(str(result['seconds']) + 's', Palette.MUTED)}"
        f"  {paint(str(result['per_minute']) + '/min', Palette.MUTED)}"
    )
    print(field("records", accounts_path()))


def manual_account(cfg):
    print()
    print(section("manual account", "your own email · paste the code yourself"))
    print(rule())
    address = ask("email")
    if not address:
        print(f"  {paint('no email given', Palette.CLAY)}")
        return
    password = ask("facebook password (blank = generate)") or random_password()
    first, last, sex, dob = pick_identity()
    first = ask("first name", first)
    last = ask("last name", last)
    mailbox = ManualMail(address)
    apply_runtime(cfg)
    print(field("email", address))
    print(field("password", password))
    print(field("name", f"{first} {last}"))
    uid, status, cookies = register_account(
        mailbox, password, first, last, sex, dob,
        interactive=True, otp_timeout=int(cfg.get("otp_timeout", 240)),
        confirm_mode="email",
        engine=cfg.get("engine", "auto"),
    )
    status = save_account(mailbox, password, first, last, uid, status, cookies, cfg)
    if not uid:
        print(f"  {paint('record logged as failed', Palette.MUTED)}")


def test_inbox(cfg):
    print()
    print(section("test inbox", "create one mailbox and watch it"))
    print(rule())
    try:
        mailbox = make_mailbox(
            cfg.get("mail", "mailtm"),
            os.environ.get("CHAND_IMAP_USER", ""),
            os.environ.get("CHAND_IMAP_PASS", ""),
            os.environ.get("CHAND_IMAP_HOST", "imap.gmail.com"),
        )
    except Exception as exc:
        print(f"  {paint('provider error', Palette.CLAY)} {paint(type(exc).__name__ + ': ' + str(exc), Palette.MUTED)}")
        return
    if mailbox is None:
        print(f"  {paint('no inbox provider answered', Palette.CLAY)}")
        return
    print(field("provider", getattr(mailbox, "name", "?")))
    print(field("address", mailbox.email))
    print(field("password", mailbox.password))
    print(f"  {paint('watching 20s for any mail ...', Palette.MUTED)}")
    code = mailbox.poll(20)
    print(field("code", code or "none yet"))
    if not code:
        print(f"  {paint('send a test mail and check it manually', Palette.DIM, Palette.MUTED)}")


def _cookie_header(cookies):
    if isinstance(cookies, dict):
        cookies = [{"name": name, "value": value} for name, value in cookies.items()]
    items = []
    for cookie in cookies or []:
        if isinstance(cookie, dict) and cookie.get("name"):
            items.append(f"{cookie['name']}={cookie.get('value') or ''}")
    return "; ".join(items)


def rebuild_xlsx(cfg):
    print()
    print(section("xlsx contents", "everything the tool stores"))
    print(rule())
    target = asset_path(cfg.get("xlsx_path", "exports/accounts.xlsx"))
    rows = xlsx_read(target)
    print(field("workbook", target))
    print(field("rows", str(max(0, len(rows) - 1))))
    for row in rows[-8:]:
        print(field("row", " | ".join(str(value) for value in row)[:150]))


def merge_xlsx(cfg):
    print()
    print(section("merge xlsx", "many workbooks into one"))
    print(rule())
    default_source = asset_path(cfg.get("xlsx_path", "exports/accounts.xlsx"))
    raw = ask("xlsx files (comma separated)", default_source)
    sources = [part.strip() for part in raw.split(",") if part.strip()]
    sources = [path if os.path.isabs(path) else asset_path(path) for path in sources]
    if not sources:
        print(f"  {paint('no files given', Palette.CLAY)}")
        return
    missing = [path for path in sources if not os.path.exists(path)]
    if missing:
        print(f"  {paint('missing', Palette.CLAY)} {', '.join(missing)}")
        return
    target = ask("output file", asset_path("exports/merged.xlsx"))
    if not os.path.isabs(target):
        target = asset_path(target)
    dedupe = ask("drop duplicate uids [y]", "y").lower() not in ("n", "no")
    result = xlsx_merge(target, sources, dedupe=dedupe)
    print(field("merged", f"{result['rows']} rows from {len(result['sources'])} file(s)"))
    print(field("saved", result["target"]))


def totp_tool(cfg):
    print()
    print(section("2fa codes", "from a raw base32 secret"))
    print(rule())
    secret = ask("base32 secret")
    if not secret:
        return
    if not is_secret(secret):
        print(f"  {paint('not a valid base32 secret', Palette.CLAY)}")
        return
    info = totp_info(secret)
    print(field("code", info["code"]))
    print(field("remaining", f"{info['remaining']}s / {info['period']}s"))
    print(field("secret", secret))


PHONE_BASE = "https://receive-sms-free.cc"
PHONE_LIST = "/Free-USA-Phone-Number/"


def phone_numbers(limit=40):
    request = urllib.request.Request(
        PHONE_BASE + PHONE_LIST,
        headers={"User-Agent": DESKTOP_UA, "Accept": "text/html"},
    )
    with urllib.request.urlopen(request, timeout=20) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    found = re.findall(r'href="' + re.escape(PHONE_LIST) + r'(\d{7,15})/?"', raw)
    numbers = []
    for digits in dict.fromkeys(found):
        numbers.append({
            "number": "+" + digits,
            "digits": digits,
            "url": f"{PHONE_BASE}{PHONE_LIST}{digits}/",
        })
        if len(numbers) >= limit:
            break
    return numbers


def phone_inbox(cfg):
    print()
    print(section("phone inbox", "public sms numbers · experimental"))
    print(rule())
    try:
        numbers = phone_numbers()
    except Exception as exc:
        print(f"  {paint('fetch failed', Palette.CLAY)} {paint(type(exc).__name__ + ': ' + str(exc), Palette.MUTED)}")
        return
    if not numbers:
        print(f"  {paint('no numbers available', Palette.CLAY)}")
        return
    box = random.choice(numbers)
    print(field("number", box["number"]))
    print(field("source", box["url"]))
    print(f"  {paint('watching 60s for a facebook sms ...', Palette.MUTED)}")
    deadline = time.time() + 60
    seen = set()
    while time.time() < deadline:
        try:
            request = urllib.request.Request(
                box["url"], headers={"User-Agent": DESKTOP_UA, "Accept": "text/html"}
            )
            with urllib.request.urlopen(request, timeout=15) as resp:
                raw = resp.read().decode("utf-8", "ignore")
            plain = re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", " ", raw, flags=re.S))
            for match in CODE_RE.finditer(plain):
                code = match.group(1)
                if code in seen:
                    continue
                seen.add(code)
                print(field("code", code))
                return
        except Exception:
            pass
        time.sleep(3)
    print(field("code", "none yet"))


def tools(cfg):
    while True:
        print()
        print(section("tools", "xlsx · 2fa · sms"))
        print(rule())
        print(field("xlsx", f"{'on' if cfg.get('xlsx', True) else 'off'} · {asset_path(cfg.get('xlsx_path', 'exports/accounts.xlsx'))}"))
        print(field("xlsx rows", str(xlsx_count(asset_path(cfg.get("xlsx_path", "exports/accounts.xlsx"))))))
        print(rule())
        print(f"  {paint('1', Palette.CLAY)}  view xlsx contents")
        print(f"  {paint('2', Palette.CLAY)}  merge xlsx files")
        print(f"  {paint('3', Palette.CLAY)}  generate a 2fa code")
        print(f"  {paint('4', Palette.CLAY)}  public sms number")
        print(f"  {paint('0', Palette.CLAY)}  back")
        pick = ask("choose")
        if pick == "1":
            rebuild_xlsx(cfg)
            press_enter()
        elif pick == "2":
            merge_xlsx(cfg)
            press_enter()
        elif pick == "3":
            totp_tool(cfg)
            press_enter()
        elif pick == "4":
            phone_inbox(cfg)
            press_enter()
        elif pick in ("0", "q", ""):
            return
    return


def clear_profile():
    print()
    print(section("clear chrome profile", "removes cookies, cache and locks"))
    print(rule())
    confirm = ask("type yes to wipe the profile", "no").lower()
    if confirm not in ("y", "yes"):
        print(f"  {paint('kept', Palette.MUTED)}")
        return
    for target in (PROFILE_DIR, CACHE_DIR):
        try:
            shutil.rmtree(target, ignore_errors=True)
            os.makedirs(target, exist_ok=True)
        except OSError:
            pass
    print(f"  {paint('profile cleared', Palette.MOSS)}")


def settings(cfg):
    while True:
        print()
        print(section("settings"))
        print(rule())
        print(field("mail provider", str(cfg.get("mail", "mailtm"))))
        print(field("confirm mode", "landed (fast)" if cfg.get("confirm_mode", "landed") == "landed" else "email otp"))
        print(field("otp timeout", f"{cfg.get('otp_timeout', 240)}s"))
        print(field("default count", str(cfg.get("count", 1))))
        print(field("browser", "visible" if cfg.get("show") else "headless"))
        print(field("engine", str(cfg.get("engine") or "auto") + f" (using {choose_engine(cfg)})"))
        print(field("attempts per account", str(cfg.get("reuse_attempts", 2))))
        print(field("xlsx export", f"{'on' if cfg.get('xlsx', True) else 'off'} · {asset_path(cfg.get('xlsx_path', 'exports/accounts.xlsx'))}"))
        print(field("2fa secret gen", "on" if cfg.get("twofa_enroll") else "off"))
        print(field("output", FOLDER_PATH))
        print(field("chrome", CHROME_BIN))
        print(field("driver", CHROMEDRIVER_PATH))
        print(field("firefox", FIREFOX_BIN))
        print(field("geckodriver", GECKODRIVER_PATH))
        print(field("config", CONFIG_PATH))
        print(rule())
        print(f"  {paint('1', Palette.CLAY)}  change mail provider")
        print(f"  {paint('2', Palette.CLAY)}  change otp timeout")
        print(f"  {paint('3', Palette.CLAY)}  change default count")
        print(f"  {paint('4', Palette.CLAY)}  toggle visible browser")
        print(f"  {paint('5', Palette.CLAY)}  change attempts per account")
        print(f"  {paint('6', Palette.CLAY)}  toggle xlsx export")
        print(f"  {paint('7', Palette.CLAY)}  change xlsx path")
        print(f"  {paint('8', Palette.CLAY)}  toggle 2fa enrollment")
        print(f"  {paint('c', Palette.CLAY)}  toggle confirm mode (landed / email otp)")
        print(f"  {paint('e', Palette.CLAY)}  cycle engine (auto / chrome / firefox)")
        print(f"  {paint('p', Palette.CLAY)}  clear chrome profile")
        print(f"  {paint('0', Palette.CLAY)}  back")
        pick = ask("choose")
        if pick == "1":
            cfg["mail"] = "mailtm"
            print(f"  mail provider -> {paint(cfg['mail'], Palette.BONE)}  {paint('(mail.tm only)', Palette.MUTED)}")
        elif pick == "2":
            cfg["otp_timeout"] = ask_int("otp timeout seconds", int(cfg.get("otp_timeout", 240)), 30, 900)
        elif pick == "3":
            cfg["count"] = ask_int("default count", int(cfg.get("count", 1)), 1, 100)
        elif pick == "4":
            if cfg.get("show"):
                cfg["show"] = False
                cfg["headless"] = "auto"
                label = "headless auto"
            elif str(cfg.get("headless") or "auto") != "old":
                cfg["headless"] = "old"
                label = "headless old (armv7 fallback)"
            else:
                cfg["show"] = True
                label = "visible"
            print(f"  browser -> {paint(label, Palette.BONE)}")
        elif pick == "5":
            cfg["reuse_attempts"] = ask_int("attempts per account", int(cfg.get("reuse_attempts", 2)), 1, 6)
        elif pick == "6":
            cfg["xlsx"] = not bool(cfg.get("xlsx", True))
            print(f"  xlsx -> {paint('on' if cfg['xlsx'] else 'off', Palette.BONE)}")
        elif pick == "7":
            cfg["xlsx_path"] = ask("xlsx path", cfg.get("xlsx_path", "exports/accounts.xlsx"))
        elif pick == "8":
            cfg["twofa_enroll"] = not bool(cfg.get("twofa_enroll"))
            print(f"  2fa enroll -> {paint('on' if cfg['twofa_enroll'] else 'off', Palette.BONE)}")
        elif pick in ("c", "C"):
            cfg["confirm_mode"] = "email" if cfg.get("confirm_mode", "landed") == "landed" else "landed"
            label = "landed (fast)" if cfg["confirm_mode"] == "landed" else "email otp"
            print(f"  confirm mode -> {paint(label, Palette.BONE)}")
        elif pick in ("e", "E"):
            order = ["blood", "auto", "chrome", "firefox"]
            current = str(cfg.get("engine") or "auto").lower()
            cfg["engine"] = order[(order.index(current) + 1) % len(order)] if current in order else "auto"
            print(f"  engine -> {paint(cfg['engine'] + f' (using {choose_engine(cfg)})', Palette.BONE)}")
        elif pick in ("p", "P"):
            clear_profile()
            press_enter()
            continue
        elif pick in ("0", "q", ""):
            return
        else:
            continue
        save_config(cfg)
        print(f"  {paint('saved', Palette.MUTED)}")


def driver_status(cfg=None):
    engine = choose_engine(cfg)
    if engine == "blood":
        ok = blood_ready()
        return ok, ok
    if engine == "firefox":
        return os.access(FIREFOX_BIN, os.X_OK), os.access(GECKODRIVER_PATH, os.X_OK)
    return os.access(CHROME_BIN, os.X_OK), os.access(CHROMEDRIVER_PATH, os.X_OK)


def menu():
    cfg = load_config()
    while True:
        os.system("clear" if os.name != "nt" else "cls")
        total, confirmed, created, unconfirmed, failed = account_stats()
        chrome_ok, driver_ok = driver_status(cfg)
        engine = choose_engine(cfg)
        print(paint(BANNER, Palette.MOSS))
        print(f"  {paint('chand bypass', Palette.CLAY)}  {paint('·', Palette.RULE)}  {paint('termux ready', Palette.MUTED)}")
        print(rule())
        print(field("accounts", f"{total} total · {confirmed} verified · {created} landed · {unconfirmed} pending · {failed} failed"))
        print(field("workbook", f"{xlsx_count(asset_path(cfg.get('xlsx_path', 'exports/accounts.xlsx')))} rows · {'on' if cfg.get('xlsx', True) else 'off'}"))
        print(field("mail", str(cfg.get("mail", "mailtm"))))
        print(field("confirm", "landed (fast)" if cfg.get("confirm_mode", "landed") == "landed" else "email otp"))
        print(field("browser", "visible" if cfg.get("show") else f"headless {cfg.get('headless') or 'auto'}"))
        engine_state = paint("ok", Palette.MOSS) if (chrome_ok and driver_ok) else paint("missing", Palette.CLAY)
        if engine == "blood":
            try:
                import chand_blood
                engine_note = chand_blood.describe()
            except Exception:
                engine_note = "blood-browser?"
        elif engine == "firefox":
            engine_note = (f"firefox {FIREFOX_MAJOR} · " if FIREFOX_MAJOR else "") + (FIREFOX_BIN or "firefox?")
        else:
            engine_note = (f"chrome {CHROME_MAJOR} · " if CHROME_MAJOR else "") + (CHROME_BIN or "chrome?")
            if chrome_ok and driver_ok and CHROME_MAJOR and DRIVER_MAJOR and CHROME_MAJOR != DRIVER_MAJOR:
                engine_state = paint("warn", Palette.SAND)
                engine_note = f"chrome {CHROME_MAJOR} vs driver {DRIVER_MAJOR} - versions must match"
        print(field("engine", f"{engine_state} · {engine} · {engine_note}"))
        print(field("headless", "server" if engine == "blood" else (firefox_headless_flag() or "off") if engine == "firefox" else (headless_flag() or "off")))
        print(field("output", FOLDER_PATH))
        print(rule())
        print(f"  {paint('1', Palette.CLAY)}  quick create       {paint('temp inbox · enter how many', Palette.MUTED)}")
        print(f"  {paint('2', Palette.CLAY)}  manual account     {paint('your own email · paste the code', Palette.MUTED)}")
        print(f"  {paint('3', Palette.CLAY)}  accounts           {paint('view records and cookies', Palette.MUTED)}")
        print(f"  {paint('4', Palette.CLAY)}  settings           {paint('mail, otp, browser, xlsx', Palette.MUTED)}")
        print(f"  {paint('5', Palette.CLAY)}  test inbox         {paint('check the mail provider', Palette.MUTED)}")
        print(f"  {paint('6', Palette.CLAY)}  tools              {paint('xlsx · 2fa · sms', Palette.MUTED)}")
        print(f"  {paint('0', Palette.CLAY)}  exit")
        choice = ask("\nselect")
        try:
            if choice == "1":
                auto_create(cfg)
            elif choice == "2":
                manual_account(cfg)
            elif choice == "3":
                view_accounts()
            elif choice == "4":
                settings(cfg)
                cfg = load_config()
                continue
            elif choice == "5":
                test_inbox(cfg)
            elif choice == "6":
                tools(cfg)
                cfg = load_config()
                continue
            elif choice in ("0", "q", "quit", "exit"):
                print(f"  {paint('bye.', Palette.MUTED)}")
                return
            else:
                continue
        except KeyboardInterrupt:
            print(f"\n  {paint('interrupted.', Palette.MUTED)}")
            return
        except Exception as exc:
            print(f"\n  {paint('error', Palette.CLAY)} {paint(type(exc).__name__ + ': ' + str(exc), Palette.MUTED)}")
        if choice in ("1", "2", "3", "5"):
            press_enter()


def cli_main(argv=None):
    global PROXY, REG_URL
    parser = argparse.ArgumentParser(description="chand registration tool")
    parser.add_argument("-n", "--count", type=int, default=1, help="how many accounts")
    parser.add_argument("--password", default="", help="shared password, blank = random each")
    parser.add_argument("--mail", default="mailtm",
                        choices=["mailtm", "imap", "manual", "http"],
                        help="inbox provider (http = app provider rotation)")
    parser.add_argument("--http-provider", default="maildrop",
                        choices=["maildrop", "temp-mail.io", "temp-mail.org",
                                 "tempmail.plus", "inboxkitten", "grabmail",
                                 "grabmail-direct"],
                        help="provider for --mail http")
    parser.add_argument("--imap-user", default=os.environ.get("CHAND_IMAP_USER", ""))
    parser.add_argument("--imap-pass", default=os.environ.get("CHAND_IMAP_PASS", ""))
    parser.add_argument("--imap-host", default=os.environ.get("CHAND_IMAP_HOST", "imap.gmail.com"))
    parser.add_argument("--show", action="store_true", help="show the browser window")
    parser.add_argument("--otp-timeout", type=int, default=240, help="seconds to wait for email code")
    parser.add_argument("--confirm-mode", choices=["landed", "email"], default="",
                        help="landed = accept the session as soon as it appears (fast); email = wait for otp")
    parser.add_argument("--proxy", default="", help="http/socks proxy for the browser, host:port")
    parser.add_argument("--proxy-file", default="",
                        help="file of scheme://host:port proxies, rotated per attempt")
    parser.add_argument("--reg-url", default="", help="registration URL override (e.g. mbasic entry)")
    parser.add_argument("--engine", choices=["auto", "blood", "chrome", "firefox"], default="",
                        help="browser engine (blood = Blood Browser, auto prefers blood)")
    parser.add_argument("--xlsx", dest="xlsx", action="store_true", default=None, help="append accounts to xlsx")
    parser.add_argument("--no-xlsx", dest="xlsx", action="store_false", help="skip xlsx append")
    parser.add_argument("--xlsx-path", default="", help="workbook path")
    parser.add_argument("--2fa", dest="twofa", action="store_true", help="generate a 2fa secret per account")
    args = parser.parse_args(argv)
    cfg = load_config()
    if args.xlsx is not None:
        cfg["xlsx"] = args.xlsx
    if args.xlsx_path:
        cfg["xlsx_path"] = args.xlsx_path
    if args.twofa:
        cfg["twofa_enroll"] = True
    if args.confirm_mode:
        cfg["confirm_mode"] = args.confirm_mode
    if args.engine:
        cfg["engine"] = args.engine
    if args.proxy:
        PROXY = args.proxy.strip()
    if args.proxy_file:
        with open(args.proxy_file) as handle:
            PROXY_POOL.extend(
                line.strip() for line in handle if line.strip() and not line.startswith("#"))
        log(f"[*] proxy pool: {len(PROXY_POOL)} entries from {args.proxy_file}")
    if args.reg_url:
        REG_URL = args.reg_url.strip()
    os.environ["CHAND_HTTP_PROVIDER"] = args.http_provider
    count = max(1, args.count)
    global HEADLESS
    if args.show:
        HEADLESS = "0"

    os.system("clear" if os.name != "nt" else "cls")
    log("CHAND REGISTRATION TOOL")
    log("--------------------------------------------")
    log(f"[*] output folder: {FOLDER_PATH}")
    engine = choose_engine(cfg)
    log(f"[*] engine: {engine}")
    if engine == "blood":
        import chand_blood
        log(f"[*] blood: {chand_blood.backend_kind()} · {chand_blood.version()}")
        check = (("blood", chand_blood.backend_kind() if chand_blood.ready() else ""),)
        hint = "install blood-browser or set BLOOD_BROWSER_BIN / BLOOD_BROWSER_CMD"
    elif engine == "firefox":
        log(f"[*] firefox: {FIREFOX_BIN}")
        log(f"[*] geckodriver: {GECKODRIVER_PATH}")
        check = (("firefox", FIREFOX_BIN), ("geckodriver", GECKODRIVER_PATH))
        hint = "pkg install firefox geckodriver"
    else:
        log(f"[*] chrome: {CHROME_BIN}")
        log(f"[*] driver: {CHROMEDRIVER_PATH}")
        check = (("chrome", CHROME_BIN), ("driver", CHROMEDRIVER_PATH))
        hint = "pkg install chromium chromedriver"
    log(f"[*] mail: {args.mail}" + (f" ({args.imap_user})" if args.imap_user else ""))
    log(f"[*] target: {count} account(s), sequential")
    for label, binary in check:
        if not os.access(binary, os.X_OK):
            log(f"[!] {label} missing/not executable: {binary}")
            log(f"    {hint}   (or set CHROME_BIN / CHROMEDRIVER_PATH / FIREFOX_BIN / GECKODRIVER_PATH)")

    made = 0
    for index in range(1, count + 1):
        log(f"\n[{index}/{count}] account")
        proxy_tries = min(3, len(PROXY_POOL)) if PROXY_POOL else 1
        for proxy_try in range(1, proxy_tries + 1):
            if PROXY_POOL:
                PROXY = next_proxy()
                log(f"[*] proxy {proxy_try}/{proxy_tries}: {PROXY}")
            uid = ""
            try:
                if args.mail == "manual":
                    mailbox = None
                else:
                    mailbox = make_mailbox(args.mail, args.imap_user, args.imap_pass, args.imap_host)
                    if mailbox is None:
                        log("[!] no inbox provider available")
                        break
                if mailbox is not None:
                    log(f"[+] inbox: {mailbox.email}")
                else:
                    mailbox = MailTM()
                    mailbox.email = input("email> ").strip()
                    mailbox.password = input("mail password> ").strip()
                    if not mailbox.email:
                        break
                first, last, sex, dob = pick_identity()
                password = args.password or random_password()
                log(f"[*] name {first} {last}  password {password}")
                uid, status, cookies = register_account(
                    mailbox, password, first, last, sex, dob,
                    interactive=sys.stdin.isatty(), otp_timeout=args.otp_timeout,
                    confirm_mode=cfg.get("confirm_mode", "landed"),
                    engine=cfg.get("engine", "auto"),
                )
                status = save_account(mailbox, password, first, last, uid, status, cookies, cfg)
                if account_saved(uid, status):
                    made += 1
                    break
                log("[-] failed, record logged")
                if proxy_try < proxy_tries:
                    log("[*] retrying account on the next proxy")
            except Exception as exc:
                log(f"[!] account error: {type(exc).__name__}: {exc}")
                if proxy_try < proxy_tries:
                    log("[*] retrying account on the next proxy")
        if index < count:
            time.sleep(random.uniform(4, 9))
    log(f"\n[*] done, {made}/{count} accounts")
    log(f"[*] records in {FOLDER_PATH}")


def main():
    if len(sys.argv) > 1:
        cli_main()
        return
    if not sys.stdin.isatty():
        cli_main([])
        return
    try:
        menu()
    except KeyboardInterrupt:
        print(f"\n  {paint('bye.', Palette.MUTED)}")


if __name__ == "__main__":
    main()
