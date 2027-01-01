# chand_blood.py - Blood Browser control plane for chand-em.
# Shared WebDriver server, binary/proot discovery, fast keep-alive transport,
# stealth CDP injection and a snapshot-cached WebDriver client.
import atexit
import http.client
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

DEFAULT_PORT = 4444
DEFAULT_DISTRO = os.environ.get("CHAND_BLOOD_DISTRO", "ubuntu").strip() or "ubuntu"

_LOCK = threading.RLock()
_BACKEND = None
_BACKEND_PROBED = False
_STATE = {
    "proc": None,
    "handle": None,
    "base": "",
    "port": 0,
    "owned": False,
    "backend": None,
    "started": 0.0,
}
_ATEXIT_SET = False


# ------------------------------------------------------------------ discovery
def _bin_dirs():
    dirs = []
    for part in (os.environ.get("PATH") or "").split(os.pathsep):
        if part and os.path.isdir(part) and part not in dirs:
            dirs.append(part)
    for var in ("PREFIX", "TERMUX_PREFIX", "TERMUX_PREFIX_DIR"):
        value = os.environ.get(var)
        if value:
            folder = os.path.join(value, "bin")
            if os.path.isdir(folder) and folder not in dirs:
                dirs.append(folder)
    for root in (
        "/data/data/com.termux/files/usr/bin",
        "/data/user/0/com.termux/files/usr/bin",
        "/data/data/ai.antigem/files/usr/bin",
        "/data/user/0/ai.antigem/files/usr/bin",
    ):
        if os.path.isdir(root) and root not in dirs:
            dirs.append(root)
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


def _proot_distro():
    return _which("proot-distro")


def _candidate_direct_bins():
    out = []
    env_bin = (os.environ.get("BLOOD_BROWSER_BIN") or "").strip()
    if env_bin:
        out.append(os.path.expanduser(env_bin))
    for name in ("blood-browser",):
        found = shutil.which(name)
        if found:
            out.append(found)
    out.extend([
        os.path.expanduser("~/.local/bin/blood-browser"),
        "/usr/local/bin/blood-browser",
        "/usr/bin/blood-browser",
    ])
    prefix = os.environ.get("PREFIX") or ""
    if prefix:
        out.append(os.path.join(prefix, "bin", "blood-browser"))
    seen, clean = set(), []
    for item in out:
        if item and item not in seen and os.path.isfile(item):
            seen.add(item)
            clean.append(item)
    return clean


def _rootfs_containers():
    roots = []
    for var in ("PREFIX", "TERMUX_PREFIX", "TERMUX_PREFIX_DIR"):
        value = os.environ.get(var)
        if value:
            roots.append(os.path.join(value, "var", "lib", "proot-distro", "containers"))
    for base in (
        "/data/data/com.termux/files/usr/var/lib/proot-distro/containers",
        "/data/user/0/com.termux/files/usr/var/lib/proot-distro/containers",
        "/data/data/ai.antigem/files/usr/var/lib/proot-distro/containers",
        "/data/user/0/ai.antigem/files/usr/var/lib/proot-distro/containers",
    ):
        if base not in roots:
            roots.append(base)
    seen, distros = set(), []
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        if DEFAULT_DISTRO in names:
            names.remove(DEFAULT_DISTRO)
            names.insert(0, DEFAULT_DISTRO)
        for name in names:
            binary = os.path.join(root, name, "rootfs", "usr", "local", "bin", "blood-browser")
            if name not in seen and os.path.isfile(binary):
                seen.add(name)
                distros.append((name, binary))
    return distros


def _probe(cmd, timeout=12):
    try:
        result = subprocess.run(
            cmd + ["version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, text=True,
        )
        if result.returncode == 0:
            lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
            return lines[0] if lines else "blood-browser"
    except Exception:
        pass
    return ""


def resolve_backend(refresh=False):
    """Returns dict: {'cmd': [argv prefix], 'version': str, 'kind': str}."""
    global _BACKEND, _BACKEND_PROBED
    with _LOCK:
        if _BACKEND_PROBED and not refresh:
            return _BACKEND
        _BACKEND_PROBED = True
        custom = (os.environ.get("BLOOD_BROWSER_CMD") or "").strip()
        if custom:
            cmd = shlex.split(custom)
            version = _probe(cmd, timeout=20) or "custom"
            _BACKEND = {"cmd": cmd, "version": version, "kind": "custom"}
            return _BACKEND
        direct_tried = []
        for binary in _candidate_direct_bins():
            direct_tried.append(binary)
            version = _probe([binary], timeout=10)
            if version:
                _BACKEND = {"cmd": [binary], "version": version, "kind": "native"}
                return _BACKEND
        proot = _proot_distro()
        if proot:
            for distro, binary in _rootfs_containers():
                # path inside the proot rootfs, not the host path
                cmd = [proot, "login", distro, "--", "/usr/local/bin/blood-browser"]
                version = _probe(cmd, timeout=20)
                if version:
                    _BACKEND = {
                        "cmd": cmd,
                        "version": version,
                        "kind": "proot:" + distro,
                    }
                    return _BACKEND
        _BACKEND = None
        return None


def ready():
    return resolve_backend() is not None


def version():
    backend = resolve_backend()
    return (backend or {}).get("version") or ""


def backend_kind():
    backend = resolve_backend()
    return (backend or {}).get("kind") or "missing"


# ------------------------------------------------------------------ status/http
def _token():
    return (os.environ.get("BLOOD_BROWSER_TOKEN") or "").strip()


def _status(base, timeout=1.2, token=None):
    parsed = urllib.parse.urlparse(base)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    path = (parsed.path or "").rstrip("/") + "/status"
    conn = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        headers = {"Accept": "application/json"}
        tok = token if token is not None else _token()
        if tok:
            headers["Authorization"] = "Bearer " + tok
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != 200:
            return None
        data = json.loads(raw.decode("utf-8", "ignore"))
        value = data.get("value") if isinstance(data, dict) else None
        if isinstance(value, dict) and value.get("message"):
            return value
        return value if isinstance(value, dict) else None
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _status_ready(base):
    info = _status(base)
    return bool(info and info.get("ready"))


def _free_port():
    holder = socket.socket()
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind(("127.0.0.1", 0))
    port = holder.getsockname()[1]
    holder.close()
    return port


def _log_dir():
    try:
        import chand_bypass as cb
        return cb.FOLDER_PATH
    except Exception:
        return os.environ.get("CHAND_HOME") or os.path.expanduser("~")


def _server_log_path():
    folder = _log_dir()
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = os.path.expanduser("~")
    return os.path.join(folder, "blood_server.log")


def _server_flags(max_sessions=None, port=None):
    args = [
        "serve", "--webdriver",
        f"--port={port}",
        f"--max-sessions={max_sessions}",
        f"--max-clients={max(256, max_sessions * 8)}",
    ]
    if (os.environ.get("CHAND_BLOOD_CDP") or "").strip().lower() in ("1", "true", "yes", "on"):
        args.append("--cdp")
    block = os.environ.get("CHAND_BLOOD_BLOCK")
    if block is None:
        # flash default: skip images/fonts/media on the signup path
        block = "*,GET,image;*,GET,font;*,GET,media"
    block = str(block).strip()
    if block.lower() in ("0", "off", "false", "no", "none"):
        block = ""
    if block:
        for rule in block.replace("\n", ";").split(";"):
            rule = rule.strip()
            if rule:
                args.append("--block-request=" + rule)
    return args


def _stop_proc(proc):
    if proc is None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _atexit_stop():
    try:
        stop_server()
    except Exception:
        pass


def _tail(path, limit=400):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as handle:
            return handle.read()[-limit:].strip()
    except OSError:
        return ""


def ensure_server(max_sessions=None, timeout=30.0):
    """Returns {'base': ..., 'port': ..., 'owned': bool, ...}. Reuses 4444 or spawns."""
    global _ATEXIT_SET
    with _LOCK:
        backend = resolve_backend()
        if backend is None:
            raise RuntimeError(
                "blood-browser not found; install it or set BLOOD_BROWSER_BIN "
                "(on Android install proot-distro ubuntu + blood-browser inside it)"
            )
        max_sessions = int(max_sessions or os.environ.get("BLOOD_MAX_SESSIONS") or 16)
        max_sessions = max(1, min(128, max_sessions))
        env_port = (os.environ.get("CHAND_BLOOD_PORT") or os.environ.get("BLOOD_PORT") or "").strip()
        candidates = []
        if env_port.isdigit():
            candidates.append(int(env_port))
        if DEFAULT_PORT not in candidates:
            candidates.append(DEFAULT_PORT)

        # existing server we can reuse (external or previous owned instance)
        current = _STATE
        if current.get("base") and _status_ready(current["base"]):
            current["port"] = int(current["port"] or candidates[0])
            if current.get("proc") is None:
                current["owned"] = False
            return _state_public()
        for port in candidates:
            base = f"http://127.0.0.1:{port}"
            if _status_ready(base):
                if current.get("proc") is not None:
                    _stop_proc(current.get("proc"))
                    try:
                        current.get("handle") and current["handle"].close()
                    except Exception:
                        pass
                _STATE.update({
                    "proc": None, "handle": None, "base": base, "port": port,
                    "owned": False, "backend": backend, "started": time.time(),
                })
                return _state_public()

        # clean dead process
        if current.get("proc") is not None and current["proc"].poll() is None:
            _stop_proc(current["proc"])
        try:
            if current.get("handle") is not None:
                current["handle"].close()
        except Exception:
            pass

        port = int(env_port) if env_port.isdigit() else _free_port()
        log_path = _server_log_path()
        try:
            if os.path.getsize(log_path) > 2 * 1024 * 1024:
                os.replace(log_path, log_path + ".1")
        except OSError:
            pass
        handle = open(log_path, "a", encoding="utf-8", errors="ignore")
        handle.write(f"\n--- blood server start {time.strftime('%Y-%m-%d %H:%M:%S')} port={port} ---\n")
        handle.flush()
        argv = backend["cmd"] + _server_flags(max_sessions=max_sessions, port=port)
        env = dict(os.environ)
        env.setdefault("BLOOD_BROWSER_NO_UPDATE_NOTIFIER", "1")
        env["NO_COLOR"] = "1"
        try:
            proc = subprocess.Popen(
                argv, stdout=handle, stderr=handle, stdin=subprocess.DEVNULL,
                start_new_session=True, env=env,
            )
        except Exception:
            handle.close()
            raise
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + float(timeout)
        ready_now = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            info = _status(base, timeout=1.0)
            if info and info.get("ready"):
                ready_now = True
                break
            time.sleep(0.08)
        if not ready_now:
            _stop_proc(proc)
            try:
                handle.close()
            except Exception:
                pass
            raise RuntimeError(
                "blood server did not answer /status: " + _tail(log_path, 400)
            )
        _STATE.update({
            "proc": proc, "handle": handle, "base": base, "port": port,
            "owned": True, "backend": backend, "started": time.time(),
        })
        if not _ATEXIT_SET:
            _ATEXIT_SET = True
            atexit.register(_atexit_stop)
        return _state_public()


def _state_public():
    backend = _STATE.get("backend") or resolve_backend() or {}
    return {
        "base": _STATE.get("base") or "",
        "port": _STATE.get("port") or 0,
        "owned": bool(_STATE.get("owned")),
        "kind": backend.get("kind") or "",
        "version": backend.get("version") or "",
        "proc": _STATE.get("proc"),
    }


def stop_server():
    with _LOCK:
        proc = _STATE.get("proc")
        owned = bool(_STATE.get("owned"))
        handle = _STATE.get("handle")
        _STATE.update({
            "proc": None, "handle": None, "base": "", "port": 0,
            "owned": False, "backend": None, "started": 0.0,
        })
        if owned and proc is not None:
            _stop_proc(proc)
        try:
            if handle is not None:
                handle.close()
        except Exception:
            pass


def restart_server(max_sessions=None):
    stop_server()
    return ensure_server(max_sessions=max_sessions)


def warmup(max_sessions=None):
    return ensure_server(max_sessions=max_sessions)


def describe():
    backend = resolve_backend()
    if backend is None:
        return "not installed"
    info = _STATE
    base = info.get("base") or ""
    if base and _status_ready(base):
        owner = "owned" if info.get("owned") else "external"
        return f"ready · {backend.get('version')} · {backend.get('kind')} · :{info.get('port')} ({owner})"
    return f"installed · {backend.get('version')} · {backend.get('kind')} · server stopped"


def status_snapshot():
    backend = resolve_backend() or {}
    base = _STATE.get("base") or ""
    live = bool(base and _status_ready(base))
    return {
        "installed": backend is not None,
        "version": backend.get("version") or "",
        "kind": backend.get("kind") or "",
        "base": base,
        "port": _STATE.get("port") or 0,
        "running": live,
        "owned": bool(_STATE.get("owned")),
    }


# ------------------------------------------------------------------ fast HTTP
class BloodHTTP:
    """Persistent keep-alive JSON client for the local WebDriver listener."""

    def __init__(self, base, token=None):
        parsed = urllib.parse.urlparse(base)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or 80
        self.prefix = (parsed.path or "").rstrip("/")
        self.token = token if token is not None else _token()
        self._conn = None
        self._lock = threading.Lock()

    def _close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def close(self):
        with self._lock:
            self._close()

    def _connect(self, timeout):
        self._close()
        self._conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def request(self, method, path, body=None, timeout=90):
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        full = self.prefix + path
        status = 0
        raw = b""
        with self._lock:
            for attempt in (0, 1):
                try:
                    if self._conn is None:
                        self._connect(timeout)
                    else:
                        try:
                            self._conn.timeout = timeout
                            if self._conn.sock is not None:
                                self._conn.sock.settimeout(timeout)
                        except Exception:
                            pass
                    self._conn.request(method, full, body=payload, headers=headers)
                    resp = self._conn.getresponse()
                    raw = resp.read()
                    status = resp.status
                    if resp.will_close:
                        self._close()
                    break
                except (http.client.HTTPException, OSError):
                    self._close()
                    if attempt:
                        raise
        text = raw.decode("utf-8", "ignore")
        try:
            data = json.loads(text)
        except Exception:
            data = {"raw": text}
        if status >= 400:
            error = RuntimeError(f"{method} {path} -> {status}: {text[:200]}")
            error.status = status
            raise error
        return data


# ------------------------------------------------------------------ client
SNAP_JS = r"""
const b = document.body;
let text = '';
try { text = b ? String(b.textContent || '') : ''; } catch (e) {}
let form = false;
try { form = !!document.querySelector('input[autocomplete="given-name"]'); } catch (e) {}
return JSON.stringify({
  url: String(location.href || ''),
  title: String(document.title || ''),
  ready: String(document.readyState || ''),
  body: text.slice(0, 12000),
  form: form
});
"""


class _LazyBloodWD:
    """Resolved on first use so chand_blood can import before chand_bypass."""

    def __new__(cls, base=None, engine="blood", lane="fb0"):
        import chand_bypass as cb

        class BloodWD(cb._WD):
            def __init__(self, base, engine="blood"):
                super().__init__(base, "blood")
                self.http = BloodHTTP(base)
                self._snap = None
                self._snap_at = 0.0
                self._snap_lock = threading.Lock()

            def _req(self, method, path, body=None, timeout=90):
                return self.http.request(method, path, body, timeout)

            def new_session(self, profile=None, cache=None):
                args = [
                    "--window-size=1100,900",
                    f"--user-agent={cb.DESKTOP_UA}",
                    "--lang=en-US",
                ]
                if profile:
                    args.append(f"--user-data-dir={profile}")
                proxy = cb.PROXY
                if proxy:
                    args.append(f"--proxy-server={proxy}")
                extra = (os.environ.get("BLOOD_SESSION_ARGS") or "").strip()
                if extra:
                    args.extend(shlex.split(extra))
                capabilities = {
                    "capabilities": {
                        "alwaysMatch": {
                            "browserName": "chrome",
                            "pageLoadStrategy": "none",
                            "timeouts": {
                                "implicit": 0,
                                "pageLoad": 60000,
                                "script": 30000,
                            },
                            "goog:chromeOptions": {"args": args},
                        }
                    }
                }
                response = self._req("POST", "/session", capabilities, timeout=120)
                self.session_id = (
                    (response.get("value") or {}).get("sessionId")
                    or response.get("sessionId")
                )
                if not self.session_id:
                    raise RuntimeError("blood session create failed")
                injected = False
                cdp_commands = [
                    ("Network.setUserAgentOverride", {
                        "userAgent": cb.DESKTOP_UA,
                        "acceptLanguage": "en-US,en;q=0.9",
                        "platform": "Win32",
                    }),
                    ("Page.addScriptToEvaluateOnNewDocument", {
                        "source": cb.STEALTH_JS,
                    }),
                ]
                for endpoint in ("/goog/cdp/execute", "/chromium/send_command"):
                    if injected:
                        break
                    ok_all = True
                    for cmd, params in cdp_commands:
                        try:
                            self._req("POST", self._s(endpoint), {
                                "cmd": cmd, "params": params,
                            }, timeout=10)
                        except Exception:
                            ok_all = False
                            if endpoint == "/chromium/send_command":
                                raise
                            break
                    if ok_all:
                        injected = True
                if not injected:
                    try:
                        cb.log("[!] blood stealth inject failed")
                    except Exception:
                        pass
                try:
                    self._req("POST", self._s("/timeouts"),
                              {"pageLoad": 60000, "script": 30000, "implicit": 0},
                              timeout=10)
                except Exception:
                    pass
                return self.session_id

            # ---- snapshot cache
            def invalidate(self):
                self._snap = None
                self._snap_at = 0.0

            def page_snapshot(self, max_age=0.12, fresh=False):
                now = time.time()
                with self._snap_lock:
                    if (not fresh and self._snap is not None
                            and now - self._snap_at <= max_age):
                        return self._snap
                try:
                    raw = self.execute(SNAP_JS)
                    data = json.loads(raw) if isinstance(raw, str) and raw else raw
                except Exception:
                    data = None
                if isinstance(data, dict):
                    with self._snap_lock:
                        self._snap = data
                        self._snap_at = time.time()
                    return data
                return None

            def url(self):
                snap = self.page_snapshot()
                if snap is not None:
                    return str(snap.get("url") or "")
                return super().url()

            def body(self):
                snap = self.page_snapshot()
                if snap is not None:
                    return str(snap.get("body") or "")
                return super().body()

            def ready_state(self):
                snap = self.page_snapshot()
                if snap is not None:
                    body = str(snap.get("body") or "")
                    return (f"{snap.get('title') or '-'} | loading={snap.get('ready') or ''}"
                            f" | chars={len(body)} | {snap.get('url') or ''}")
                return super().ready_state()

            # ---- mutations drop the snapshot
            def nav(self, url):
                self.invalidate()
                result = super().nav(url)
                self.invalidate()
                return result

            def click(self, selector, using="css selector", timeout=10):
                result = super().click(selector, using=using, timeout=timeout)
                self.invalidate()
                return result

            def click_visible(self, selector, using="css selector", timeout=10):
                result = super().click_visible(selector, using=using, timeout=timeout)
                self.invalidate()
                return result

            def send(self, selector, value, using="css selector", timeout=10):
                result = super().send(selector, value, using=using, timeout=timeout)
                self.invalidate()
                return result

            def send_visible(self, selector, value, using="css selector", timeout=15):
                result = super().send_visible(selector, value, using=using, timeout=timeout)
                self.invalidate()
                return result

            def press(self, keys):
                result = super().press(keys)
                self.invalidate()
                return result

            def execute_async(self, script, args=None, timeout=40):
                result = super().execute_async(script, args=args, timeout=timeout)
                self.invalidate()
                return result

            # ---- faster finds + Blood value handling
            def find(self, selector, timeout=25, using="css selector"):
                end = time.time() + max(0.0, float(timeout or 0))
                start = time.time()
                while True:
                    try:
                        value = self._req(
                            "POST", self._s("/element"),
                            {"using": using, "value": selector}, timeout=15,
                        ).get("value", {})
                        if isinstance(value, dict) and self.KEY in value:
                            return value[self.KEY]
                    except Exception as exc:
                        if cb.session_dead(exc):
                            raise RuntimeError(
                                f"browser session died: {str(exc)[:140]}"
                            ) from exc
                    remaining = end - time.time()
                    if remaining <= 0:
                        return None
                    waited = time.time() - start
                    gap = 0.03 if waited < 0.6 else (0.07 if waited < 2.5 else 0.14)
                    time.sleep(min(gap, remaining))

            def value_of(self, element, timeout=8):
                try:
                    value = self._req(
                        "GET", self._s(f"/element/{element}/property/value"),
                        timeout=timeout,
                    ).get("value")
                    if value is not None:
                        return str(value)
                except Exception:
                    pass
                try:
                    value = self.execute(
                        "return arguments[0] && arguments[0].value != null "
                        "? String(arguments[0].value) : '';",
                        [{self.KEY: element}],
                    )
                    return "" if value is None else str(value)
                except Exception:
                    return ""

            def quit(self):
                try:
                    if self.session_id:
                        self._req("DELETE", self._s(""), timeout=10)
                except Exception:
                    pass
                self.session_id = None
                self.http.close()

        return BloodWD(base, engine)


def WD(base=None, engine="blood", lane="fb0"):
    return _LazyBloodWD(base, engine, lane)
