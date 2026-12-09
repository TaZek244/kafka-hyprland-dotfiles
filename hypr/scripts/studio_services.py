#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Trang Dịch vụ của Kafka Studio: đọc tiến trình và điều khiển daemon an toàn."""

from __future__ import annotations
import palette

import os
import re
import signal
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gtk, Pango


TITLE = "Dịch vụ"
ICON = "\U000f0493"
GROUP = "Hệ thống"
DESC = "Các tiến trình nền của Kafka: trạng thái, khởi động lại, xem log"
REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "hypr" / "scripts"
HOOK_LOG = Path.home() / ".local/state/kafka/hooks.log"


@dataclass(frozen=True)
class Service:
    key: str
    name: str
    desc: str
    pattern: str
    command: tuple[str, ...]
    stoppable: bool = True
    log: Path | None = None
    essential: bool = False
    systemd: str | None = None


def _script(name: str, *args: str) -> tuple[str, ...]:
    return (str(SCRIPTS / name), *args)


SERVICES = [
    Service(
        "ime-guard",
        "IME Guard",
        "Giữ fcitx5 đúng môi trường Wayland",
        r"ime-guard\.sh daemon",
        _script("ime-guard.sh", "daemon"),
        essential=True,
    ),
    Service(
        "sni-tray", "SNI Tray", "Khay hệ thống của Kafka", r"sni-tray\.py daemon", _script("sni-tray.py", "daemon")
    ),
    Service(
        "bar-watch",
        "Bar Watch",
        "Theo dõi sự kiện cho Waybar",
        r"bar-watch\.sh daemon",
        _script("bar-watch.sh", "daemon"),
    ),
    Service(
        "waybar",
        "Waybar",
        "Thanh trạng thái và dock",
        r"(?:^|/)waybar(?:\s|$)",
        ("waybar",),
        log=Path.home() / ".local/state/kafka/waybar.log",
        essential=True,
    ),
    Service("hud", "HUD", "Chỉ số và thẻ nhân vật", r"hud\.py daemon", _script("hud.py", "daemon")),
    Service("dunst", "Dunst", "Thông báo hệ thống", r"(?:^|/)dunst(?:\s|$)", ("dunst",)),
    Service(
        "alert-watch",
        "Alert Watch",
        "Cảnh báo pin, mạng và thiết bị",
        r"alert-watch\.py daemon",
        _script("alert-watch.py", "daemon"),
    ),
    Service("hypridle", "Hypridle", "Khóa và ngủ khi không dùng", r"(?:^|/)hypridle(?:\s|$)", ("hypridle",)),
    Service("hyprshell", "Hyprshell", "Chuyển cửa sổ kiểu tổng quan", r"hyprshell run", ("hyprshell", "run")),
    Service(
        "walker",
        "Walker",
        "Trình mở ứng dụng",
        r"(?:^|/)walker(?:\s|$).*gapplication-service",
        _script("walker-service.sh"),
    ),
    Service(
        "elephant",
        "Elephant",
        "Nguồn dữ liệu cho Walker",
        r"(?:^|/)elephant(?:\s|$)",
        ("elephant",),
        stoppable=False,
        systemd="elephant.service",
    ),
    Service("tools-popup", "Tools Popup", "Popup công cụ trên dock", r"tools-popup\.py", _script("tools-popup.py")),
    Service("ws-popup", "Workspace Popup", "Popup chọn workspace", r"ws-popup\.py", _script("ws-popup.py")),
    Service(
        "power-watch",
        "Power Watch",
        "Theo dõi chế độ nguồn",
        r"power-watch\.sh daemon",
        _script("power-watch.sh", "daemon"),
    ),
    Service(
        "screentime",
        "Screen Time",
        "Đếm thời gian dùng ứng dụng",
        r"screentime\.py daemon",
        _script("screentime.py", "daemon"),
    ),
    Service(
        "sysstat", "Sysstat", "Lấy mẫu CPU, RAM, nhiệt và mạng", r"sysstat\.py daemon", _script("sysstat.py", "daemon")
    ),
    Service("media-pill", "Media Pill", "Ô nhạc đang phát", r"media-pill\.py", _script("media-pill.py")),
    Service(
        "corner-fillet", "Corner Fillet", "Góc lõm giao diện phẳng", r"corner-fillet\.py", _script("corner-fillet.py")
    ),
    Service("awww", "Awww", "Daemon hình nền", r"(?:^|/)awww-daemon(?:\s|$)", ("awww-daemon",)),
    Service("fcitx5", "Fcitx5", "Bộ gõ tiếng Việt", r"(?:^|/)fcitx5(?:\s|$)", ("fcitx5", "-d"), essential=True),
    Service(
        "cliphist",
        "Cliphist",
        "Lưu lịch sử clipboard",
        r"wl-paste.*--watch\s+cliphist\s+store",
        ("wl-paste", "--watch", "cliphist", "store"),
    ),
]


CSS = (
    palette.gtk_defines()
    + """
.svc-head { padding: 4px 0 8px; }
.svc-title { font-size: 13pt; font-weight: 800; }
.svc-summary { color: @dim; font-size: 9.5pt; }
.svc-row { background-color: #2c2434; border-radius: 10px; padding: 7px 9px; }
.svc-row:hover { background-color: #3a3045; }
.svc-name { font-weight: 700; }
.svc-desc, .svc-meta { color: @dim; font-size: 8.5pt; }
.svc-run { color: #69e0b8; font-size: 12pt; }
.svc-stop { color: @px_pinkfg; font-size: 12pt; }
.svc-warn { color: @px_gold; }
.svc-dot { font-size: 15pt; }
.svc-dot.on { color: #69e0b8; }
.svc-dot.off { color: #8d8198; }
.svc-dot.multi { color: @px_gold; }
"""
)


def px_css() -> str:
    return (
        palette.gtk_defines()
        + ".svc-row { border-radius: 0; box-shadow: inset 0 0 0 2px @px_edge, inset 2px 2px 0 @px_bevel_hi; }\n.svc-title { font-family: 'Adwaita Sans', 'FiraCode Nerd Font Propo'; }"
    )


def _proc_snapshot(
    previous: dict[int, tuple[int, float]], now: float
) -> tuple[list[dict], dict[int, tuple[int, float]]]:
    result, current = [], {}
    try:
        ticks = os.sysconf("SC_CLK_TCK")
    except (ValueError, OSError):
        ticks = 100
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            raw = (Path("/proc") / entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
            stat = (Path("/proc") / entry / "stat").read_text().rsplit(")", 1)[1].split()
            rss = int((Path("/proc") / entry / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576
            cpu_ticks = int(stat[11]) + int(stat[12])
        except (OSError, ValueError, IndexError):
            continue
        if not raw:
            continue
        current[pid] = (cpu_ticks, now)
        old = previous.get(pid)
        cpu = 0.0 if not old or now <= old[1] else max(0.0, (cpu_ticks - old[0]) / ticks / (now - old[1]) * 100)
        result.append({"pid": pid, "cmdline": raw, "cpu": cpu, "ram": rss})
    return result, current


def find_matches(service: Service, processes: list[dict]) -> list[dict]:
    regex = re.compile(service.pattern)
    return [proc for proc in processes if regex.search(proc["cmdline"])]


def hypr_start_argv(command: tuple[str, ...]) -> list[str]:
    command_text = shlex.join(command).replace("\\", "\\\\").replace("'", "\\'")
    return ["hyprctl", "dispatch", f"hl.dsp.exec_cmd('{command_text}')"]


def _systemd_active(unit: str) -> bool:
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=1.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


class Page:
    def __init__(self, app):
        self.app = app
        self.repo = Path(getattr(app, "repo", REPO))
        self.previous: dict[int, tuple[int, float]] = {}
        self.rows: dict[str, tuple[Gtk.Box, Gtk.Label, Gtk.Label, Gtk.Button, Gtk.Button]] = {}
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        self.widget.get_style_context().add_class("page")
        head = Gtk.Box(spacing=8)
        head.get_style_context().add_class("svc-head")
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.summary_lbl = Gtk.Label(label="Đang kiểm tra…", xalign=0)
        self.summary_lbl.get_style_context().add_class("svc-summary")
        texts.pack_start(self.summary_lbl, False, False, 0)
        head.pack_start(texts, True, True, 0)
        all_button = Gtk.Button(label="Bật mọi thứ đang tắt")
        all_button.connect("clicked", self._start_all)
        head.pack_end(all_button, False, False, 0)
        hook_button = Gtk.Button(label="Log hook")
        hook_button.connect("clicked", lambda _b: self._run(["tail", "-n", "200", "-f", str(HOOK_LOG)], "Log hook"))
        head.pack_end(hook_button, False, False, 0)
        self.widget.pack_start(head, False, False, 0)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.list)
        self.widget.pack_start(scroll, True, True, 0)
        self.refresh()

    def refresh(self):
        old = self.previous

        def work():
            snap = _proc_snapshot(old, time.monotonic())
            # systemctl chạy ở luồng phụ (gọi trên luồng GTK mỗi 3s làm giật)
            units = {svc.systemd: _systemd_active(svc.systemd) for svc in SERVICES if svc.systemd}
            return snap, units

        self.app.bg(work, self._finish_refresh)

    def _finish_refresh(self, result):
        if isinstance(result, Exception):
            return
        (data, self.previous), self.units = result
        self._draw(data)

    def summary(self):
        """(chữ to, chữ nhỏ) cho trang Tổng quan của Studio."""
        run, total, cpu, ram = getattr(self, "_counts", (0, len(SERVICES), 0.0, 0.0))
        return f"{run}/{total} đang chạy", f"CPU {cpu:.1f}% · RAM {ram:.0f} MB"

    def _draw(self, processes):
        running = 0
        total_cpu = total_ram = 0.0
        for service in SERVICES:
            matches = find_matches(service, processes)
            systemd_running = bool(service.systemd and getattr(self, "units", {}).get(service.systemd))
            if matches:
                running += 1
                total_cpu += sum(p["cpu"] for p in matches)
                total_ram += sum(p["ram"] for p in matches)
            elif systemd_running:
                running += 1
            if service.key not in self.rows:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class("svc-row")
                dot = Gtk.Label(label="●", xalign=0)
                dot.get_style_context().add_class("svc-dot")
                body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                name = Gtk.Label(xalign=0)
                name.get_style_context().add_class("svc-name")
                meta = Gtk.Label(xalign=0)
                meta.set_ellipsize(Pango.EllipsizeMode.END)  # dòng PID/CPU/RAM dài: cắt, đừng ép cửa sổ rộng ra
                meta.get_style_context().add_class("svc-meta")
                body.pack_start(name, False, False, 0)
                body.pack_start(meta, False, False, 0)
                restart = Gtk.Button(label="Khởi động lại")
                stop = Gtk.Button(label="Dừng")
                restart.connect("clicked", lambda _b, s=service: self._restart(s))
                stop.connect("clicked", lambda _b, s=service: self._stop_or_start(s))
                row.pack_start(dot, False, False, 0)
                row.pack_start(body, True, True, 0)
                row.pack_end(stop, False, False, 0)
                row.pack_end(restart, False, False, 0)
                if service.log or service.systemd:
                    log = Gtk.Button(label="Log")
                    log.connect("clicked", lambda _b, s=service: self._log(s))
                    row.pack_end(log, False, False, 0)
                self.list.pack_start(row, False, False, 0)
                self.rows[service.key] = (row, dot, name, meta, stop)
            _row, dot, name, meta, stop = self.rows[service.key]
            dot.get_style_context().remove_class("on")
            dot.get_style_context().remove_class("off")
            dot.get_style_context().remove_class("multi")
            dot.get_style_context().add_class(
                "multi" if len(matches) > 1 else "on" if matches or systemd_running else "off"
            )
            name.set_text(service.name)
            state = (
                " · ".join(f"PID {p['pid']} · CPU {p['cpu']:.1f}% · RAM {p['ram']:.1f} MB" for p in matches)
                or "Đang dừng"
            )
            if systemd_running and not matches:
                state = "systemd đang chạy"
            meta.set_text(f"{service.desc}  —  {state}")
            stop.set_label("Dừng" if matches or systemd_running else "Bật")
            stop.set_sensitive(service.stoppable or not (matches or systemd_running))
        self._counts = (running, len(SERVICES), total_cpu, total_ram)
        self.summary_lbl.set_text(
            f"{running}/{len(SERVICES)} đang chạy · CPU {total_cpu:.1f}% · RAM {total_ram:.1f} MB"
        )
        self.list.show_all()

    def _run(self, argv, title, on_exit=None):
        runner = getattr(self.app, "run_term", None)  # Studio: hiện khung terminal ở đáy cửa sổ
        if runner is not None:
            return runner(argv, title, cwd=None, on_exit=on_exit or (lambda _code: self.refresh()))
        if self.app.term is None:
            return False
        return self.app.term.run(argv, title, cwd=None, env=None, on_exit=on_exit or (lambda _code: self.refresh()))

    def _start(self, service):
        """Bật qua Hyprland (nhận môi trường phiên); lệnh ngắn nên chạy nền, không chiếm khung terminal."""
        command = tuple(
            str(self.repo / Path(part).relative_to(REPO)) if part.startswith(str(REPO)) else part
            for part in service.command
        )

        def work():
            subprocess.run(hypr_start_argv(command), capture_output=True, timeout=5)
            time.sleep(1.0)  # chờ tiến trình kịp hiện trong /proc

        self.app.bg(work, lambda _r: self.refresh())
        return True

    def _stop(self, service):
        processes, _ = _proc_snapshot({}, time.monotonic())
        for proc in find_matches(service, processes):
            try:
                os.kill(proc["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
        self.refresh()

    def _stop_or_start(self, service):
        processes, _ = _proc_snapshot({}, time.monotonic())
        matches = find_matches(service, processes)
        if not matches:
            self._start(service)
        elif not service.essential or self.app.confirm(
            f"Dừng {service.name}?", "Tiến trình thiết yếu có thể làm mất một phần giao diện."
        ):
            self._stop(service)

    def _restart(self, service):
        if service.systemd:
            self._run(["systemctl", "--user", "restart", service.systemd], f"Khởi động lại {service.name}")
            return
        if service.essential and not self.app.confirm(
            f"Khởi động lại {service.name}?", "Tiến trình thiết yếu: phần giao diện liên quan sẽ tắt vài giây."
        ):
            return

        def work():  # dừng (SIGTERM, chờ tối đa 2s, còn thì SIGKILL) rồi bật lại
            processes, _ = _proc_snapshot({}, time.monotonic())
            pids = [p["pid"] for p in find_matches(service, processes)]
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            deadline = time.monotonic() + 2
            while pids and time.monotonic() < deadline:
                pids = [pid for pid in pids if os.path.exists(f"/proc/{pid}")]
                time.sleep(0.1)
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

        self.app.bg(work, lambda _r: self._start(service))

    def _log(self, service):
        argv = (
            ["journalctl", "--user", "-u", service.systemd, "-n", "200", "-f"]
            if service.systemd
            else ["tail", "-n", "200", "-f", str(service.log)]
        )
        self._run(argv, f"Log {service.name}")

    def _start_all(self, _button):
        processes, _ = _proc_snapshot({}, time.monotonic())
        for service in SERVICES:
            if not find_matches(service, processes) and not (service.systemd and _systemd_active(service.systemd)):
                self._start(service)


def _selftest():
    class Term:
        def run(self, argv, title, **kwargs):
            self.last = (argv, title)
            return True

        def busy(self):
            return False

    class FakeApp:
        pixel = False
        term = Term()

        @staticmethod
        def bg(fn, done=None):
            result = fn()
            if done:
                done(result)

        @staticmethod
        def confirm(_text, _secondary):
            return True

    sample = [{"pid": 1, "cmdline": "/usr/bin/python3 /x/sysstat.py daemon", "cpu": 1, "ram": 2}]
    assert find_matches(next(s for s in SERVICES if s.key == "sysstat"), sample)
    assert not find_matches(
        next(s for s in SERVICES if s.key == "sysstat"), [{"cmdline": "python3 studio_services.py", "pid": 2}]
    )
    assert not find_matches(next(s for s in SERVICES if s.key == "sysstat"), [{"cmdline": "grep sysstat", "pid": 3}])
    assert hypr_start_argv(("waybar",)) == ["hyprctl", "dispatch", "hl.dsp.exec_cmd('waybar')"]
    initialized, _args = Gtk.init_check()
    if initialized:
        app = FakeApp()
        app.pixel = True
        window = Gtk.OffscreenWindow()
        page = Page(app)
        window.add(page.widget)
        window.show_all()
        page.refresh()
        page.refresh()
        window.destroy()
    print("studio_services.py selftest OK")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
