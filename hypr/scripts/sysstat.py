#!/usr/bin/env python3
"""sysstat.py — lấy số liệu máy cho biểu đồ ở tab Thống kê của Kafka Hub (hub_stats.py).

  sysstat.py daemon                         tự chạy trong hyprland.start (1 bản, flock), mỗi 5s đọc /proc,/sys
                                            (không gọi lệnh ngoài): cpu %, ram % đã dùng, temp °C, down/up B/s, bat %
  sysstat.py --history 15m|1h|24h [--json]  in lịch sử (15m/1h = mẫu 5s, 24h = trung bình từng phút)
  sysstat.py --once | --selftest
Dữ liệu: $XDG_RUNTIME_DIR/kafka-sysstat.json = {"v": 1, "interval": 5, "fine": [≤720 điểm], "coarse": [≤1440 điểm]}
(tmpfs: mất khi khởi động lại máy; daemon chạy lại trong phiên thì đọc tiếp file cũ).
"""

import argparse
import fcntl
import json
import os
import signal
import tempfile
import time


INTERVAL = 5
FINE_LIMIT = 720
COARSE_LIMIT = 1440
FIELDS = ("cpu", "ram", "temp", "down", "up", "bat")


def _read(path):
    try:
        with open(path, encoding="utf-8") as file:
            return file.read().strip()
    except OSError:
        return ""


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def average_points(points, timestamp=None):
    """Trung bình các trường số, bỏ qua None; thời điểm lấy từ caller."""
    if not points:
        return None
    result = {"t": int(timestamp if timestamp is not None else points[-1]["t"])}
    for field in FIELDS:
        values = [_number(point.get(field)) for point in points]
        values = [value for value in values if value is not None]
        if not values:
            result[field] = None
        elif field in ("down", "up"):
            result[field] = int(round(sum(values) / len(values)))
        else:
            result[field] = round(sum(values) / len(values), 1)
    return result


class Sampler:
    """Bộ đọc số liệu; proc_root và sys_root cho phép dùng cây giả khi test."""

    def __init__(self, proc_root="/proc", sys_root="/sys"):
        self.proc = proc_root
        self.sys = sys_root
        self._cpu_previous = None
        self._net_previous = None

    def _proc(self, relative):
        return _read(os.path.join(self.proc, relative))

    def _sys(self, relative):
        return _read(os.path.join(self.sys, relative))

    def _cpu(self):
        line = self._proc("stat").splitlines()
        if not line:
            return 0.0
        fields = line[0].split()
        if len(fields) < 5 or fields[0] != "cpu":
            return 0.0
        try:
            values = [int(value) for value in fields[1:]]
        except ValueError:
            return 0.0
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values)
        previous = self._cpu_previous
        self._cpu_previous = (idle, total)
        if previous is None or total <= previous[1]:
            return 0.0
        used = 100 * (1 - (idle - previous[0]) / (total - previous[1]))
        return round(max(0.0, min(100.0, used)), 1)

    def _ram(self):
        values = {}
        for line in self._proc("meminfo").splitlines():
            key, separator, value = line.partition(":")
            if separator:
                parts = value.split()
                if parts:
                    try:
                        values[key] = int(parts[0])
                    except ValueError:
                        pass
        total = values.get("MemTotal", 0)
        available = values.get("MemAvailable", values.get("MemFree", 0))
        return round(max(0.0, min(100.0, 100 * (1 - available / total))), 1) if total else 0.0

    def _temperature(self):
        base = os.path.join(self.sys, "class", "hwmon")
        try:
            hwmons = sorted(os.listdir(base))
        except OSError:
            return None
        wanted = {"coretemp", "k10temp", "zenpower", "acpitz"}
        readings = []
        preferred = []
        for hwmon in hwmons:
            directory = os.path.join(base, hwmon)
            if _read(os.path.join(directory, "name")).lower() not in wanted:
                continue
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                continue
            for name in names:
                if not (name.startswith("temp") and name.endswith("_input")):
                    continue
                value = _number(_read(os.path.join(directory, name)))
                if value is None:
                    continue
                value /= 1000
                readings.append(value)
                label = _read(os.path.join(directory, name[:-6] + "_label")).lower()
                if name == "temp1_input" or label == "package":
                    preferred.append(value)
        if preferred:
            return round(max(preferred), 1)
        return round(max(readings), 1) if readings else None

    def _network(self, now):
        receive = transmit = 0
        for line in self._proc("net/dev").splitlines()[2:]:
            name, separator, rest = line.partition(":")
            fields = rest.split()
            if not separator or name.strip() == "lo" or len(fields) < 9:
                continue
            try:
                receive += int(fields[0])
                transmit += int(fields[8])
            except ValueError:
                continue
        previous = self._net_previous
        self._net_previous = (now, receive, transmit)
        if previous is None or now <= previous[0]:
            return 0, 0
        elapsed = now - previous[0]
        return max(0, int((receive - previous[1]) / elapsed)), max(0, int((transmit - previous[2]) / elapsed))

    def _battery(self):
        base = os.path.join(self.sys, "class", "power_supply")
        try:
            names = sorted(os.listdir(base))
        except OSError:
            return None
        for name in names:
            directory = os.path.join(base, name)
            if _read(os.path.join(directory, "type")).lower() != "battery":
                continue
            value = _number(_read(os.path.join(directory, "capacity")))
            if value is not None:
                return round(max(0.0, min(100.0, value)), 1)
        return None

    def sample(self, timestamp=None, clock=None):
        """Đọc một mẫu; clock cho phép selftest điều khiển delta mạng."""
        timestamp = int(time.time() if timestamp is None else timestamp)
        now = time.monotonic() if clock is None else clock
        down, up = self._network(now)
        return {
            "t": timestamp,
            "cpu": self._cpu(),
            "ram": self._ram(),
            "temp": self._temperature(),
            "down": down,
            "up": up,
            "bat": self._battery(),
        }


class History:
    """Lịch sử fine/coarse và các phép cắt thuần."""

    def __init__(self, fine=None, coarse=None):
        self.fine = list(fine or [])
        self.coarse = list(coarse or [])
        self.fine = self.fine[-FINE_LIMIT:]
        self.coarse = self.coarse[-COARSE_LIMIT:]

    def _refresh_minute(self, minute):
        self.coarse = [point for point in self.coarse if point.get("t") != minute]
        points = [point for point in self.fine if int(point.get("t", 0)) // 60 * 60 == minute]
        average = average_points(points, minute)
        if average:
            self.coarse.append(average)
        self.coarse.sort(key=lambda point: point.get("t", 0))
        self.coarse = self.coarse[-COARSE_LIMIT:]

    def add(self, point):
        normalized = {"t": int(point["t"])}
        for field in FIELDS:
            value = point.get(field)
            normalized[field] = int(value) if field in ("down", "up") and value is not None else value
        self.fine.append(normalized)
        self.fine.sort(key=lambda item: item["t"])
        self.fine = self.fine[-FINE_LIMIT:]
        self._refresh_minute(normalized["t"] // 60 * 60)

    def to_json(self):
        return {"v": 1, "interval": INTERVAL, "fine": self.fine, "coarse": self.coarse}

    @classmethod
    def from_json(cls, value):
        if not isinstance(value, dict) or value.get("v") != 1:
            return cls()
        return cls(value.get("fine", []), value.get("coarse", []))

    def range(self, name, now=None):
        durations = {
            "15m": (900, self.fine),
            "1h": (3600, self.fine),
            "24h": (86400, self.coarse),
        }
        duration, points = durations[name]
        now = int(time.time() if now is None else now)
        return [point for point in points if now - duration <= point.get("t", 0) <= now]


def state_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return runtime, os.path.join(runtime, "kafka-sysstat.json")


def load_history(path):
    try:
        with open(path, encoding="utf-8") as file:
            return History.from_json(json.load(file))
    except (OSError, ValueError, TypeError):
        return History()


def save_history(history, path):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".kafka-sysstat.", dir=directory, text=True)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(history.to_json(), file, ensure_ascii=False, separators=(",", ":"))
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _point_text(point):
    stamp = time.localtime(point["t"])
    clock = time.strftime("%H:%M", stamp)
    values = ["--" if point.get(key) is None else f"{point[key]:.1f}" for key in ("cpu", "ram", "temp")]
    rates = ["--" if point.get(key) is None else str(point[key]) for key in ("down", "up")]
    return f"{clock}  {values[0]:>5} {values[1]:>5} {values[2]:>5}  {rates[0]:>8} {rates[1]:>8}"


def history_command(name, as_json):
    _, path = state_path()
    history = load_history(path)
    points = history.range(name)
    interval = INTERVAL if name != "24h" else 60
    if as_json:
        print(
            json.dumps(
                {"range": name, "interval": interval, "points": points},
                ensure_ascii=False,
            )
        )
        return
    print("giờ:phút    cpu   ram  temp        ↓        ↑")
    print("\n".join(_point_text(point) for point in points))


def once():
    sampler = Sampler()
    sampler.sample()
    time.sleep(0.5)
    print(json.dumps(sampler.sample(), ensure_ascii=False))


def daemon():
    runtime, path = state_path()
    os.makedirs(runtime, exist_ok=True)
    lock_path = os.path.join(runtime, "kafka-sysstat.lock")
    with open(lock_path, "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        history = load_history(path)
        now = int(time.time())
        history.fine = [point for point in history.fine if point.get("t", 0) >= now - 3600]
        history.coarse = [point for point in history.coarse if point.get("t", 0) >= now - 86400]
        sampler = Sampler()
        stopping = False

        def stop(*_):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        deadline = time.monotonic()
        while not stopping:
            point = sampler.sample()
            history.add(point)
            save_history(history, path)
            deadline += INTERVAL
            if deadline < time.monotonic():
                deadline = time.monotonic()
            time.sleep(max(0, deadline - time.monotonic()))
        history.add(sampler.sample())
        save_history(history, path)
    return 0


def selftest():
    with tempfile.TemporaryDirectory() as root:
        proc = os.path.join(root, "proc")
        sys_root = os.path.join(root, "sys")
        for directory in (
            proc,
            sys_root,
            os.path.join(sys_root, "class", "hwmon", "hwmon0"),
            os.path.join(sys_root, "class", "power_supply", "BAT0"),
        ):
            os.makedirs(directory, exist_ok=True)

        def put(relative, text):
            path = os.path.join(root, relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as file:
                file.write(text)

        put("proc/stat", "cpu  100 0 100 800 0 0 0 0 0 0\n")
        put("proc/meminfo", "MemTotal: 1000 kB\nMemAvailable: 250 kB\n")
        put(
            "proc/net/dev",
            "Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\neth0: 1000 0 0 0 0 0 0 0 2000 0 0 0 0 0 0 0 0\nlo: 99 0 0 0 0 0 0 0 99 0 0 0 0 0 0 0 0\n",
        )
        put("sys/class/hwmon/hwmon0/name", "coretemp\n")
        put("sys/class/hwmon/hwmon0/temp1_input", "42000\n")
        put("sys/class/power_supply/BAT0/type", "Battery\n")
        put("sys/class/power_supply/BAT0/capacity", "77\n")
        sampler = Sampler(proc, sys_root)
        first = sampler.sample(100, clock=0)
        put("proc/stat", "cpu  125 0 125 850 0 0 0 0 0 0\n")
        put(
            "proc/net/dev",
            "Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\neth0: 3000 0 0 0 0 0 0 0 6000 0 0 0 0 0 0 0 0\n",
        )
        second = sampler.sample(105, clock=5)
        assert first["cpu"] == 0 and second["cpu"] == 50.0
        assert second["ram"] == 75.0 and second["temp"] == 42.0
        assert second["down"] == 400 and second["up"] == 800
        history = History()
        for index in range(1500):
            history.add(
                {
                    "t": index * 5,
                    "cpu": 10,
                    "ram": 20,
                    "temp": None,
                    "down": index,
                    "up": 2,
                    "bat": None,
                }
            )
        assert len(history.fine) == 720 and len(history.coarse) == 125
        assert len(history.range("15m", 7495)) == 181
        assert len(history.range("1h", 7495)) == 720
        assert len(history.range("24h", 7495)) == 125
        assert (
            average_points(
                [
                    {
                        "t": 0,
                        "cpu": None,
                        "ram": 4,
                        "temp": None,
                        "down": 1,
                        "up": None,
                        "bat": None,
                    }
                ]
            )["ram"]
            == 4.0
        )
        path = os.path.join(root, "runtime", "kafka-sysstat.json")
        save_history(history, path)
        assert len(load_history(path).fine) == 720
    print("sysstat.py selftest OK")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", nargs="?", choices=("daemon",))
    parser.add_argument("--history", choices=("15m", "1h", "24h"))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if args.once:
        once()
        return 0
    if args.history:
        history_command(args.history, args.json)
        return 0
    return daemon()


if __name__ == "__main__":
    raise SystemExit(main())
