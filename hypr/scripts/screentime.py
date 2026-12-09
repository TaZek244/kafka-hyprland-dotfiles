#!/usr/bin/env python3
"""screentime.py — đếm thời gian dùng theo app (class cửa sổ đang focus) mỗi ngày (ý tưởng "screen time" của Noctalia).

  screentime.py daemon                       tự chạy trong hyprland.start (1 bản, flock), nghe .socket2.sock
  screentime.py --report [--date D] [--json] [--top N]    (Kafka Hub › Home đọc --json)
  screentime.py --selftest
Dữ liệu: ${XDG_STATE_HOME:-~/.local/state}/kafka/screentime/YYYY-MM-DD.json (giữ 30 ngày), ghi mỗi 60s.
Không đếm lúc màn hình khoá (hyprlock) hoặc không có cửa sổ nào được focus.
"""

import argparse
import datetime as dt
import fcntl
import json
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time


def date_of(timestamp):
    return dt.datetime.fromtimestamp(timestamp).date().isoformat()


class Accumulator:
    """Bộ tích lũy thuần: mọi thời điểm đều do caller truyền vào."""

    def __init__(self, start=0, cls=""):
        self.current = cls
        self.started = start
        self.paused = False
        self.totals = {}

    def _add(self, target, cls, begin, end):
        if not cls or end <= begin:
            return
        while begin < end:
            tomorrow = dt.datetime.combine(dt.date.fromtimestamp(begin) + dt.timedelta(days=1), dt.time()).timestamp()
            stop = min(end, tomorrow)
            day = date_of(begin)
            entry = target.setdefault(day, {})
            entry[cls] = entry.get(cls, 0) + stop - begin
            begin = stop

    def feed(self, cls, timestamp):
        if not self.paused:
            self._add(self.totals, self.current, self.started, timestamp)
        # class rỗng (workspace trống) tự không được cộng (_add bỏ qua); "paused" chỉ dành cho khoá màn hình
        self.current, self.started = cls, timestamp

    def pause(self, timestamp):
        if not self.paused:
            self._add(self.totals, self.current, self.started, timestamp)
            self.paused = True
            self.started = timestamp

    def resume(self, timestamp):
        self.started = timestamp
        self.paused = False

    def flush(self, timestamp):
        snapshot = {day: dict(apps) for day, apps in self.totals.items()}
        if not self.paused:
            self._add(snapshot, self.current, self.started, timestamp)
        return {day: {cls: int(seconds) for cls, seconds in apps.items()} for day, apps in snapshot.items()}


def state_root():
    return os.path.expanduser(os.environ.get("XDG_STATE_HOME", "~/.local/state"))


def path_for(day, root=None):
    base = root or state_root()
    return os.path.join(base, "kafka", "screentime", f"{day}.json")


def read_day(day, root=None):
    try:
        with open(path_for(day, root), encoding="utf-8") as file:
            value = json.load(file)
        return {"date": day, "total": int(value.get("total", 0)), "apps": value.get("apps", {})}
    except (OSError, ValueError, TypeError):
        return {"date": day, "total": 0, "apps": {}}


def write_days(days, root=None):
    directory = os.path.dirname(path_for("2000-01-01", root))
    os.makedirs(directory, exist_ok=True)
    for day, apps in days.items():
        data = {"date": day, "total": int(sum(apps.values())), "apps": {k: int(v) for k, v in apps.items()}}
        fd, temporary = tempfile.mkstemp(prefix=f".{day}.", dir=directory, text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(data, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path_for(day, root))
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise


def prune_old(root=None, today=None):
    """Giữ lại dữ liệu của 30 ngày gần nhất."""
    today = dt.date.fromisoformat(today or dt.date.today().isoformat())
    directory = os.path.dirname(path_for("2000-01-01", root))
    try:
        names = os.listdir(directory)
    except OSError:
        return
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            file_day = dt.date.fromisoformat(name[:-5])
        except ValueError:
            continue
        if (today - file_day).days >= 30:
            try:
                os.unlink(os.path.join(directory, name))
            except OSError:
                pass


def format_duration(seconds):
    minutes = int(seconds) // 60
    hours, minutes = divmod(minutes, 60)
    return f"{hours} giờ {minutes} phút" if hours else f"{minutes} phút"


def report(day, as_json=False, top=5, root=None):
    value = read_day(day, root)
    apps = sorted(value["apps"].items(), key=lambda item: (-item[1], item[0]))[:top]
    if as_json:
        return json.dumps({"date": day, "total": value["total"], "apps": [[k, v] for k, v in apps]}, ensure_ascii=False)
    lines = [f"Hôm nay: {format_duration(value['total'])}"]
    lines.extend(f"  {name}  {int(seconds) // 60 // 60}:{int(seconds) // 60 % 60:02d}" for name, seconds in apps)
    return "\n".join(lines)


def locked():
    try:
        return (
            subprocess.run(["pgrep", "-x", "hyprlock"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
            == 0
        )
    except OSError:
        return False


def active_class():
    try:
        result = subprocess.run(["hyprctl", "activewindow", "-j"], capture_output=True, text=True, timeout=3)
        return json.loads(result.stdout).get("class", "")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def daemon():
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not signature:
        return 1
    runtime = os.environ.get("XDG_RUNTIME_DIR", "/run/user/" + str(os.getuid()))
    lock_path = os.path.join(runtime, "kafka-screentime.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        current_time = time.time()
        current_day = date_of(current_time)
        old = read_day(current_day)
        accumulator = Accumulator(current_time, active_class())
        accumulator.totals[current_day] = dict(old["apps"])
        stopping = False

        def stop(*_):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        last_lock_check = 0
        last_flush = current_time
        while not stopping:
            now = time.time()
            if now - last_lock_check >= 15:
                if locked():
                    accumulator.pause(now)
                elif accumulator.paused:
                    accumulator.resume(now)
                last_lock_check = now
            try:
                socket_path = os.path.join(runtime, "hypr", signature, ".socket2.sock")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.connect(socket_path)
                    sock.setblocking(False)
                    pending = b""
                    while not stopping:
                        ready, _, _ = select.select([sock], [], [], 1)
                        if not ready:
                            now = time.time()
                            if now - last_lock_check >= 15:
                                last_lock_check = now
                                if locked():
                                    accumulator.pause(now)
                                elif accumulator.paused:
                                    accumulator.resume(now)
                            if now - last_flush >= 60:
                                write_days(accumulator.flush(now))
                                prune_old()
                                last_flush = now
                            continue
                        data = sock.recv(4096)
                        if not data:
                            break
                        pending += data
                        lines = pending.split(b"\n")
                        pending = lines.pop()
                        for raw_line in lines:
                            line = raw_line.decode("utf-8", errors="replace")
                            if stopping:
                                break
                            if line.startswith("activewindow>>"):  # lúc khoá vẫn ghi nhớ cửa sổ, chỉ không cộng giờ
                                cls = line.partition(">>")[2].split(",", 1)[0]
                                accumulator.feed(cls, time.time())
                            if time.time() - last_lock_check >= 15:
                                last_lock_check = time.time()
                                if locked():
                                    accumulator.pause(last_lock_check)
                                elif accumulator.paused:
                                    accumulator.resume(last_lock_check)
                            if time.time() - last_flush >= 60:
                                write_days(accumulator.flush(time.time()))
                                prune_old()
                                last_flush = time.time()
            except OSError:
                time.sleep(1)
            if time.time() - last_flush >= 60 or stopping:
                write_days(accumulator.flush(time.time()))
                prune_old()
                last_flush = time.time()
        write_days(accumulator.flush(time.time()))
    return 0


def selftest():
    start = dt.datetime(2024, 1, 1, 23, 58).timestamp()
    accumulator = Accumulator(start, "kitty")
    accumulator.feed("firefox", start + 3 * 60)
    accumulator.pause(start + 4 * 60)
    accumulator.resume(start + 5 * 60)
    accumulator.feed("", start + 6 * 60)
    data = accumulator.flush(start + 7 * 60)
    assert data["2024-01-01"]["kitty"] == 120 and data["2024-01-02"]["firefox"] == 120
    assert "Hôm nay: 0 phút" in report("1970-01-03", root="/tmp/does-not-exist")
    # workspace trống rồi focus lại cửa sổ: phải đếm tiếp (lỗi cũ: cờ paused kẹt)
    b = Accumulator(start, "kitty")
    b.feed("", start + 10)
    b.feed("code", start + 20)
    got = b.flush(start + 50)["2024-01-01"]
    assert got == {"kitty": 10, "code": 30}, got
    b.pause(start + 50)
    b.feed("kitty", start + 60)  # đổi cửa sổ lúc khoá: không cộng
    b.resume(start + 70)
    got = b.flush(start + 80)["2024-01-01"]
    assert got == {"kitty": 20, "code": 30}, got
    with tempfile.TemporaryDirectory() as root:
        write_days(data, root)
        loaded = read_day("2024-01-01", root)
        assert loaded["apps"]["kitty"] == 120
    print("screentime.py selftest OK")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", nargs="?", choices=["daemon"], help="daemon = chạy nền (mặc định)")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--date", default=dt.date.today().isoformat())
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if args.report:
        print(report(args.date, args.json, max(0, args.top)))
        return 0
    return daemon()


if __name__ == "__main__":
    sys.exit(main())
