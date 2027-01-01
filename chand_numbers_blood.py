#!/usr/bin/env python3
# chand_numbers_blood.py - flash-fast Blood Browser edition of chand_numbers.py.
# premium dashboard + CLI: Facebook signup from a phone list.
# powers the browser path with Blood Browser via chand_blood.py + chand_bypass.py.
import argparse
import asyncio
import collections
import getpass
import json
import os
import queue
import random
import re
import shutil
import sys
import threading
import time


def _bootstrap_bin_path():
    """Make Termux binaries discoverable even from a minimal PATH shell."""
    candidates = []
    for var in ("PREFIX", "TERMUX_PREFIX", "TERMUX_PREFIX_DIR"):
        value = os.environ.get(var)
        if value:
            candidates.append(os.path.join(value, "bin"))
    for exe in (sys.executable, os.path.realpath(sys.executable)):
        if exe:
            candidates.append(os.path.dirname(exe))
    try:
        candidates.append(os.path.join(sys.prefix, "bin"))
    except Exception:
        pass
    candidates.extend([
        "/data/data/com.termux/files/usr/bin",
        "/data/user/0/com.termux/files/usr/bin",
        "/data/data/ai.antigem/files/usr/bin",
        "/data/user/0/ai.antigem/files/usr/bin",
    ])
    parts = [part for part in (os.environ.get("PATH") or "").split(os.pathsep) if part]
    for folder in candidates:
        if folder and os.path.isdir(folder) and folder not in parts:
            parts.insert(0, folder)
    if parts:
        os.environ["PATH"] = os.pathsep.join(parts)


_bootstrap_bin_path()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chand_bypass as cb
import chand_blood as bl

STATE_NAME = "number_runs.jsonl"
PREFS_NAME = "chand_numbers.json"
RUN_LOG_NAME = "numbers_run.log"

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_LOG_LOCK = threading.RLock()
_TLS = threading.local()
_ACTIVE_DASH = None


# ------------------------------------------------------------------ style
class T:
    CLAY = cb.Palette.CLAY
    MOSS = cb.Palette.MOSS
    SAND = cb.Palette.SAND
    BONE = cb.Palette.BONE
    MUTED = cb.Palette.MUTED
    RULE = cb.Palette.RULE
    BOLD = cb.Palette.BOLD
    DIM = cb.Palette.DIM
    RED = "\033[38;5;167m"
    BLUE = "\033[38;5;109m"


def S(text, *styles):
    return cb.paint(text, *styles)


def plain(text):
    return ANSI_RE.sub("", str(text))


def vlen(text):
    return len(plain(text))


def fit(text, width):
    text = str(text or "")
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width == 1:
        return text[:1]
    return text[:width - 1] + "…"


def build_segments(segments, limit):
    parts, used = [], 0
    for entry in segments:
        if isinstance(entry, str):
            text, raw = entry, ()
        else:
            text, raw = entry[0], entry[1:]
        styles = []
        for item in raw:
            if not item:
                continue
            if isinstance(item, (tuple, list)):
                styles.extend(style for style in item if style)
            else:
                styles.append(item)
        room = limit - used
        if room <= 0:
            break
        shown = fit(text, room)
        if not shown:
            continue
        parts.append(S(shown, *styles) if styles else shown)
        used += vlen(shown)
    return "".join(parts), used


def row(width, left, right=()):
    right_text, rlen = ("", 0)
    if right:
        right_text, rlen = build_segments(right, max(0, width // 2))
    left_limit = width - (rlen + 1 if rlen else 0)
    left_text, llen = build_segments(left, max(0, left_limit))
    gap = max(1, width - llen - rlen) if rlen else max(0, width - llen)
    line = left_text + " " * gap + right_text
    extra = width - vlen(line)
    if extra > 0:
        line += " " * extra
    return line


def rule_line(width):
    return S("─" * max(0, width), T.RULE)


def section_rule(width, title):
    label = " " + str(title).upper() + " "
    rem = width - len(label)
    return S(label, T.BOLD, T.BONE) + S("─" * max(0, rem), T.RULE)


def terminal_size():
    try:
        cols, rows = shutil.get_terminal_size((88, 24))
    except OSError:
        cols, rows = 88, 24
    return max(44, min(cols, 96)), max(12, rows)


def clock(ts=None):
    return time.strftime("%H:%M:%S", time.localtime(ts))


def mmss(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def duration(seconds):
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{seconds:.1f}s"
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def clear_screen():
    if sys.stdout.isatty():
        sys.stdout.write("\033[H\033[2J")
    sys.stdout.flush()


def cell(text, width, *styles):
    shown = fit(text, width)
    body = S(shown, *styles) if styles else shown
    return body + " " * max(0, width - len(shown))


def tile_lines(width, tiles, cols=None):
    if cols is None:
        cols = 4 if width >= 72 else 2
    gap = 2
    colw = max(10, (width - gap * (cols - 1)) // cols)
    out = []
    for start in range(0, len(tiles), cols):
        chunk = tiles[start:start + cols]
        labels = (" " * gap).join(cell(t[0].upper(), colw, T.BOLD, T.MUTED) for t in chunk)
        values = (" " * gap).join(
            cell(t[1], colw, T.BOLD, *(t[3] if len(t) > 3 and t[3] else (T.BONE,)))
            for t in chunk)
        subs = (" " * gap).join(cell(t[2], colw, T.DIM, T.MUTED) for t in chunk)
        out.extend([labels, values, subs, ""])
    if out and out[-1] == "":
        out.pop()
    return out


def screen(lines):
    if sys.stdout.isatty():
        sys.stdout.write("\033[H\033[2J" + "\n".join(lines) + "\n")
    else:
        sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()


# ------------------------------------------------------------------ log routing
def _wid_prefix():
    wid = getattr(_TLS, "wid", None)
    if wid is None:
        return ""
    return f"w{wid} "


def tagged_log(message):
    dash = _ACTIVE_DASH
    if dash is not None:
        dash.on_log(message)
        return
    with _LOG_LOCK:
        print(f"{_wid_prefix()}{message}", flush=True)


def ensure_log_patch():
    if not getattr(cb.log, "_numbers_tagged", False):
        tagged_log._numbers_tagged = True
        cb.log = tagged_log
    if not getattr(cb.show_account, "_numbers_quiet", False):
        original = cb.show_account

        def quiet_show(record):
            if cb.ANDROID_EMBEDDED and getattr(cb, "_ANDROID", None) is not None:
                try:
                    cb._ANDROID.record(record)
                except Exception:
                    pass
            dash = _ACTIVE_DASH
            if dash is not None:
                dash.on_account(record)
                return
            original(record)

        quiet_show._numbers_quiet = True
        cb.show_account = quiet_show


# ------------------------------------------------------------------ prefs & files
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
    by_ram = max(1, (avail_mb - 250) // 300)
    cap = 8 if bl.ready() else 6
    return max(1, min(cpus, by_ram, cap))


def prefs_path():
    return os.path.join(cb.FOLDER_PATH, PREFS_NAME)


def load_prefs():
    defaults = {
        "numbers": "",
        "xlsx_path": "",
        "engine": "blood",
        "retries": 1,
        "workers": 0,
        "delay": 0,
        "twofa": False,
        "show": False,
        "em_dir": "",
        "service": "FACEBOOK 1",
        "blood_edition": False,
    }
    migrated = False
    try:
        with open(prefs_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            defaults.update(data)
            if not data.get("blood_edition"):
                # first run of the Blood edition: switch old prefs to Blood
                defaults["engine"] = "blood"
                defaults["blood_edition"] = True
                migrated = True
    except (OSError, json.JSONDecodeError):
        pass
    if migrated:
        save_prefs(defaults)
    return defaults


def save_prefs(prefs):
    try:
        os.makedirs(os.path.dirname(prefs_path()) or ".", exist_ok=True)
        with open(prefs_path(), "w", encoding="utf-8") as handle:
            json.dump(prefs, handle, indent=2)
            handle.write("\n")
    except OSError as exc:
        print(f"  {S('could not save prefs', T.CLAY)} {exc}")


def load_numbers(path):
    numbers, seen = [], set()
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


DONE_STATUSES = ("confirmed", "created", "otp", "unconfirmed")


def record_done(record):
    if not isinstance(record, dict):
        return False
    if str(record.get("uid") or "").strip():
        return True
    return str(record.get("status") or "").strip().lower() in DONE_STATUSES


def account_saved(uid, status):
    return bool(str(uid or "").strip()) or str(status or "").strip().lower() in DONE_STATUSES


def state_path():
    return os.path.join(cb.FOLDER_PATH, STATE_NAME)


def short(path, limit=52):
    path = str(path or "")
    if len(path) <= limit:
        return path
    keep = max(6, (limit - 1) // 2)
    return path[:keep] + "…" + path[-(limit - 1 - keep):]


# ------------------------------------------------------------------ prompts
def prompt(label, default=""):
    try:
        value = input(f"  {S('›', T.BOLD, T.CLAY)} {S(label + ' ', T.MUTED)}").strip()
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


def ask_password():
    label = "password for all accounts (blank = random each) "
    try:
        if sys.stdin.isatty():
            return getpass.getpass(f"  {S('›', T.BOLD, T.CLAY)} {label}").strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    try:
        return input(f"  {S('›', T.BOLD, T.CLAY)} {label}").strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def press_enter():
    try:
        input(f"  {S('›', T.DIM, T.MUTED)} {S('enter to continue', T.DIM, T.MUTED)}")
    except EOFError:
        pass


# ------------------------------------------------------------------ dashboard
STAGE_LABELS = {
    "idle": "idle",
    "boot": "booting",
    "load": "loading",
    "form": "form",
    "fill": "filled",
    "submit": "submit",
    "verify": "verify",
    "confirm": "confirm",
    "landed": "landed",
    "failed": "failed",
    "retry": "retry",
}
STAGE_STYLES = {
    "idle": (T.DIM, T.MUTED),
    "boot": (T.MUTED,),
    "load": (T.SAND,),
    "form": (T.SAND,),
    "fill": (T.SAND,),
    "submit": (T.CLAY,),
    "verify": (T.CLAY,),
    "confirm": (T.CLAY,),
    "landed": (T.BOLD, T.MOSS),
    "failed": (T.BOLD, T.RED),
    "retry": (T.SAND,),
}


class Dashboard:
    """Thread-safe live dashboard for run_numbers / manual accounts."""

    def __init__(self, total=0, workers=1, mode="file", source="", workbook="",
                 engine="", state_done=0):
        self.tty = bool(sys.stdout.isatty())
        self.total = max(0, int(total or 0))
        self.mode = mode
        self.source = source
        self.workbook = workbook
        self.engine = engine
        self.state_done = state_done
        self.workers = {}
        for index in range(1, max(1, int(workers or 1)) + 1):
            self.workers[index] = self._blank_lane()
        self.events = collections.deque(maxlen=120)
        self.started = time.time()
        self.made = 0
        self.failed = 0
        self.attempts = 0
        self.finished = 0
        self.started_numbers = 0
        self.running = False
        self._lock = threading.RLock()
        self._ticker = None
        self._last_frame = ""
        self._log_handle = None
        self._last_event_key = (None, "", 0.0)
        self._last_android_emit = 0.0
        self._android = bool(cb.ANDROID_EMBEDDED and getattr(cb, "_ANDROID", None) is not None)

    @staticmethod
    def _blank_lane():
        return {
            "number": "", "stage": "idle", "detail": "", "identity": "", "dob": "",
            "uid": "", "started": 0.0, "finished": 0.0, "attempt": 0, "active": False,
            "seq": 0,
        }

    # ---- lifecycle
    def start(self):
        global _ACTIVE_DASH
        ensure_log_patch()
        _ACTIVE_DASH = self
        self.running = True
        try:
            self._log_handle = open(os.path.join(cb.FOLDER_PATH, RUN_LOG_NAME),
                                    "a", encoding="utf-8")
        except OSError:
            self._log_handle = None
        if self.tty:
            sys.stdout.write("\033[?1049h\033[?25l\033[2J\033[H")
            sys.stdout.flush()
        if self.tty or self._android:
            self._ticker = threading.Thread(target=self._tick, daemon=True)
            self._ticker.start()
            self.render(force=True)

    def stop(self):
        global _ACTIVE_DASH
        self.running = False
        if self._ticker is not None:
            self._ticker.join(timeout=0.6)
            self._ticker = None
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None
        if self._android:
            try:
                self._emit_android(force=True)
            except Exception:
                pass
        if _ACTIVE_DASH is self:
            _ACTIVE_DASH = None
        if self.tty:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()

    def _tick(self):
        while self.running:
            try:
                self.render()
            except Exception:
                pass
            time.sleep(0.12)

    # ---- state updates
    def sync(self, **values):
        with self._lock:
            for key, value in values.items():
                setattr(self, key, value)

    def _lane(self, wid):
        if wid not in self.workers:
            self.workers[wid] = self._blank_lane()
        return self.workers[wid]

    def worker_start(self, wid, number, index, total, attempt=1):
        now = time.time()
        with self._lock:
            lane = self._lane(wid)
            lane.update(number=number, stage="boot", detail="", identity="", dob="",
                        uid="", started=now, finished=0.0, attempt=attempt,
                        active=True, seq=index)
            self.started_numbers = max(self.started_numbers, index)
            if total:
                self.total = total
            self._event_locked(wid, f"{number}  started", "info", now)

    def worker_attempt(self, wid, attempt):
        with self._lock:
            lane = self._lane(wid)
            lane["attempt"] = attempt
            lane["stage"] = "retry" if attempt > 1 else lane.get("stage", "boot")

    def worker_identity(self, wid, identity):
        with self._lock:
            self._lane(wid)["identity"] = str(identity or "")

    def worker_backoff(self, wid, wait):
        with self._lock:
            lane = self._lane(wid)
            lane["stage"] = "retry"
            lane["detail"] = f"backoff {int(wait)}s"
            self._event_locked(wid, f"backoff {int(wait)}s · retry", "warn")

    def worker_done(self, wid, ok, detail="", attempt=0):
        now = time.time()
        with self._lock:
            lane = self._lane(wid)
            lane["active"] = False
            lane["finished"] = now
            lane["stage"] = "landed" if ok else "failed"
            number = lane.get("number") or ""
            if ok:
                info = str(detail or "").strip()
                if info.isdigit():
                    lane["uid"] = info
                    text = f"{number}  landed  ·  uid {info}"
                else:
                    lane["uid"] = ""
                    if info == "otp":
                        text = f"{number}  saved at otp"
                    else:
                        extra = "" if info in ("", "saved") else f"  ·  {info}"
                        text = f"{number}  saved{extra}"
                self._event_locked(wid, text, "ok", now)
            else:
                info = str(detail or "").strip()
                text = f"{number}  failed"
                if info and info.lower() not in ("failed", "error"):
                    text += f"  ·  {info}"
                self._event_locked(wid, text, "err", now)

    def note(self, text, level="warn"):
        with self._lock:
            self._event_locked(None, text, level)

    # ---- library hooks
    def on_account(self, record):
        if not isinstance(record, dict):
            return
        with self._lock:
            # hook is called inside the active worker thread
            wid = getattr(_TLS, "wid", None)
            if wid is not None:
                lane = self._lane(wid)
                if record.get("uid"):
                    lane["uid"] = str(record.get("uid"))
                status = str(record.get("status") or "")
                if status:
                    lane["detail"] = status

    def on_log(self, message):
        clean = plain(message).strip()
        if not clean:
            return
        wid = getattr(_TLS, "wid", None)
        if self._log_handle is not None and not clean.startswith("[gql]"):
            try:
                tag = f"w{wid}" if wid is not None else "--"
                self._log_handle.write(f"{clock()} {tag} {clean}\n")
            except OSError:
                pass
        self._consume(wid, clean)

    def _consume(self, wid, clean):
        match = re.match(r"^\[(\*|!|\+|gql|i)\]\s*(.*)$", clean)
        if not match:
            return
        kind, body = match.group(1), match.group(2).strip()
        if kind == "gql":
            return
        low = body.lower()
        dur = ""
        dm = re.search(r"(\d+(?:\.\d+)?)s$", body)
        if dm:
            dur = dm.group(1) + "s"
        with self._lock:
            lane = self._lane(wid) if wid is not None else None
            if lane is not None:
                if low.startswith("engine "):
                    lane["stage"] = "boot"
                    lane["detail"] = body
                elif low.startswith("driver up"):
                    lane["stage"] = "boot"
                    lane["detail"] = "driver"
                elif low.startswith("session ready"):
                    lane["stage"] = "boot"
                    lane["detail"] = "session"
                elif low.startswith("opening "):
                    lane["stage"] = "load"
                    lane["detail"] = "opening form"
                elif low.startswith("form ready"):
                    lane["stage"] = "form"
                    lane["detail"] = f"form ready {dur}".strip()
                elif low.startswith("dob "):
                    lane["dob"] = body[4:].strip()
                    lane["detail"] = f"dob {lane['dob']}"
                elif low.startswith("form filled"):
                    lane["stage"] = "fill"
                    lane["detail"] = f"filled {dur}".strip()
                elif low.startswith("submitting"):
                    lane["stage"] = "submit"
                    lane["detail"] = "submitting"
                elif low.startswith("submitted"):
                    lane["stage"] = "verify"
                    lane["detail"] = f"verifying {dur}".strip()
                elif "uid" in low and ("landed" in low or "confirmed" in low):
                    lane["stage"] = "landed"
                    uid_match = re.search(r"uid\s+(\d{5,})", body)
                    if uid_match:
                        lane["uid"] = uid_match.group(1)
                        lane["detail"] = "uid " + lane["uid"]
                elif "otp page reached" in low:
                    lane["stage"] = "confirm"
                    lane["detail"] = "otp saved"
                elif "confirmation page" in low:
                    lane["stage"] = "confirm"
                    lane["detail"] = "confirmation"
                elif low.startswith("registration error"):
                    lane["stage"] = "failed"
                    lane["detail"] = body.split(":", 1)[-1].strip()[:60]
            if kind == "!":
                if low.startswith("cleared old"):
                    return
                if low.startswith("backoff"):
                    return
                text = body
                if low.startswith("registration error"):
                    text = "error · " + body.split(":", 1)[-1].strip()
                elif low.startswith("submit did not advance"):
                    text = "submit stalled · refiring"
                level = "err" if any(word in low for word in (
                    "error", "rejected", "stopped", "not set", "failed", "died")) else "warn"
                self._event_locked(wid, text[:96], level)
            elif kind == "+":
                uid_match = re.search(r"uid\s+(\d{5,})", body)
                if uid_match and lane is not None:
                    lane["uid"] = uid_match.group(1)
                    lane["stage"] = "landed"

    def _event_locked(self, wid, text, level, ts=None):
        now = float(ts or time.time())
        key = (wid, text, self._last_event_key[2])
        if self._last_event_key[0] == wid and self._last_event_key[1] == text \
                and now - self._last_event_key[2] < 1.5:
            return
        self._last_event_key = (wid, text, now)
        event = {"ts": now, "wid": wid, "text": text, "level": level}
        self.events.append(event)
        if not self.tty:
            tag = f"w{wid}" if wid is not None else "--"
            print(f"{clock(now)}  {tag:<3}  {text}", flush=True)

    # ---- rendering
    def _emit_android(self, force=False):
        if not self._android:
            return
        now = time.time()
        if not force and now - self._last_android_emit < 0.35:
            return
        self._last_android_emit = now
        with self._lock:
            payload = {
                "made": self.made,
                "failed": self.failed,
                "attempts": self.attempts,
                "finished": self.finished,
                "total": self.total,
                "mode": self.mode,
                "source": os.path.basename(self.source or ""),
                "workbook": os.path.basename(self.workbook or ""),
                "engine": self.engine,
                "elapsed": max(0.0, now - self.started),
                "lanes": [],
            }
            for wid, lane in sorted(self.workers.items()):
                lane_copy = dict(lane)
                if lane_copy.get("started"):
                    end = lane_copy.get("finished") or now
                    lane_copy["elapsed"] = max(0.0, end - lane_copy["started"])
                else:
                    lane_copy["elapsed"] = 0.0
                lane_copy["wid"] = wid
                payload["lanes"].append(lane_copy)
        try:
            cb._ANDROID.dashboard(payload)
        except Exception:
            pass

    def render(self, force=False):
        if self._android:
            try:
                self._emit_android(force=force)
            except Exception:
                pass
        if not self.tty:
            return
        try:
            cols, rows = shutil.get_terminal_size((88, 24))
        except OSError:
            cols, rows = 88, 24
        width = max(44, min(cols, 96))
        height = max(12, rows)
        frame = self._compose(width, height)
        if not force and frame == self._last_frame:
            return
        self._last_frame = frame
        sys.stdout.write("\033[H" + frame + "\033[J")
        sys.stdout.flush()

    def _compose(self, width, height):
        now = time.time()
        with self._lock:
            made, failed = self.made, self.failed
            attempts = self.attempts
            finished = self.finished
            total = self.total
            elapsed = max(0.0, now - self.started)
            rate = (made / elapsed * 60.0) if elapsed > 0.5 else 0.0
            lanes = [(wid, dict(lane)) for wid, lane in sorted(self.workers.items())]
            events = list(self.events)[-12:]
            source = self.source
            workbook = self.workbook
            engine = self.engine
            mode = self.mode

        active = sum(1 for _, lane in lanes if lane["active"])
        lines = []
        lines.append(row(
            width,
            [("C H A N D", T.BOLD, T.CLAY), ("  /  ", T.RULE),
             ("N U M B E R S", T.BOLD, T.BONE)],
            [("● LIVE", T.BOLD, T.MOSS), ("  " + mmss(elapsed), T.MUTED)],
        ))
        meta_bits = [mode]
        if source:
            meta_bits.append(os.path.basename(source))
        if workbook:
            meta_bits.append("workbook " + os.path.basename(workbook))
        if engine:
            meta_bits.append(engine)
        if height >= 20:
            lines.append(row(width, [("  " + "  ·  ".join(meta_bits), T.DIM, T.MUTED)]))
        lines.append(rule_line(width))
        lines.append("")

        tiles = [
            ("made", str(made), "accounts", (T.BOLD, T.MOSS)),
            ("failed", str(failed), "errors", (T.BOLD, T.RED if failed else T.BONE)),
            ("active", f"{active}/{len(lanes)}", "workers", (T.BOLD, T.SAND)),
            ("rate", f"{rate:.1f}/min", f"{finished}/{total if total else '?'} done",
             (T.BOLD, T.BONE)),
        ]
        lines.extend(tile_lines(width, tiles))
        lines.append("")

        if total:
            ratio = max(0.0, min(1.0, finished / float(total)))
        else:
            ratio = 0.0
        bar_room = width - 38
        bar_w = max(10, min(34, bar_room)) if bar_room >= 10 else 10
        filled = int(round(bar_w * ratio))
        if total:
            pct = f"{int(ratio * 100):>3d}%"
            if finished > 0:
                eta_s = elapsed / finished * max(0, total - finished)
                eta = mmss(eta_s)
            else:
                eta = "--:--"
            counts = f"{finished}/{total}"
        else:
            pct = "   "
            eta = "--:--"
            counts = str(finished)
        lines.append(row(
            width,
            [(" " + "█" * filled, T.MOSS), ("░" * (bar_w - filled), T.RULE),
             ("  ",), (counts, T.BOLD, T.BONE),
             ("   " + pct, T.MUTED), ("   eta " + eta, T.DIM, T.MUTED)],
            [(f"{attempts} tries", T.DIM, T.MUTED)],
        ))
        lines.append("")

        workers_block = [section_rule(width, "workers")]
        num_w = 16 if width >= 68 else 14
        for wid, lane in lanes:
            if not lane["number"]:
                workers_block.append(row(
                    width,
                    [(" " + f"w{wid}", T.BOLD, T.CLAY), ("   idle", T.DIM, T.MUTED)],
                ))
                continue
            stage = lane["stage"]
            label = STAGE_LABELS.get(stage, stage)
            style = STAGE_STYLES.get(stage, (T.MUTED,))
            if lane["started"]:
                end = lane["finished"] or now
                lane_elapsed = max(0.0, end - lane["started"])
            else:
                lane_elapsed = 0.0
            if stage == "landed":
                detail = ("uid " + lane["uid"]) if lane["uid"] else (lane["detail"] or "saved")
            elif stage == "failed":
                detail = lane["detail"] or "failed"
            elif stage == "confirm":
                detail = "confirmation"
            elif stage == "verify":
                detail = lane["detail"] or "verifying"
            elif lane["dob"] and stage == "fill":
                detail = "dob " + lane["dob"]
            elif stage == "form" and lane["detail"]:
                detail = lane["detail"]
            elif stage == "fill" and lane["detail"]:
                detail = lane["detail"]
            elif lane["identity"] and stage == "submit":
                detail = lane["identity"]
            else:
                detail = lane["detail"]
            segments = [
                (" " + f"w{wid}", T.BOLD, T.CLAY),
                ("   ", ()),
                (f"{lane['number']:<{num_w}}", T.BONE),
                ("  ", ()),
                (f"{label:<8}", *style),
                ("  ", ()),
            ]
            if lane["attempt"] and lane["attempt"] > 1:
                segments.append((f"try {lane['attempt']}  ", T.DIM, T.MUTED))
            else:
                segments.append(("        ", ()))
            segments.append((detail, T.DIM, T.MUTED))
            workers_block.append(row(width, segments, [(duration(lane_elapsed), T.MUTED)]))

        footer = [
            rule_line(width),
            row(width, [(" ctrl+c stop", T.DIM, T.MUTED)], [(clock(now), T.MUTED)]),
        ]

        fixed = lines + [workers_block[0]]
        if len(fixed) + len(footer) > height:
            # ultra-tight terminal: drop meta + tiles spacing first
            lines = [lines[0], rule_line(width), workers_block[0]]
            fixed = list(lines)
        allowed_lanes = max(0, height - len(fixed) - len(footer))
        lanes_keep = workers_block[1:1 + min(len(workers_block) - 1, allowed_lanes)]
        body = list(fixed) + lanes_keep
        remain = height - len(body) - len(footer)
        if remain >= 3:
            body.append(section_rule(width, "activity"))
            slots = remain - 1
            for event in events[-slots:]:
                body.append(self._format_event(width, event))
        pad = max(0, height - len(body) - len(footer))
        body.extend([""] * pad)
        final = body + footer
        return "\n".join(final[:height])

    @staticmethod
    def _format_event(width, event):
        ts = clock(event["ts"])[3:]
        wid = event["wid"]
        wid_text = f"w{wid}" if wid is not None else "--"
        level = event["level"]
        style = {
            "ok": (T.MOSS,),
            "err": (T.RED,),
            "warn": (T.SAND,),
            "info": (T.BONE,),
        }.get(level, (T.BONE,))
        return row(width, [
            (" " + ts, T.DIM, T.MUTED),
            ("  " + f"{wid_text:<3}", T.MUTED),
            ("  ", ()),
            (event["text"], *style),
        ])


# ------------------------------------------------------------------ number feeder
def number_feeder(count, workers=1, prefs=None):
    """Background producer: pulls fresh numbers from the Vexnum bot into a queue."""
    feed = queue.Queue()
    stop = threading.Event()

    def produce():
        try:
            import chand_em
            em_prefs = chand_em.load_prefs()
            if isinstance(prefs, dict):
                if prefs.get("em_dir"):
                    em_prefs["em_dir"] = prefs["em_dir"]
                if prefs.get("service"):
                    em_prefs["service"] = prefs["service"]

            async def work():
                source = chand_em.EmSource(em_prefs["em_dir"], em_prefs["service"])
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
            cb.log(f"[!] number source stopped: {type(exc).__name__}: {str(exc)[:160]}")
        finally:
            for _ in range(max(1, workers)):
                feed.put(None)

    thread = threading.Thread(target=produce, daemon=True)
    thread.start()
    return feed, stop


# ------------------------------------------------------------------ run
def _stop_requested():
    if cb.ANDROID_EMBEDDED and getattr(cb, "_ANDROID", None) is not None:
        try:
            return bool(cb._ANDROID.stopped())
        except Exception:
            return False
    return False


def _sleep_stop(stop, seconds):
    end = time.time() + max(0.0, float(seconds or 0))
    while time.time() < end:
        if stop.is_set() or _stop_requested():
            stop.set()
            return True
        time.sleep(min(0.25, max(0.01, end - time.time())))
    return stop.is_set()


def _plan_card(numbers_file, pending, state, xlsx, cfg, engine, workers, dry_run=False):
    width, _ = terminal_size()
    done = len([record for record in state.values() if record_done(record)])
    lines = [
        "",
        row(width, [("C H A N D", T.BOLD, T.CLAY), ("  /  ", T.RULE),
                    ("N U M B E R S", T.BOLD, T.BONE)],
            [("PLAN", T.BOLD, T.MUTED)]),
        rule_line(width),
        "",
    ]
    tiles = [
        ("numbers", str(len(pending)), os.path.basename(numbers_file or "queue"), (T.BOLD, T.BONE)),
        ("workbook", str(max(0, cb.xlsx_count(xlsx))), os.path.basename(xlsx), (T.BOLD, T.BONE)),
        ("records", str(done), STATE_NAME, (T.BOLD, T.MOSS if done else T.BONE)),
        ("engine", engine, f"{workers} worker" + ("s" if workers != 1 else ""), (T.BOLD, T.BONE)),
    ]
    lines.extend(tile_lines(width, tiles))
    lines.append(rule_line(width))
    if dry_run and pending:
        lines.append("")
        for number in pending[:10]:
            lines.append(row(width, [(" " + number, T.BONE)]))
        if len(pending) > 10:
            lines.append(row(width, [(f"  … {len(pending) - 10} more", T.DIM, T.MUTED)]))
    lines.append("")
    print("\n".join(lines), flush=True)


def run_numbers(numbers_file, password, xlsx_path="", engine="auto", limit=0, start=1,
                retries=1, delay=0, redo=False, show=False, twofa=False, dry_run=False,
                workers=0, feeder=None):
    cfg = cb.load_config()
    if xlsx_path:
        cfg["xlsx_path"] = xlsx_path
    cfg["engine"] = engine or "blood"
    cfg["xlsx"] = True
    cfg["confirm_mode"] = "landed"
    cfg["show"] = bool(show)
    cfg["twofa_enroll"] = bool(twofa)
    cb.apply_runtime(cfg)

    state = load_state(state_path())
    xlsx = cb.asset_path(cfg.get("xlsx_path", "exports/accounts.xlsx"))
    requested_workers = int(workers or 0)
    worker_count = max(1, requested_workers or auto_workers())

    if feeder is not None:
        numbers, pending = [], []
        total = int(limit or 0)
        mode_label = "auto · vexnum"
        source_label = "vexnum bot"
    else:
        numbers = load_numbers(numbers_file)
        pending = []
        for index, number in enumerate(numbers, 1):
            if index < start:
                continue
            if not redo and record_done(state.get(number)):
                continue
            pending.append(number)
        cap = int(limit or 0) or len(pending)
        pending = pending[:cap]
        total = len(pending)
        mode_label = "file"
        source_label = numbers_file

    if dry_run:
        _plan_card(numbers_file, pending, state, xlsx, cfg, cb.choose_engine(cfg),
                   worker_count, dry_run=True)
        return {"made": 0, "failed": 0, "attempts": 0, "seconds": 0, "xlsx": xlsx}

    if feeder is None and total == 0:
        width, _ = terminal_size()
        print(row(width, [(" ",), ("●", T.MOSS), ("  nothing to run", T.BOLD, T.BONE),
                          ("  ·  every number is already recorded", T.DIM, T.MUTED)]))
        return {"made": 0, "failed": 0, "attempts": 0, "seconds": 0, "xlsx": xlsx}

    if feeder is not None:
        work = feeder
    else:
        work = queue.Queue()
        for number in pending:
            work.put(number)
        for _ in range(worker_count):
            work.put(None)

    stop = threading.Event()
    counters = {"made": 0, "failed": 0, "attempts": 0, "finished": 0, "started": 0}
    started = time.time()
    ensure_log_patch()

    done_before = len([record for record in state.values() if record_done(record)])
    resolved_engine = cb.choose_engine(cfg)
    dash = Dashboard(
        total=total, workers=worker_count, mode=mode_label, source=source_label,
        workbook=xlsx, engine=resolved_engine, state_done=done_before,
    )
    if resolved_engine == "blood":
        try:
            bl.ensure_server(max_sessions=max(16, worker_count))
        except Exception as exc:
            dash.note(f"blood server failed · {str(exc)[:90]}", "err")

    def worker(wid):
        _TLS.wid = wid
        _TLS.tag = f"w{wid} "
        lane = "fb%d" % ((wid - 1) % 6)
        while not stop.is_set():
            if _stop_requested():
                stop.set()
                return
            try:
                number = work.get(timeout=0.5)
            except queue.Empty:
                continue
            if number is None:
                return
            with _LOG_LOCK:
                counters["started"] += 1
                seq = counters["started"]
            dash.worker_start(wid, number, seq, total)
            succeeded = False
            last_status = "failed"
            attempt = 0
            for attempt in range(1, max(1, int(retries)) + 1):
                if (stop.is_set() or _stop_requested()) and attempt > 1:
                    stop.set()
                    break
                with _LOG_LOCK:
                    counters["attempts"] += 1
                    dash.sync(attempts=counters["attempts"])
                dash.worker_attempt(wid, attempt)
                first, last, sex, dob = cb.pick_identity()
                account_password = password or cb.random_password()
                dash.worker_identity(wid, f"{first} {last}")
                mailbox = cb.ManualMail(number)
                try:
                    uid, status, cookies = cb.register_account(
                        mailbox, account_password, first, last, sex, dob,
                        interactive=False, confirm_mode="landed",
                        engine=cfg.get("engine", "auto"), lane=lane,
                    )
                except Exception as exc:
                    uid, status, cookies = "", "failed", {}
                    dash.note(f"error · {type(exc).__name__}: {str(exc)[:80]}", "err")
                record = {
                    "number": number,
                    "uid": str(uid or ""),
                    "pass": account_password,
                    "status": status,
                    "ts": int(time.time()),
                }
                if account_saved(uid, status):
                    with _LOG_LOCK:
                        try:
                            status = cb.save_account(
                                mailbox, account_password, first, last, uid, status,
                                cookies, cfg)
                        except Exception as exc:
                            dash.note(f"save failed · {type(exc).__name__}: {str(exc)[:70]}", "err")
                        try:
                            save_state(state_path(), record)
                        except OSError as exc:
                            dash.note(f"state write failed · {str(exc)[:70]}", "err")
                        counters["made"] += 1
                        counters["finished"] += 1
                        dash.sync(made=counters["made"], finished=counters["finished"])
                    dash.worker_done(wid, True, str(uid) or str(status or "saved"))
                    succeeded = True
                    break
                with _LOG_LOCK:
                    try:
                        save_state(state_path(), record)
                    except OSError as exc:
                        dash.note(f"state write failed · {str(exc)[:70]}", "err")
                    counters["failed"] += 1
                    dash.sync(failed=counters["failed"])
                last_status = str(status or "failed")
                if attempt < retries and not stop.is_set():
                    wait = min(60, 15 * attempt)
                    dash.worker_backoff(wid, wait)
                    _sleep_stop(stop, wait)
            if not succeeded:
                with _LOG_LOCK:
                    counters["finished"] += 1
                    dash.sync(finished=counters["finished"])
                dash.worker_done(wid, False, "stopped" if (stop.is_set() or _stop_requested()) else last_status)
            if stop.is_set() or _stop_requested():
                stop.set()
                return
            if delay and delay > 0:
                _sleep_stop(stop, delay)

    threads = [threading.Thread(target=worker, args=(index,), daemon=True)
               for index in range(1, worker_count + 1)]
    dash.start()
    try:
        for thread in threads:
            thread.start()
        try:
            for thread in threads:
                while thread.is_alive():
                    if _stop_requested() and not stop.is_set():
                        stop.set()
                        dash.note("stopped · finishing open lanes", "warn")
                    thread.join(0.25)
        except KeyboardInterrupt:
            stop.set()
            dash.note("interrupted · finishing open lanes", "warn")
            for thread in threads:
                thread.join()
    finally:
        made, failed, attempts = counters["made"], counters["failed"], counters["attempts"]
        elapsed = max(1, int(time.time() - started))
        dash.sync(made=made, failed=failed, attempts=attempts,
                  finished=counters["finished"])
        dash.render(force=True)
        time.sleep(0.15)
        dash.stop()

    width, _ = terminal_size()
    rate = round(made / elapsed * 60, 1)
    print()
    print(row(width, [
        (" ",), ("● ", T.MOSS), (f"{made} made", T.BOLD, T.BONE),
        (f"   {failed} failed  ·  {attempts} attempts  ·  {elapsed}s  ·  {rate}/min",
         T.MUTED),
    ]))
    print(row(width, [("  records  ", T.DIM, T.MUTED), (short(xlsx, max(10, width - 16)), T.BONE)]))
    print()
    return {"made": made, "failed": failed, "attempts": attempts,
            "seconds": elapsed, "xlsx": xlsx}


# ------------------------------------------------------------------ views
def _brand_lines(width, tag="", subtitle=""):
    lines = [
        "",
        row(width, [("C H A N D", T.BOLD, T.CLAY), ("  /  ", T.RULE),
                    ("N U M B E R S", T.BOLD, T.BONE)],
            [(tag, T.BOLD, T.MUTED)] if tag else ()),
        rule_line(width),
    ]
    if subtitle:
        lines.append(row(width, [("  " + subtitle, T.DIM, T.MUTED)]))
    lines.append("")
    return lines


def menu_frame(prefs):
    width, height = terminal_size()
    state = load_state(state_path())
    done = sum(1 for record in state.values() if record_done(record))
    cfg = cb.load_config()
    xlsx = cb.asset_path(prefs.get("xlsx_path") or cfg.get("xlsx_path", "exports/accounts.xlsx"))
    numbers = prefs.get("numbers") or ""
    engine = cb.choose_engine(prefs)
    ready = cb.engine_ready(engine)
    engine_tile = engine
    if engine == "blood":
        ver = bl.version().replace("blood-browser", "").strip()
        engine_tile = f"blood {ver}".strip()
        engine_hint = "server ready" if ready else "blood missing"
    else:
        engine_hint = "ready" if ready else "driver missing"

    lines = _brand_lines(width, tag="CONSOLE", subtitle="phone signup · blood browser")
    if numbers and os.path.exists(numbers):
        listed = load_numbers(numbers)
        total = len(listed)
        pending = sum(1 for n in listed if not record_done(state.get(n)))
        number_tile = ("numbers", f"{pending} to run",
                       f"{total} in file · {os.path.basename(numbers)}",
                       (T.BOLD, T.MOSS if pending else T.BONE))
    else:
        number_tile = ("numbers", "no file", "pick one in settings", (T.BOLD, T.CLAY))
    tiles = [
        number_tile,
        ("workbook", f"{cb.xlsx_count(xlsx)} rows", os.path.basename(xlsx), (T.BOLD, T.BONE)),
        ("records", f"{done} done", STATE_NAME, (T.BOLD, T.BONE)),
        ("engine", engine_tile, engine_hint,
         (T.BOLD, T.MOSS if ready else T.CLAY)),
    ]
    lines.extend(tile_lines(width, tiles))
    lines.append("")
    lines.append(section_rule(width, "actions"))
    actions = [
        ("1", "START RUN", "create accounts from the list"),
        ("2", "MANUAL", "one account · name · password"),
        ("3", "RECORDS", "view the xlsx workbook"),
        ("4", "2FA CODE", "generate from a base32 secret"),
        ("5", "SETTINGS", "paths · retries · engine · workers · blood"),
    ]
    for key, label, hint in actions:
        lines.append(row(width, [
            (" " + key, T.BOLD, T.CLAY), ("   ", ()),
            (label.ljust(13), T.BOLD, T.BONE), (hint, T.DIM, T.MUTED),
        ]))
    lines.append(row(width, [
        (" 0", T.BOLD, T.MUTED), ("   ", ()),
        ("EXIT".ljust(13), T.MUTED),
    ]))
    lines.append(rule_line(width))
    return lines


def menu_view_xlsx(prefs):
    width, height = terminal_size()
    cfg = cb.load_config()
    target = cb.asset_path(prefs.get("xlsx_path") or cfg.get("xlsx_path", "exports/accounts.xlsx"))
    rows = cb.xlsx_read(target)
    data = rows[1:] if len(rows) > 1 else []
    lines = _brand_lines(width, tag="RECORDS", subtitle=f"{len(data)} records · {short(target, width - 24)}")
    if not data:
        lines.append(row(width, [("  no records yet", T.DIM, T.MUTED)]))
        screen(lines)
        return
    uid_w, pass_w, two_w = (18, 16, 8) if width >= 70 else (16, 13, 6)
    cookie_w = max(10, width - (uid_w + pass_w + two_w + 8))
    lines.append(row(width, [
        (" " + "UID".ljust(uid_w), T.BOLD, T.MUTED), ("  ", ()),
        ("PASSWORD".ljust(pass_w), T.BOLD, T.MUTED), ("  ", ()),
        ("2FA".ljust(two_w), T.BOLD, T.MUTED), ("  ", ()),
        ("COOKIE", T.BOLD, T.MUTED),
    ]))
    lines.append(rule_line(width))
    slots = max(3, height - len(lines) - 3)
    for row_data in data[-slots:]:
        cells = [str(value) for value in row_data] + [""] * 4
        uid, password, twofa, cookie = cells[:4]
        lines.append(row(width, [
            (" " + fit(uid, uid_w).ljust(uid_w), T.BONE), ("  ", ()),
            (fit(password, pass_w).ljust(pass_w), T.SAND), ("  ", ()),
            (fit(twofa or "—", two_w).ljust(two_w), T.MUTED), ("  ", ()),
            (fit(cookie, cookie_w), T.DIM, T.MUTED),
        ]))
    if len(data) > slots:
        lines.append(row(width, [(f"  … {len(data) - slots} earlier rows", T.DIM, T.MUTED)]))
    screen(lines)


def menu_settings(prefs):
    width, _ = terminal_size()
    while True:
        engine = cb.choose_engine(prefs)
        auto = auto_workers()
        values = [
            ("numbers file", short(prefs.get("numbers") or "not set", width - 22)),
            ("xlsx path", short(prefs.get("xlsx_path") or "(config default)", width - 22)),
            ("engine", f"{prefs.get('engine') or 'auto'}  →  {engine}"),
            ("retries", str(prefs.get("retries", 1))),
            ("delay", f"{prefs.get('delay')}s" if prefs.get("delay") else "none · full speed"),
            ("workers", str(prefs.get("workers") or f"auto ({auto})")),
            ("2fa", "on" if prefs.get("twofa") else "off"),
            ("browser", "visible" if prefs.get("show") else "headless"),
        ]
        if engine == "blood":
            values.append(("blood server", bl.describe()))
        lines = _brand_lines(width, tag="SETTINGS", subtitle="workspace")
        for key, value in values:
            lines.append(row(width, [
                ("  " + key.upper().ljust(13), T.BOLD, T.MUTED), (value, T.BONE),
            ]))
        lines.append("")
        lines.append(section_rule(width, "edit"))
        actions = [
            ("1", "numbers file", "path to the phone list"),
            ("2", "xlsx path", "workbook output"),
            ("3", "retries", "attempts per number"),
            ("4", "delay", "pause between accounts"),
            ("5", "engine", "blood / auto / chrome / firefox"),
            ("6", "2fa", "generate a secret per account"),
            ("7", "browser", "visible or headless"),
            ("8", "workers", "parallel browsers (0 = auto)"),
            ("9", "blood server", "restart the shared Blood server"),
        ]
        for key, label, hint in actions:
            lines.append(row(width, [
                (" " + key, T.BOLD, T.CLAY), ("   ", ()),
                (label.ljust(13), T.BONE), (hint, T.DIM, T.MUTED),
            ]))
        lines.append(row(width, [(" 0", T.BOLD, T.MUTED), ("   ", ()), ("BACK", T.MUTED)]))
        lines.append(rule_line(width))
        screen(lines)
        pick = prompt("choose")
        if pick is None:
            save_prefs(prefs)
            return
        if pick == "1":
            prefs["numbers"] = prompt("numbers file", prefs.get("numbers") or "") or ""
        elif pick == "2":
            prefs["xlsx_path"] = prompt("xlsx path", prefs.get("xlsx_path") or "") or ""
        elif pick == "3":
            prefs["retries"] = prompt_int("retries per number", int(prefs.get("retries", 1)), 1, 6)
        elif pick == "4":
            prefs["delay"] = prompt_int("delay seconds (0 = none)", int(prefs.get("delay", 0)), 0, 600)
        elif pick == "5":
            order = ["blood", "auto", "chrome", "firefox"]
            current = str(prefs.get("engine") or "auto")
            prefs["engine"] = order[(order.index(current) + 1) % len(order)] if current in order else "blood"
        elif pick == "6":
            prefs["twofa"] = not bool(prefs.get("twofa"))
        elif pick == "7":
            prefs["show"] = not bool(prefs.get("show"))
        elif pick == "8":
            prefs["workers"] = prompt_int("parallel workers (0 = auto)", int(prefs.get("workers", 0)), 0, 12)
        elif pick == "9":
            try:
                bl.restart_server()
                print(f"  {S('blood server restarted', T.MOSS)}")
            except Exception as exc:
                print(f"  {S('restart failed', T.RED)} {exc}")
            press_enter()
        elif pick in ("0", "q", ""):
            save_prefs(prefs)
            return
        save_prefs(prefs)


def menu_totp(prefs):
    width, _ = terminal_size()
    lines = _brand_lines(width, tag="2FA", subtitle="time-based one-time code")
    screen(lines)
    secret = prompt("base32 secret")
    if not secret:
        return
    if not cb.is_secret(secret):
        print(f"  {S('not a valid base32 secret', T.RED)}")
        return
    info = cb.totp_info(secret)
    lines = _brand_lines(width, tag="2FA", subtitle="time-based one-time code")
    remaining = int(info.get("remaining", 0))
    period = max(1, int(info.get("period", 30)))
    filled = int(round(12 * remaining / period))
    lines.extend(tile_lines(width, [
        ("code", str(info.get("code", "")), "current", (T.BOLD, T.MOSS)),
        ("remaining", f"{remaining}s", f"{period}s period", (T.BOLD, T.BONE)),
        ("secret", str(secret)[:20], "base32", (T.BOLD, T.SAND)),
    ]))
    lines.append("")
    lines.append("  " + S("█" * filled, T.MOSS) + S("░" * (12 - filled), T.RULE))
    lines.append(rule_line(width))
    screen(lines)


def next_pending(prefs):
    numbers_file = prefs.get("numbers") or ""
    if not numbers_file or not os.path.exists(numbers_file):
        return ""
    state = load_state(state_path())
    for number in load_numbers(numbers_file):
        if not record_done(state.get(number)):
            return number
    return ""


def manual_account(prefs, number=None, first=None, last=None, password=None):
    ensure_log_patch()
    width, _ = terminal_size()
    screen(_brand_lines(width, tag="MANUAL", subtitle="single account"))
    number = number if number is not None else prompt("number", next_pending(prefs))
    if not number:
        print(f"  {S('no number given', T.RED)}")
        return "", "failed"
    digits = "".join(ch for ch in number if ch.isdigit())
    if len(digits) < 7:
        print(f"  {S('not a valid number', T.RED)}")
        return "", "failed"
    number = "+" + digits
    default_first, default_last, sex, dob = cb.pick_identity()
    first = first if first is not None else prompt("first name", default_first)
    last = last if last is not None else prompt("last name", default_last)
    password = password if password is not None else prompt("password", cb.random_password())
    if not first:
        first = default_first
    if not last:
        last = default_last
    if not password:
        password = cb.random_password()

    cfg = cb.load_config()
    cfg["xlsx"] = True
    cfg["confirm_mode"] = "landed"
    cfg["show"] = bool(prefs.get("show"))
    cfg["engine"] = prefs.get("engine", "auto")
    cfg["twofa_enroll"] = bool(prefs.get("twofa"))
    if prefs.get("xlsx_path"):
        cfg["xlsx_path"] = prefs["xlsx_path"]
    cb.apply_runtime(cfg)
    xlsx = cb.asset_path(cfg.get("xlsx_path", "exports/accounts.xlsx"))
    dash = Dashboard(total=1, workers=1, mode="manual", source=number,
                     workbook=xlsx, engine=cb.choose_engine(cfg))
    dash.start()
    try:
        dash.worker_start(1, number, 1, 1)
        dash.worker_identity(1, f"{first} {last}")
        mailbox = cb.ManualMail(number)
        try:
            uid, status, cookies = cb.register_account(
                mailbox, password, first, last, sex, dob,
                interactive=False, confirm_mode="landed",
                engine=cfg.get("engine", "auto"), lane="fb0",
            )
        except Exception as exc:
            uid, status, cookies = "", "failed", {}
            dash.note(f"error · {type(exc).__name__}: {str(exc)[:80]}", "err")
        try:
            save_state(state_path(), {
                "number": number, "uid": str(uid or ""), "pass": password,
                "status": status, "ts": int(time.time()),
            })
        except OSError as exc:
            dash.note(f"state write failed · {str(exc)[:70]}", "err")
        saved = account_saved(uid, status)
        if saved:
            try:
                status = cb.save_account(
                    mailbox, password, first, last, uid, status, cookies, cfg)
            except Exception as exc:
                dash.note(f"save failed · {type(exc).__name__}: {str(exc)[:70]}", "err")
            dash.worker_done(1, True, str(uid) or str(status or "saved"))
        else:
            dash.worker_done(1, False, status or "failed")
        dash.render(force=True)
        time.sleep(0.15)
    finally:
        dash.stop()
    if saved:
        label = f"uid {uid}" if uid else "saved at otp"
        print(row(width, [(" ",), ("● ", T.MOSS), (f"{number}  ", T.BONE),
                          (label, T.BOLD, T.BONE)]))
    else:
        print(row(width, [(" ",), ("● ", T.RED), (f"{number}  ", T.BONE),
                          ("no account landed", T.MUTED)]))
    print()
    return uid, status


# ------------------------------------------------------------------ menu
def menu():
    prefs = load_prefs()
    ensure_log_patch()
    while True:
        screen(menu_frame(prefs))
        pick = prompt("select")
        if pick is None:
            return
        if pick == "1":
            width, _ = terminal_size()
            clear_screen()
            screen(_brand_lines(width, tag="RUN", subtitle="choose a number source"))
            mode = prompt("mode · 1 auto number (vexnum)  2 numbers file", "2")
            worker_count = max(1, int(prefs.get("workers") or 0) or auto_workers())
            if mode == "1":
                limit = prompt_int("how many accounts", 2, 1, 500)
                password = ask_password()
                feed, stop = number_feeder(limit, workers=worker_count, prefs=prefs)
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
                press_enter()
                continue
            path = prefs.get("numbers") or ""
            if not path or not os.path.exists(path):
                path = prompt("numbers file", path)
            if not path or not os.path.exists(path):
                print(f"  {S('file not found', T.RED)} {path}")
                press_enter()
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
            press_enter()
        elif pick == "2":
            manual_account(prefs)
            press_enter()
        elif pick == "3":
            menu_view_xlsx(prefs)
            press_enter()
        elif pick == "4":
            menu_totp(prefs)
            press_enter()
        elif pick == "5":
            menu_settings(prefs)
        elif pick in ("0", "q", "quit", "exit"):
            print(f"  {S('bye.', T.MUTED)}")
            return


# ------------------------------------------------------------------ cli
def cli():
    parser = argparse.ArgumentParser(
        description="create facebook accounts one by one from a phone-number file · Blood Browser edition")
    parser.add_argument("numbers", nargs="?", help="path to a file with one phone number per line")
    parser.add_argument("--password", default="", help="shared password (asked if omitted)")
    parser.add_argument("--xlsx-path", default="", help="workbook path override")
    parser.add_argument("--engine", choices=["blood", "auto", "chrome", "firefox"], default="blood")
    parser.add_argument("--blood-port", type=int, default=0, help="fixed Blood WebDriver port (0 = auto/4444)")
    parser.add_argument("--blood-block", default="", help="Blood --block-request rules, ';' separated")
    parser.add_argument("--proxy", default="", help="http/socks proxy for the browser, host:port")
    parser.add_argument("--proxy-file", default="", help="file of scheme://host:port proxies, rotated")
    parser.add_argument("--2fa", dest="twofa", action="store_true", help="generate a 2fa secret per account")
    parser.add_argument("--limit", type=int, default=0, help="stop after N accounts (0 = all)")
    parser.add_argument("--start", type=int, default=1, help="1-based index in the file to begin at")
    parser.add_argument("--retries", type=int, default=1, help="attempts per number (1 = no retry)")
    parser.add_argument("--workers", type=int, default=0, help="parallel browsers (0 = auto from ram/cpu)")
    parser.add_argument("--delay", type=float, default=0, help="pause between accounts in seconds (default none)")
    parser.add_argument("--redo", action="store_true", help="redo numbers already recorded as done")
    parser.add_argument("--show", action="store_true", help="show the browser window")
    parser.add_argument("--dry-run", action="store_true", help="parse the file and print the plan only")
    args = parser.parse_args()
    if not args.numbers:
        parser.error("numbers file required (run with no arguments for the menu)")
    if args.blood_port:
        os.environ["CHAND_BLOOD_PORT"] = str(args.blood_port)
    if args.blood_block:
        os.environ["CHAND_BLOOD_BLOCK"] = args.blood_block

    if args.proxy:
        cb.PROXY = args.proxy.strip()
    if args.proxy_file:
        with open(args.proxy_file, "r", encoding="utf-8") as handle:
            cb.PROXY_POOL.extend(line.strip() for line in handle
                                 if line.strip() and not line.startswith("#"))

    password = args.password or ("" if args.dry_run else ask_password())
    ensure_log_patch()
    run_numbers(
        args.numbers, password,
        xlsx_path=args.xlsx_path,
        engine=args.engine or "blood",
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
            print(f"\n  {S('bye.', T.MUTED)}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
