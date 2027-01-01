"""Glue between the embedded CPython runtime and the GeckoView engine."""

import json
import os
import re
import sys
import time
import traceback

from java import jclass

Bridge = jclass("com.chand.numbers.ChandBrowser")
App = jclass("com.chand.numbers.AppBridge")

_TEE_INSTALLED = False
_CORE_ROOT = None
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class _Tee:
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        if not text:
            return 0
        try:
            if self.stream is not None:
                self.stream.write(text)
        except Exception:
            pass
        try:
            App.log(_ANSI_RE.sub("", str(text)))
        except Exception:
            pass
        return len(text)

    def flush(self):
        try:
            if self.stream is not None:
                self.stream.flush()
        except Exception:
            pass

    def isatty(self):
        return False


def _install_tee():
    global _TEE_INSTALLED
    if _TEE_INSTALLED:
        return
    sys.stdout = _Tee(sys.stdout)
    sys.stderr = _Tee(sys.stderr)
    _TEE_INSTALLED = True


def _sync_env():
    try:
        root = str(App.storageRoot() or "")
    except Exception:
        root = ""
    if root:
        os.environ["CHAND_HOME"] = root
        os.environ["HOME"] = root
    return root


def _ensure_modules():
    """Import chand_bypass/chand_numbers after CHAND_HOME is in place."""
    global _CORE_ROOT
    root = _sync_env()
    if _CORE_ROOT is not None and _CORE_ROOT != root:
        for name in ("chand_numbers", "chand_bypass", "chand_em", "chand_fast", "nameforge"):
            sys.modules.pop(name, None)
    _CORE_ROOT = root
    import chand_bypass as core
    return core


def _load_numbers():
    core = _ensure_modules()
    import chand_numbers as numbers
    if getattr(numbers, "cb", None) is not core:
        numbers.cb = core
    return numbers


def exec_js(lane, code, args_json="[]", timeout_ms=25000, async_=False):
    raw = Bridge.exec(str(lane or "fb0"), str(code), str(args_json),
                      int(timeout_ms), bool(async_))
    if raw is None:
        return None
    return json.loads(str(raw))


def cookies(lane="fb0"):
    raw = Bridge.cookies(str(lane or "fb0"))
    return json.loads(str(raw or "[]"))


def diag():
    return str(Bridge.diag())


def navigate(lane, url):
    Bridge.navigate(str(lane or "fb0"), str(url))


def url(lane="fb0"):
    return str(Bridge.url(str(lane or "fb0")) or "")


def clear_cookies(lane="fb0"):
    Bridge.clearCookies(str(lane or "fb0"))


def reset(lane="fb0"):
    Bridge.reset(str(lane or "fb0"))


def alive(lane="fb0"):
    return bool(Bridge.alive(str(lane or "fb0")))


def stopped():
    try:
        return bool(App.stopRequested())
    except Exception:
        return False


def record(data):
    try:
        App.record(json.dumps(data, ensure_ascii=False))
    except Exception:
        pass


def dashboard(data):
    try:
        App.dashboard(json.dumps(data, ensure_ascii=False))
    except Exception:
        pass


def _ready():
    if not Bridge.awaitReady(120000):
        raise RuntimeError("browser engine did not come up")
    try:
        App.log("[*] bridge " + diag() + "\n")
    except Exception:
        pass


def _apply_prefs(numbers, cfg):
    prefs = numbers.load_prefs()
    mapping = {
        "numbers": "numbers",
        "xlsx_path": "xlsx_path",
        "retries": "retries",
        "workers": "workers",
        "delay": "delay",
        "twofa": "twofa",
        "em_dir": "em_dir",
        "service": "service",
    }
    for key, pref_key in mapping.items():
        if key in cfg and cfg.get(key) is not None:
            prefs[pref_key] = cfg[key]
    prefs["engine"] = "firefox"
    prefs["show"] = bool(cfg.get("show"))
    if not str(prefs.get("numbers") or "").strip():
        prefs["numbers"] = str(cfg.get("numbers") or "")
    numbers.save_prefs(prefs)
    return prefs


def start_run(cfg_json=""):
    """Run the number-file or Vexnum-fed signup workflow from the native UI."""
    _install_tee()
    try:
        cfg = json.loads(cfg_json or "{}")
        _ensure_modules()
        numbers = _load_numbers()
        App.state("Warming up the embedded engine")
        _ready()

        prefs = _apply_prefs(numbers, cfg)
        workers = int(cfg.get("workers") or 0)
        if workers <= 0:
            workers = numbers.auto_workers()
        workers = max(1, min(6, workers))
        retries = max(1, min(6, int(cfg.get("retries") or 1)))
        delay = max(0.0, min(600.0, float(cfg.get("delay") or 0)))
        twofa = bool(cfg.get("twofa"))
        limit = max(0, min(10000, int(cfg.get("limit") or 0)))
        password = str(cfg.get("password") or "")
        xlsx_path = str(cfg.get("xlsx_path") or "").strip()
        vexnum = bool(cfg.get("vexnum"))
        show = bool(cfg.get("show"))

        if vexnum:
            if limit <= 0:
                raise RuntimeError("set a count for the Vexnum feed")
            em_dir = str(cfg.get("em_dir") or prefs.get("em_dir") or "").strip()
            service = str(cfg.get("service") or prefs.get("service") or "FACEBOOK 1").strip()
            if not em_dir:
                raise RuntimeError("set the Vexnum folder (with config.json and session)")
            if not os.path.isfile(os.path.join(em_dir, "config.json")):
                raise RuntimeError("config.json not found in " + em_dir)
            prefs["em_dir"] = em_dir
            prefs["service"] = service
            numbers.save_prefs(prefs)
            App.state("Starting Vexnum number feed on %d lane(s)" % workers)
            feed, stop = numbers.number_feeder(limit, workers=workers, prefs=prefs)
            try:
                result = numbers.run_numbers(
                    "", password,
                    xlsx_path=xlsx_path,
                    engine="auto",
                    limit=limit,
                    retries=retries,
                    workers=workers,
                    delay=delay,
                    show=show,
                    twofa=twofa,
                    feeder=feed,
                )
            finally:
                stop.set()
        else:
            path = str(cfg.get("numbers") or "").strip()
            if not path:
                raise RuntimeError("numbers file path is empty")
            if not os.path.isfile(path):
                raise RuntimeError("numbers file not found: " + path)
            App.state("Starting %d lane(s) from %s" % (workers, os.path.basename(path)))
            result = numbers.run_numbers(
                path, password,
                xlsx_path=xlsx_path,
                engine="auto",
                limit=limit,
                retries=retries,
                workers=workers,
                delay=delay,
                redo=bool(cfg.get("redo")),
                show=show,
                twofa=twofa,
            )
        App.finished(json.dumps(result))
    except Exception as exc:
        text = traceback.format_exc()
        App.log(text)
        App.finished(json.dumps({"error": str(exc)[:300]}))


def run_manual(cfg_json=""):
    """Create one account from a number typed or pasted into the Tools tab."""
    _install_tee()
    started = time.time()
    try:
        cfg = json.loads(cfg_json or "{}")
        _ensure_modules()
        numbers = _load_numbers()
        App.state("Warming up the embedded engine")
        _ready()
        prefs = _apply_prefs(numbers, cfg)
        number = str(cfg.get("number") or "").strip()
        if not number:
            raise RuntimeError("number is required")
        first = str(cfg.get("first") or "").strip() or None
        last = str(cfg.get("last") or "").strip() or None
        password = str(cfg.get("password") or "").strip() or None
        uid, status = numbers.manual_account(
            prefs, number=number, first=first, last=last, password=password
        )
        saved = numbers.account_saved(uid, status)
        elapsed = max(1, int(time.time() - started))
        App.finished(json.dumps({
            "made": 1 if saved else 0,
            "failed": 0 if saved else 1,
            "target": 1,
            "attempts": 1,
            "seconds": elapsed,
            "uid": str(uid or ""),
            "status": str(status or ""),
            "xlsx": str(App.workbookPath()),
        }))
    except Exception as exc:
        text = traceback.format_exc()
        App.log(text)
        App.finished(json.dumps({"error": str(exc)[:300]}))


def totp(secret=""):
    """Return the current code for a base32 secret as JSON."""
    try:
        _ensure_modules()
        import chand_bypass as core
        value = str(secret or "").strip()
        if not value:
            return json.dumps({"ok": False, "error": "paste a base32 secret"})
        if not core.is_secret(value):
            return json.dumps({"ok": False, "error": "not a valid base32 secret"})
        info = core.totp_info(value)
        return json.dumps({
            "ok": True,
            "code": str(info.get("code") or ""),
            "remaining": int(info.get("remaining") or 0),
            "period": int(info.get("period") or 30),
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})


# ------------------------------------------------------------------ workbook views
def _resolve_workbook(path):
    path = str(path or "").strip() or str(App.workbookPath())
    candidates = [path]
    if path.startswith("/sdcard/"):
        candidates.append("/storage/emulated/0/" + path[len("/sdcard/"):])
    if path.startswith("/storage/emulated/0/"):
        candidates.append("/sdcard/" + path[len("/storage/emulated/0/"):])
    expanded = os.path.expanduser(path)
    if expanded not in candidates:
        candidates.append(expanded)
    name = os.path.basename(path)
    root = ""
    try:
        root = str(App.storageRoot() or "")
    except Exception:
        pass
    if name:
        bases = []
        if root:
            bases.append(os.path.join(root, "exports"))
        bases.extend([
            "/storage/emulated/0/AUTO_CREATE_CHAND/exports",
            "/sdcard/AUTO_CREATE_CHAND/exports",
            "/storage/emulated/0/Download",
            "/sdcard/Download",
            "/storage/emulated/0",
            "/sdcard",
        ])
        for base in bases:
            candidates.append(os.path.join(base, name))
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate
    return path


def _workbook_problem(path):
    if not os.path.exists(path):
        return ("file not found: %s\n(put accounts.xlsx in AUTO_CREATE_CHAND/exports "
                "or grant All files access)" % path)
    if not os.access(path, os.R_OK):
        return "permission denied reading: %s" % path
    return ""


def _cookie_column(header):
    for name in ("cookie", "cookies"):
        if name in header:
            return header.index(name)
    return 3


def records_view(path=""):
    """Formatted workbook rows for the Records tab."""
    try:
        core = _ensure_modules()
        target = _resolve_workbook(path)
        problem = _workbook_problem(target)
        if problem:
            return problem
        rows = core.xlsx_read(target)
        if not rows:
            return "no rows in " + target
        header = [str(value).strip().lower() for value in rows[0]]
        uid_column = header.index("uid") if "uid" in header else 0
        pass_column = header.index("pass") if "pass" in header else (
            header.index("password") if "password" in header else 1)
        twofa_column = header.index("2fa key") if "2fa key" in header else (
            header.index("2fa") if "2fa" in header else 2)
        cookie_column = _cookie_column(header)
        data = rows[1:]
        lines = ["%d record%s · %s" % (len(data), "" if len(data) == 1 else "s", target), ""]
        if not data:
            lines.append("no accounts recorded yet")
            return "\n".join(lines)
        lines.append("%-18s %-18s %-22s %s" % ("UID", "PASSWORD", "2FA KEY", "COOKIE"))
        lines.append("-" * 72)
        shown = data[-120:]
        for raw in shown:
            cells = [str(value) for value in raw] + [""] * 5
            cookie = cells[cookie_column] if cookie_column < len(cells) else ""
            lines.append("%-18s %-18s %-22s %s" % (
                cells[uid_column][:18],
                cells[pass_column][:18],
                (cells[twofa_column] or "-")[:22],
                cookie[:90] + ("…" if len(cookie) > 90 else ""),
            ))
        if len(data) > len(shown):
            lines.append("")
            lines.append("… %d earlier rows hidden" % (len(data) - len(shown)))
        return "\n".join(lines)
    except Exception as exc:
        return "records failed: %s: %s" % (type(exc).__name__, exc)


def workbook_stats(path=""):
    try:
        core = _ensure_modules()
        target = _resolve_workbook(path)
        problem = _workbook_problem(target)
        if problem:
            return problem
        rows = core.xlsx_read(target)
        if not rows:
            return "0 records · " + target
        header = [str(value).strip().lower() for value in rows[0]]
        key_column = header.index("uid") if "uid" in header else 0
        cookie_column = _cookie_column(header)
        keys = set()
        records = 0
        for row in rows[1:]:
            if any(str(value).strip() for value in row):
                records += 1
            if key_column < len(row):
                key = str(row[key_column]).strip()
                if key:
                    keys.add(key)
        return "%d records · %d unique uids · %d columns · %s" % (
            records, len(keys), len(header), target)
    except Exception as exc:
        return "stats failed: %s: %s" % (type(exc).__name__, exc)


# ------------------------------------------------------------------ uid checker
_DEAD_MARKERS = (
    "content isn't available",
    "content isn’t available",
    "this page isn't available",
    "this page can't be displayed",
    "the link you followed may be broken",
    "page not found",
    "user not found",
    "we couldn't find",
)


def _cookie_map(header):
    jar = {}
    for part in str(header or "").split(";"):
        name, sep, value = part.strip().partition("=")
        if name and sep:
            jar[name.strip()] = value.strip()
    return jar


def _is_instagram(cookies):
    text = str(cookies or "")
    return "sessionid=" in text or "ds_user_id=" in text


def _check_facebook(uid):
    import json as _json
    import urllib.error
    import urllib.parse
    import urllib.request
    first = str(uid).split("|")[0].strip()
    if not first:
        return "dead"
    url = ("https://graph.facebook.com/%s/picture?redirect=false"
           % urllib.parse.quote(first))
    request = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"),
        "Accept": "application/json",
    })
    raw = ""
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read(200000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        raw = exc.read(200000).decode("utf-8", "ignore")
    except Exception:
        return "unknown"
    try:
        data = _json.loads(raw)
    except Exception:
        return "unknown"
    payload = data.get("data") if isinstance(data, dict) else None
    if isinstance(payload, dict) and payload.get("height"):
        return "alive"
    if isinstance(data, dict) and data.get("error"):
        return "dead"
    return "dead"


def _check_instagram(uid, cookies):
    import json as _json
    import urllib.error
    import urllib.request
    jar = _cookie_map(cookies)
    if not jar.get("sessionid"):
        return "dead"
    url = "https://www.instagram.com/api/v1/accounts/current_user/?edit=true"
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.instagram.com/",
        "X-IG-App-ID": "936619743392459",
        "X-Requested-With": "XMLHttpRequest",
        "Cookie": str(cookies or ""),
    }
    if jar.get("csrftoken"):
        headers["X-CSRFToken"] = jar["csrftoken"]
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            final = str(response.geturl() or url).lower()
            raw = response.read(300000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403, 404):
            return "dead"
        return "unknown"
    except Exception:
        return "unknown"
    if any(marker in final for marker in
           ("/accounts/suspended", "/accounts/login", "/challenge")):
        return "dead"
    try:
        data = _json.loads(raw)
    except Exception:
        return "unknown"
    if not isinstance(data, dict):
        return "unknown"
    user = data.get("user")
    if data.get("status") == "ok" and isinstance(user, dict):
        pk = str(user.get("pk") or user.get("pk_id") or "")
        if pk and str(uid) and pk != str(uid):
            return "dead"
        return "alive"
    if data.get("status") == "fail" or data.get("message") == "checkpoint_required":
        return "dead"
    return "unknown"


def _check_row(item):
    uid, cookies = item
    if _is_instagram(cookies):
        return _check_instagram(uid, cookies)
    return _check_facebook(uid)


def check_uids(path=""):
    _install_tee()
    from concurrent.futures import ThreadPoolExecutor
    try:
        core = _ensure_modules()
        target = _resolve_workbook(path)
        problem = _workbook_problem(target)
        if problem:
            App.log("[!] check: " + problem + "\n")
            return problem
        rows = core.xlsx_read(target)
        if not rows:
            App.log("[!] check: no rows in %s\n" % target)
            return "no rows in " + target
        header = [str(value).strip().lower() for value in rows[0]]
        uid_column = header.index("uid") if "uid" in header else 0
        cookie_column = _cookie_column(header)
        accounts = []
        seen = set()
        facebook_rows = 0
        instagram_rows = 0
        for row in rows[1:]:
            if uid_column < len(row):
                account = str(row[uid_column]).strip()
                cookies = str(row[cookie_column]).strip() if cookie_column < len(row) else ""
                if _is_instagram(cookies):
                    instagram_rows += 1
                else:
                    facebook_rows += 1
                if account and account not in seen:
                    seen.add(account)
                    accounts.append((account, cookies))
        if not accounts:
            App.log("[!] check: no uid values in %s\n" % target)
            return "no uid values in " + target
        if instagram_rows and facebook_rows:
            kind = "mixed"
        elif instagram_rows:
            kind = "instagram"
        else:
            kind = "facebook"
        App.log("[*] %s check: %d row(s) from %s\n" % (kind, len(accounts), target))
        counts = {"alive": 0, "dead": 0, "unknown": 0}
        states = {}
        lines = []
        workers = 4 if instagram_rows else 24
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = pool.map(_check_row, accounts)
            for (account, cookies), state in zip(accounts, results):
                counts[state] += 1
                states[account] = state
                tag = "ig" if _is_instagram(cookies) else "fb"
                line = "%-24s %-3s %s" % (account, tag, state)
                lines.append(line)
                App.log(line + "\n")
        removed = 0
        if counts["dead"]:
            kept = [rows[0]]
            for row in rows[1:]:
                account = str(row[uid_column]).strip() if uid_column < len(row) else ""
                if account and states.get(account) == "dead":
                    removed += 1
                    continue
                kept.append(row)
            try:
                core.xlsx_write(target, kept)
                App.log("[*] removed %d dead row(s) from %s\n" % (removed, target))
            except Exception as exc:
                removed = 0
                App.log("[!] could not update %s: %s\n" % (target, exc))
        summary = "alive %d · dead %d · unknown %d · total %d" % (
            counts["alive"], counts["dead"], counts["unknown"], len(accounts))
        if removed:
            summary += " · removed %d dead row(s)" % removed
        App.log("[*] %s check done: %s\n" % (kind, summary))
        return summary + "\n\n" + "\n".join(lines)
    except Exception as exc:
        return "check failed: %s: %s" % (type(exc).__name__, exc)
