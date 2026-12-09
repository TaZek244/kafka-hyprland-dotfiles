#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Tab Hệ thống của Kafka Hub: sức khỏe máy và lựa chọn khởi động."""

import importlib.util
import json
import os
import shlex
import subprocess
import time
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib, Gtk

import hub_ui
import palette

TITLE = "Hệ thống"
PX_TITLE = "SYSTEM"
REFRESH_MS = 3000

CSS = (
    palette.gtk_defines()
    + """
.sys-page { font-family: "Adwaita Sans", "FiraCode Nerd Font"; color: @text; font-size: 11.5pt; }
.sys-title { font-size: 13pt; font-weight: 800; padding: 2px 4px 6px; }
.sys-tab { padding: 4px 12px; border-radius: 8px; background: alpha(@shine, .06); border: none; font-weight: 700; }
.sys-tab:hover { background: alpha(@shine, .17); }
.sys-tab.sys-on { background: @accent; }
.sys-section { font-size: 10pt; font-weight: 800; color: @accent_fg; padding: 10px 4px 4px; }
.sys-row { padding: 6px 8px; border-radius: 10px; background: alpha(@shine, .06); }
.sys-muted { color: #a091b1; font-size: 10pt; }
.sys-warning { color: @warn; } .sys-critical { color: @crit; } .sys-ok { color: @kind_ok; }
.sys-big { font-size: 20pt; }
.sys-act { padding: 6px 10px; border-radius: 10px; background: alpha(@shine, .06); border: none; }
.sys-act:hover { background: alpha(@shine, .17); box-shadow: inset 0 0 0 1px @ring; }
.sys-page levelbar trough { min-height: 8px; border-radius: 4px; background: alpha(@shine, .08); border: none; }
.sys-page levelbar block.filled { border-radius: 4px; background: @accent; border: none; }
.sys-page levelbar block.filled.high { background: @warn; } .sys-page levelbar block.filled.full { background: @crit; }
.sys-page levelbar block.empty { background: transparent; border: none; }
"""
)

_SPEC = importlib.util.spec_from_file_location(
    "kafka_sys_health", os.path.join(os.path.dirname(os.path.realpath(__file__)), "sys-health.py")
)
_HEALTH = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_HEALTH)


def px_css(theme):
    return (
        f".sys-row, .sys-act, .sys-tab {{ {theme.CARD} }} .sys-act:hover, .sys-tab:hover {{ {theme.CARD_HOVER} }} "
        f".sys-tab.sys-on {{ {theme.CARD_ON} }} .sys-page levelbar trough {{ {theme.CARD_FLAT} }} "
        ".sys-page levelbar block.filled { border-radius: 0; }"
    )


def _clamp(value):
    return max(0.0, min(100.0, float(value or 0)))


# Gói log ẩn danh (healthwatch export) → chép đường dẫn vào clipboard để gửi đi.
EXPORT_CMD = (
    'out="$HOME/healthwatch-report-$(date +%Y%m%d-%H%M).tar.gz"; '
    'healthwatch export --hours 48 --out "$out" && { wl-copy "$out" 2>/dev/null && '
    'echo "Đã chép đường dẫn vào clipboard: $out"; } || echo "healthwatch chưa có lệnh export (cập nhật pc-health-watch)"'
)


def _fetch_report():
    command = _HEALTH._which("healthwatch")
    if not command:
        return None
    try:
        result = subprocess.run([command, "report", "--json"], capture_output=True, text=True, timeout=20)
        return json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


REPORT_TTL = 300  # giây: báo cáo lần khởi động trước gần như không đổi trong một phiên
BOOT_TTL = 60


class Page:
    def __init__(self, hub):
        self.hub = hub
        self._cache = {}
        self.page = "health"
        self.report = None
        self.data = None
        self.signature = None
        self.rendered_page = None
        self.meters = {}
        self.wd_label = None
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.widget.get_style_context().add_class("sys-page")
        tabs = Gtk.Box(spacing=6)
        self.tabs = {}
        for key, text in (("health", "\U000f05f6  Sức khỏe"), ("boot", "\U000f0425  Khởi động")):
            button = Gtk.Button(label=text)
            button.get_style_context().add_class("sys-tab")
            button.connect("clicked", lambda _button, value=key: self._select(value))
            tabs.pack_start(button, False, False, 0)
            self.tabs[key] = button
        self.widget.pack_start(tabs, False, False, 4)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.widget.pack_start(self.content, False, False, 0)
        self._select("health")

    def _select(self, page):
        self.page = page
        for key, button in self.tabs.items():
            hub_ui.set_cls(button, "sys-on", key == page)
        if self.data is not None:
            self.show(self.data)
        else:
            self._clear()

    def on_enter(self, arg):
        self._cache.clear()  # vào lại tab = tải mới report/UUID
        if arg in ("health", "boot"):
            self._select(arg)

    def _cached(self, key, ttl, fn):
        """Lệnh chậm (healthwatch report ~vài giây, findmnt) không chạy mỗi 3s: giữ kết quả `ttl` giây."""
        hit = self._cache.get(key)
        now = time.monotonic()
        if hit is None or now - hit[0] > ttl:
            hit = (now, fn())
            self._cache[key] = hit
        return hit[1]

    def load(self):
        status = _HEALTH.read_status()
        watchdog = _HEALTH.read_watchdog()
        report = self._cached("report", REPORT_TTL, _fetch_report)
        repo = _HEALTH.find_repo("grub-theme-3os", "KAFKA_GRUB_REPO")
        preview = None
        if repo:
            for name in ("preview-kafka.png", "preview.png"):
                candidate = repo / name
                if candidate.exists():
                    preview = candidate
                    break
        return {
            "installed": _HEALTH.installed(),
            "status": status,
            "watchdog": watchdog,
            "report": report,
            "health_repo": _HEALTH.find_repo("pc-health-watch", "KAFKA_HEALTH_REPO"),
            "grub": repo,
            "preview": preview,
            "mode": self._cached("mode", BOOT_TTL, lambda: _HEALTH.boot_mode(repo)) if repo else "?",
            "uuid_bad": self._cached("uuid", BOOT_TTL, lambda: _HEALTH.uuid_mismatches(repo)) if repo else [],
        }

    @staticmethod
    def _signature(data):
        status, watchdog, report = data["status"], data["watchdog"], data["report"]
        active = tuple((a.get("severity"), a.get("title"), a.get("body")) for a in (status or {}).get("active") or [])
        names = tuple(row[0] for row in _HEALTH.metrics((status or {}).get("snapshot")))
        return (
            data["installed"],
            status is None,
            active,
            names,
            bool(watchdog),
            bool(watchdog and watchdog.get("frozen")),
            repr(report),
            str(data["grub"]),
            data["mode"],
            tuple(data["uuid_bad"]),
            str(data["preview"]),
        )

    def show(self, data):
        self.data = data
        signature = self._signature(data)
        if self.page == "health" and self.rendered_page == "health" and signature == self.signature:
            self._update_metrics(data)
            return
        self.signature = signature
        self._clear()
        self.meters, self.wd_label = {}, None
        if self.page == "health":
            self._health_page(data)
        else:
            self._boot_page(data)
        self.rendered_page = self.page
        self.content.show_all()

    def _clear(self):
        hub_ui.clear(self.content)

    def _label(self, text, *classes, wrap=False):
        return (
            hub_ui.lbl(text, " ".join("sys-" + cls for cls in classes), ellipsize=False)
            if not wrap
            else self._wrapped(text, *classes)
        )

    @staticmethod
    def _wrapped(text, *classes):
        label = hub_ui.lbl(text, " ".join("sys-" + cls for cls in classes))
        label.set_line_wrap(True)
        label.set_max_width_chars(46)
        return label

    def _section(self, text):
        self.content.pack_start(self._label(text, "section"), False, False, 0)

    def _action(self, text, sub, function, box=None):
        button = Gtk.Button()
        button.get_style_context().add_class("sys-act")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.pack_start(self._label(text), False, False, 0)
        if sub:
            body.pack_start(self._label(sub, "muted", wrap=True), False, False, 0)
        button.add(body)
        button.connect("clicked", lambda *_: (function(), self.hub.close()))
        (box or self.content).pack_start(button, False, False, 0)
        return button

    def _health_page(self, data):
        status, watchdog = data["status"], data["watchdog"]
        if not data["installed"]:
            self.content.pack_start(self._label("Chưa cài pc-health-watch.", "warning"), False, False, 0)
            self.content.pack_start(
                self._label("Cài bằng: ./install.sh --health (trong repo custom_desktop)", "muted", wrap=True),
                False,
                False,
                0,
            )
            return
        if status is None:
            row = Gtk.Box(spacing=8)
            row.get_style_context().add_class("sys-row")
            row.pack_start(self._label(_HEALTH.ICON_OFF, "big", "warning"), False, False, 0)
            row.pack_start(
                self._label("Daemon không chạy — số đo không cập nhật.", "warning", wrap=True), True, True, 0
            )
            self.content.pack_start(row, False, False, 0)
            self._action(
                "Bật lại daemon",
                "systemctl --user restart pc-health-watch",
                lambda: subprocess.Popen(["systemctl", "--user", "restart", "pc-health-watch"]),
            )
        else:
            active = status.get("active") or []
            level = _HEALTH.level_of(active)
            head = Gtk.Box(spacing=10)
            head.get_style_context().add_class("sys-row")
            head.pack_start(
                self._label(_HEALTH.ICON_OK if level == "ok" else _HEALTH.ICON_WARN, "big", level), False, False, 0
            )
            text = "Máy khỏe — không có cảnh báo" if not active else "%d cảnh báo đang bật" % len(active)
            head.pack_start(self._label(text, level), True, True, 0)
            self.content.pack_start(head, False, False, 0)
            for alert in active:
                severity = "critical" if alert.get("severity") == "critical" else "warning"
                row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                row.get_style_context().add_class("sys-row")
                row.pack_start(self._label(alert.get("title") or "?", severity, wrap=True), False, False, 0)
                if alert.get("body"):
                    row.pack_start(self._label(alert["body"], "muted", wrap=True), False, False, 0)
                self.content.pack_start(row, False, False, 0)
            self._section("SỐ ĐO")
            grid = Gtk.Grid(column_spacing=10, row_spacing=4)
            for index, (name, percent, text) in enumerate(_HEALTH.metrics(status.get("snapshot"))):
                grid.attach(self._label(name), 0, index, 1, 1)
                meter = Gtk.LevelBar(min_value=0, max_value=100)
                meter.set_value(_clamp(percent))
                meter.add_offset_value("high", 80)
                meter.add_offset_value("full", 95)
                meter.set_size_request(120, -1)
                meter.set_valign(Gtk.Align.CENTER)
                grid.attach(meter, 1, index, 1, 1)
                value = self._label(text, "muted")
                grid.attach(value, 2, index, 1, 1)
                self.meters[name] = (meter, value)
            self.content.pack_start(grid, False, False, 2)
        if watchdog:
            cls = "critical" if watchdog.get("frozen") else "muted"
            self.wd_label = self._label(self._wd_text(watchdog), cls)
            self.content.pack_start(self.wd_label, False, False, 4)
        self._section("LẦN KHỞI ĐỘNG TRƯỚC")
        report = data["report"]
        if report is None:
            self.content.pack_start(self._label("Đang phân tích…", "muted"), False, False, 0)
        else:
            verdict = {True: ("Tắt máy sạch", "ok"), False: ("TẮT ĐỘT NGỘT / đơ", "critical")}.get(
                report.get("clean"), ("Không rõ", "muted")
            )
            self.content.pack_start(self._label(verdict[0], verdict[1]), False, False, 0)
            for finding in (report.get("findings") or [])[:3]:
                severity = {"critical": "critical", "warning": "warning"}.get(finding.get("severity"), "muted")
                self.content.pack_start(
                    self._label("• " + (finding.get("text") or ""), severity, wrap=True), False, False, 0
                )
        self._section("CÔNG CỤ")
        grid = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        actions = (
            ("Báo cáo đầy đủ", "healthwatch report | less -R"),
            ("Kiểm tra cài đặt", "healthwatch check"),
            ("Lịch sử 30 phút", "healthwatch history -m 30 | less -R"),
            ("Log trực tiếp", "journalctl --user -u pc-health-watch -f"),
            ("Cảnh báo 24 giờ", "healthwatch alerts --hours 24 | less -R"),
            ("Xuất log để gửi", EXPORT_CMD),
        )
        for index, (text, command) in enumerate(actions):
            button = Gtk.Button(label=text)
            button.get_style_context().add_class("sys-act")
            button.connect(
                "clicked", lambda _button, title=text, cmd=command: (self._terminal(title, cmd), self.hub.close())
            )
            grid.attach(button, index % 2, index // 2, 1, 1)
        self.content.pack_start(grid, False, False, 0)
        if data["health_repo"]:
            self._action(
                "Cập nhật pc-health-watch",
                "Chạy lại install.sh từ repo (%s)" % data["health_repo"].name,
                lambda: self._terminal("pc-health-watch", "./install.sh && healthwatch check", data["health_repo"]),
            )

    def _update_metrics(self, data):
        for name, percent, text in _HEALTH.metrics((data["status"] or {}).get("snapshot")):
            if name in self.meters:
                meter, label = self.meters[name]
                meter.set_value(_clamp(percent))
                label.set_text(text)
        if data["watchdog"] and self.wd_label:
            self.wd_label.set_text(self._wd_text(data["watchdog"]))

    @staticmethod
    def _wd_text(watchdog):
        state = "NGHI ĐƠ %.0f s" % (watchdog.get("elapsed") or 0) if watchdog.get("frozen") else "bình thường"
        return "Watchdog: mode=%s → %s · %s" % (watchdog.get("mode"), watchdog.get("action"), state)

    def _terminal(self, title, command, cwd=None):
        return _HEALTH.in_terminal(title, command, cwd=cwd)

    def _boot_page(self, data):
        repo = data["grub"]
        if repo is None:
            self.content.pack_start(self._label("Không tìm thấy repo grub-theme-3os.", "warning"), False, False, 0)
            self.content.pack_start(
                self._label(
                    "Clone cạnh repo custom_desktop, vào ~/Desktop, hoặc đặt KAFKA_GRUB_REPO.", "muted", wrap=True
                ),
                False,
                False,
                0,
            )
            return
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        row.get_style_context().add_class("sys-row")
        row.pack_start(
            self._label("Menu khởi động: " + _HEALTH.BOOT_MODES.get(data["mode"], data["mode"])), False, False, 0
        )
        row.pack_start(self._label(str(repo).replace(str(_HEALTH.Path.home()), "~"), "muted"), False, False, 0)
        self.content.pack_start(row, False, False, 0)
        if data["preview"]:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(data["preview"]), 416, 234, True)
                image = Gtk.EventBox()
                image.add(Gtk.Image.new_from_pixbuf(pixbuf))
                image.set_tooltip_text("Bấm để xem ảnh to (%s)" % data["preview"].name)
                image.connect(
                    "button-press-event", lambda *_: (self._open(["imv", str(data["preview"])]), self.hub.close())
                )
                self.content.pack_start(image, False, False, 4)
            except GLib.Error:
                pass
        self._section("LỆNH (install.sh)")
        self.content.pack_start(
            self._label("Lệnh có ổ khoá cần sudo: mở trong kitty, bạn tự gõ mật khẩu để xác nhận.", "muted", wrap=True),
            False,
            False,
            0,
        )
        bad = data["uuid_bad"]
        if bad:
            warning = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            warning.get_style_context().add_class("sys-row")
            warning.pack_start(
                self._label("UUID phân vùng không khớp — đã khoá lệnh sudo", "critical"), False, False, 0
            )
            for line in bad:
                warning.pack_start(self._label(line, "muted", wrap=True), False, False, 0)
            warning.pack_start(self._label("Sửa lib/config.sh cho đúng máy này rồi mở lại.", "muted"), False, False, 0)
            self.content.pack_start(warning, False, False, 0)
        for text, sub, args, sudo, undo in _HEALTH.BOOT_ACTIONS:
            command = ("./install.sh " + " ".join(shlex.quote(arg) for arg in args)).strip()
            if sudo:
                command = _HEALTH.confirm_script(text, sub, "sudo " + command)
            line = Gtk.Box(spacing=6)
            button = self._action(
                ("\U000f033e  " if sudo else "") + text, sub, lambda c=command, t=text: self._terminal(t, c, repo), line
            )
            line.set_child_packing(button, True, True, 0, Gtk.PackType.START)
            button.set_sensitive(not (sudo and bad))
            if undo:
                undo_command = _HEALTH.confirm_script(
                    "Hoàn tác: " + text,
                    "chạy sudo ./install.sh " + " ".join(undo),
                    "sudo ./install.sh " + " ".join(undo),
                )
                undo_button = Gtk.Button(label="\U000f054c")
                undo_button.get_style_context().add_class("sys-act")
                undo_button.set_tooltip_text("Hoàn tác: sudo ./install.sh " + " ".join(undo))
                undo_button.connect(
                    "clicked",
                    lambda _button, c=undo_command, t=text: (
                        self._terminal("Hoàn tác: " + t, c, repo),
                        self.hub.close(),
                    ),
                )
                undo_button.set_sensitive(not bad)
                line.pack_start(undo_button, False, False, 0)
            self.content.pack_start(line, False, False, 0)
        self._action("Mở thư mục repo", "", lambda: self._open(["thunar", str(repo)]))

    @staticmethod
    def _open(argv):
        return _HEALTH.open_or_warn(argv)


def selftest():
    try:
        ok, _ = Gtk.init_check()
        if not ok:
            print("selftest bỏ qua: không có display")
            return 0
    except Exception:
        print("selftest bỏ qua: không có display")
        return 0
    original = {
        name: getattr(_HEALTH, name)
        for name in (
            "installed",
            "read_status",
            "read_watchdog",
            "find_repo",
            "boot_mode",
            "uuid_mismatches",
            "in_terminal",
            "open_or_warn",
        )
    }
    try:
        snapshot = {
            "cpu": {"percent": 32, "iowait_percent": 2},
            "memory": {"used_percent": 44, "available_mb": 8000, "swap_total_mb": 8000, "swap_used_percent": 4},
            "thermal": [{"chip": "cpu", "label": "Core", "temp_c": 51}],
            "disks": [{"mount": "/", "used_percent": 42, "free_gb": 200}],
        }
        status = {"active": [], "snapshot": snapshot}
        warning = {
            "active": [{"severity": "warning", "title": "RAM cao", "body": "Đang kiểm tra"}],
            "snapshot": snapshot,
        }
        critical = {"active": [{"severity": "critical", "title": "Nhiệt độ cao"}], "snapshot": snapshot}
        _HEALTH.installed = lambda: True
        _HEALTH.find_repo = lambda *_: None
        _HEALTH.boot_mode = lambda *_: "?"
        _HEALTH.uuid_mismatches = lambda *_: []
        _HEALTH.in_terminal = lambda *args, **kwargs: True
        _HEALTH.open_or_warn = lambda *args, **kwargs: True
        for pixel in (False, True):
            fake = hub_ui.FakeHub(pixel)
            page = Page(fake)
            for sample in (status, warning, critical, None):
                _HEALTH.read_status = lambda sample=sample: sample
                _HEALTH.read_watchdog = lambda sample=sample: (
                    {"frozen": True, "elapsed": 4, "mode": "test", "action": "test"} if sample is critical else None
                )
                page.show(page.load())
            page.on_enter("boot")
            page.show(page.load())
        print("hub_system selftest OK")
        return 0
    finally:
        for name, value in original.items():
            setattr(_HEALTH, name, value)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        raise SystemExit(selftest())
