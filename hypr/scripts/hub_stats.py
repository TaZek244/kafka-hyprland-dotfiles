#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Tab Thống kê (STATS) của Kafka Hub — tách khỏi Home (người dùng 2026-12-08: "Home chỉ thông tin người dùng,
thống kê đưa vào tab riêng, có dạng biểu đồ đường hoặc dạng số").

Hai dạng, chuyển bằng nút trên cùng (nhớ ở ~/.local/state/kafka/hub-stats):
  • BIỂU ĐỒ  — đường CPU + nhiệt độ, RAM, mạng ↓/↑ theo khoảng 15 phút / 1 giờ / 24 giờ (dữ liệu của daemon
              sysstat.py: $XDG_RUNTIME_DIR/kafka-sysstat.json) + cột thời gian dùng 7 ngày (screentime.py).
              Vẽ bằng kafka_charts.py (phẳng: đường mượt + tô mờ; pixel: bậc thang ô vuông).
  • SỐ LIỆU  — chỉ số tức thời (CPU/RAM/TMP/NET/TIME, thanh 10 ô), thiết bị (Wi-Fi, Bluetooth, pin, sức khỏe máy;
              bấm = sang tab tương ứng) và top app dùng hôm nay — phần trước đây nằm ở Home.
Trang con từ dòng lệnh: `control-popup.py stats:chart` | `stats:numbers`.

  python3 hub_stats.py --selftest
"""

import datetime as dt
import json
import os
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from hub_ui import G, FakeHub, add_cls, lbl, set_cls  # noqa: E402
import palette

TITLE = "Thống kê"
PX_TITLE = "STATS"
REFRESH_MS = 2000

STATE_FILE = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kafka", "hub-stats"
)
SYSSTAT_FILE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "kafka-sysstat.json")
RANGES = (("15m", "15 phút", 900), ("1h", "1 giờ", 3600), ("24h", "24 giờ", 86400))
G_CHART, G_NUM = "\U000f0128", "\U000f03a0"  # nf-md-chart_line, nf-md-numeric
G_TIMER = "\U000f051b"
G_HEALTH = "\U000f05f6"
SCREEN_EVERY = 30  # giây giữa hai lần đọc dữ liệu thời gian dùng

POWER_NAME = {"power-saver": "Tiết kiệm", "balanced": "Cân bằng", "performance": "Hiệu năng"}

# màu đường (đồng bộ hypr/palette.json: accent_fg, kind_battery/warn, kind_device, kind_wifi, kind_ok)
C_CPU, C_TMP, C_RAM, C_DOWN, C_UP, C_SCREEN = ("#e0559a", "#f2c46d", "#b99cff", "#6fd3ff", "#7be0a0", "#e0559a")

CSS = (
    palette.gtk_defines()
    + """
/* Tab Thống kê — lớp .st-* (bảng STATS/EQUIP dùng chung lớp .home-box/.stat… đã có trong control-popup.py) */
button.st-mode, button.st-range { border-radius: 10px; padding: 3px 12px; background-color: alpha(@shine, 0.06); }
button.st-mode:hover, button.st-range:hover { background-color: alpha(@shine, 0.14); }
button.st-mode.on, button.st-range.on { background-color: @accent; }
.st-chart { border-radius: 12px; background-color: alpha(@shine, 0.04); }
.st-hint { font-size: 8.5pt; color: #a091b1; }
"""
)


def px_css(kt):
    return f"""
button.st-mode, button.st-range {{ border-radius: 0; padding: 2px 10px; {kt.CARD} }}
button.st-mode:hover, button.st-range:hover {{ {kt.CARD_HOVER} }}
button.st-mode.on, button.st-range.on {{ {kt.CARD_ON} }}
button.st-mode label, button.st-range label {{ font-family: "Kafka Pixel", "FiraCode Nerd Font"; font-size: 14px; }} /* fontlint: ascii — bản pixel chỉ hiện nút ASCII HOA: CHART/NUMBERS, 15M/1H/24H */
.st-chart {{ border-radius: 0; {kt.CARD_FLAT} }}
.st-hint {{ color: {kt.DIM}; }}
"""


# ------------------------------------------------------------------ dữ liệu (luồng phụ, không GTK)
def read_state():
    try:
        mode, rng = open(STATE_FILE).read().split()[:2]
        if mode in ("chart", "numbers") and rng in {r[0] for r in RANGES}:
            return mode, rng
    except (OSError, ValueError):
        pass
    return "chart", "15m"


def write_state(mode, rng):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w") as f:
            f.write(f"{mode} {rng}\n")
    except OSError:
        pass


def load_history(rng, now=None, path=None):
    """Điểm lịch sử của sysstat.py trong khoảng rng: 15m/1h từ vòng "fine" (5s), 24h từ "coarse" (1 phút)."""
    now = now or time.time()
    span = dict((r[0], r[2]) for r in RANGES)[rng]
    try:
        with open(path or SYSSTAT_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None  # daemon chưa chạy
    pts = data.get("coarse" if rng == "24h" else "fine") or []
    return [p for p in pts if isinstance(p, dict) and now - span <= p.get("t", 0) <= now + 5]


def with_gaps(pts, field, step):
    """[(t, giá trị)] cho một trường; khoảng trống > 3 bước (daemon nghỉ, máy ngủ) chèn None để đường đứt đoạn."""
    out, prev = [], None
    for p in pts:
        t = p.get("t", 0)
        if prev is not None and t - prev > step * 3:
            out.append((prev + step, None))
        out.append((t, p.get(field)))
        prev = t
    return out


def screen_days(n=7, today=None):
    """[(nhãn thứ, giây)] n ngày gần nhất (cũ → mới) từ file của screentime.py."""
    try:
        import screentime
    except Exception:
        return []
    today = today or dt.date.today()
    out = []
    for i in range(n - 1, -1, -1):
        d = today - dt.timedelta(days=i)
        label = "Nay" if i == 0 else ("T" + str(d.isoweekday() + 1) if d.isoweekday() < 7 else "CN")
        out.append((label, int(screentime.read_day(d.isoformat()).get("total", 0))))
    return out


def screen_today(top=3):
    try:
        import screentime

        data = screentime.read_day(dt.date.today().isoformat())
    except Exception:
        return {"total": 0, "apps": []}
    apps = sorted(data.get("apps", {}).items(), key=lambda kv: -kv[1])[:top]
    return {"total": int(data.get("total", 0)), "apps": apps}


_SYS_HEALTH = None


def health_summary():
    """(chữ, mức) cho ô Sức khỏe máy, đọc file trạng thái của pc-health-watch qua sys-health.py (không gọi lệnh)."""
    global _SYS_HEALTH
    try:
        if _SYS_HEALTH is None:
            import importlib.util

            spec = importlib.util.spec_from_file_location("sys_health", os.path.join(HERE, "sys-health.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _SYS_HEALTH = mod
        sh = _SYS_HEALTH
        out = sh.summarize(sh.read_status(), sh.read_watchdog(), sh.installed())
    except Exception:
        return "—", None
    cls = out.get("class") or []
    cls = cls if isinstance(cls, list) else [cls]
    if "critical" in cls or "frozen" in cls:
        return "Khẩn cấp", "crit"
    if "warning" in cls:
        return "Có cảnh báo", "warn"
    if "ok" in cls:
        return "Ổn định", None
    if "off" in cls:
        return "Daemon tắt", "warn"
    return "Chưa cài", None


def fmt_dur(sec):
    h, m = divmod(int(sec) // 60, 60)
    return f"{h} giờ {m:02d}" if h else f"{m} phút"


def app_label(cls):
    return (cls.rsplit(".", 1)[-1] if "." in cls else cls) or "?"


# ------------------------------------------------------------------ tab
class Page:
    def __init__(self, hub):
        self.hub = hub
        self.pixel = bool(getattr(hub, "pixel", False))
        self.be = getattr(hub, "be", None)
        if self.be is None:
            import control_backends as be

            self.be = be
        try:
            import hud

            self.hud = hud
        except Exception:
            self.hud = None
        try:
            import kafka_charts

            self.charts = kafka_charts
        except Exception as exc:  # thiếu module vẽ → chỉ còn dạng số
            print(f"hub_stats: không nạp được kafka_charts: {exc}", file=sys.stderr)
            self.charts = None
        self.mode, self.range = read_state()
        if self.charts is None:
            self.mode = "numbers"
        self.data = {}
        self._scr = (0.0, None, None)

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        bar = Gtk.Box(spacing=6)
        self.mode_btns = {}
        for key, glyph, name, px in (("chart", G_CHART, "Biểu đồ", "CHART"), ("numbers", G_NUM, "Số liệu", "NUMBERS")):
            b = add_cls(Gtk.Button(label=px if self.pixel else f"{glyph}  {name}"), "st-mode")
            b.connect("clicked", lambda *_a, k=key: self.set_mode(k))
            bar.pack_start(b, False, False, 0)
            self.mode_btns[key] = b
        self.range_box = Gtk.Box(spacing=4)
        self.range_btns = {}
        for key, name, _span in RANGES:
            b = add_cls(Gtk.Button(label=key.upper() if self.pixel else name), "st-range")
            b.connect("clicked", lambda *_a, k=key: self.set_range(k))
            self.range_box.pack_start(b, False, False, 0)
            self.range_btns[key] = b
        bar.pack_end(self.range_box, False, False, 0)
        self.widget.pack_start(bar, False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.stack.add_named(self._build_charts(), "chart")
        self.stack.add_named(self._build_numbers(), "numbers")
        self.widget.pack_start(self.stack, True, True, 0)
        self._apply_mode()

    # ---------- dựng ----------
    def _box(self, px, flat):
        frame = add_cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4), "home-box")
        frame.pack_start(lbl(px if self.pixel else flat, "home-sec"), False, False, 0)
        return frame

    def _build_charts(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.areas = {}
        self.cursor = {}  # khoá biểu đồ → x con trỏ đang rê (vạch dọc + giá trị tại thời điểm đó)
        for key, height in (("cpu", 96), ("temp", 96), ("ram", 96), ("net", 96), ("screen", 116)):
            area = add_cls(Gtk.DrawingArea(), "st-chart")
            area.set_size_request(-1, height)
            area.connect("draw", lambda w, ctx, k=key: self._draw(k, w, ctx))
            if key != "screen":
                area.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
                area.connect("motion-notify-event", lambda w, ev, k=key: self._hover(k, w, ev.x))
                area.connect("leave-notify-event", lambda w, _ev, k=key: self._hover(k, w, None))
            box.pack_start(area, False, False, 0)
            self.areas[key] = area
        self.chart_hint = lbl("", "st-hint")
        self.chart_hint.set_line_wrap(True)
        box.pack_start(self.chart_hint, False, False, 0)
        return box

    def _hover(self, key, widget, x):
        self.cursor[key] = x
        widget.queue_draw()
        return False

    def _build_numbers(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.h_stats = {}
        hud = self.hud
        icons = (hud.ICON_CPU, hud.ICON_RAM, hud.ICON_TMP) if hud else ("\U000f035b", "\U000f061a", "\U000f050f")
        btop = ["bash", "-c", "exec ~/.config/hypr/scripts/toggle-app.sh kafka-btop kitty --class kafka-btop -e btop"]
        cols = Gtk.Box(spacing=10, homogeneous=True)
        stats = self._box("STATS", "CHỈ SỐ")
        for key, glyph, abbr, tip, cb, has_bar in (
            ("cpu", icons[0], "CPU", "CPU · bấm: btop", lambda: self._launch(btop), True),
            ("ram", icons[1], "RAM", "RAM đã dùng · bấm: btop", lambda: self._launch(btop), True),
            ("temp", icons[2], "TMP", "Nhiệt độ CPU · bấm: btop", lambda: self._launch(btop), True),
            ("net", "\U000f06f3", "NET", "Tốc độ mạng ↓ ↑ · bấm: Wi-Fi", lambda: self.hub.go("wifi"), False),
            ("uptime", "\U000f0150", "TIME", "Máy đã chạy", None, False),
        ):
            self._stat_row(stats, key, glyph, abbr, tip, cb, has_bar)
        equip = self._box("EQUIP", "THIẾT BỊ")
        for key, glyph, name, tab in (
            ("l-wifi", G["wifi"], "Wi-Fi", "wifi"),
            ("l-bt", G["bt"], "Bluetooth", "bluetooth"),
            ("l-bat", G["bat"], "Pin · nguồn", "settings"),
            ("health", G_HEALTH, "Sức khỏe máy", "system"),
        ):
            self._slot_row(equip, key, glyph, name, tab)
        cols.pack_start(stats, True, True, 0)
        cols.pack_start(equip, True, True, 0)
        box.pack_start(cols, False, False, 0)

        scr = self._box("SCREEN TIME", "THỜI GIAN DÙNG HÔM NAY")
        head = Gtk.Box(spacing=8)
        head.pack_start(lbl(G_TIMER, "icon", 0.5), False, False, 0)
        head.pack_start(lbl("TOTAL" if self.pixel else "Tổng", "stat-name"), True, True, 0)
        self.scr_total = lbl("…", "stat-val", 1.0)
        head.pack_end(self.scr_total, False, False, 0)
        scr.pack_start(head, False, False, 0)
        self.scr_rows = []
        for _ in range(3):
            row = Gtk.Box(spacing=8)
            name = lbl("", "stat-abbr", ellipsize=True)
            name.set_width_chars(12)
            name.set_max_width_chars(12)
            bar = add_cls(Gtk.LevelBar(), "stat-bar")
            bar.set_min_value(0)
            bar.set_max_value(1)
            bar.set_valign(Gtk.Align.CENTER)
            for off in ("low", "high", "full"):
                bar.remove_offset_value(off)
            val = lbl("", "stat-val", 1.0)
            val.set_width_chars(7)
            for w, ex in ((name, False), (bar, True), (val, False)):
                row.pack_start(w, ex, ex, 0)
            row.set_no_show_all(True)
            scr.pack_start(row, False, False, 0)
            self.scr_rows.append((row, name, bar, val))
        box.pack_start(scr, False, False, 0)
        return box

    def _stat_row(self, frame, key, glyph, abbr, tip, cb, has_bar):
        b = add_cls(Gtk.Button(), "stat", "stat-row")
        b.set_tooltip_text(tip)
        row = Gtk.Box(spacing=8)
        icon = lbl(glyph, "icon", 0.5)
        icon.set_width_chars(2)
        row.pack_start(icon, False, False, 0)
        name = lbl(abbr, "stat-abbr")
        name.set_width_chars(4)
        row.pack_start(name, False, False, 0)
        bar = None
        if has_bar:
            bar = add_cls(Gtk.LevelBar(), "stat-bar")
            bar.set_mode(Gtk.LevelBarMode.DISCRETE)
            bar.set_min_value(0)
            bar.set_max_value(10)
            bar.set_valign(Gtk.Align.CENTER)
            for off in ("low", "high", "full"):
                bar.remove_offset_value(off)
            row.pack_start(bar, True, True, 0)
        val = lbl("…", "stat-val", 1.0, ellipsize=True)
        if has_bar:
            val.set_width_chars(10)
        row.pack_start(val, not has_bar, not has_bar, 0)
        b.add(row)
        if cb:
            b.connect("clicked", lambda *_a, f=cb: f())
        else:
            b.set_can_focus(False)
        frame.pack_start(b, False, False, 0)
        self.h_stats[key] = (b, val, bar)

    def _slot_row(self, frame, key, glyph, name, tab):
        b = add_cls(Gtk.Button(), "stat", "slot-row")
        row = Gtk.Box(spacing=10)
        icon = add_cls(lbl(glyph, "icon", 0.5), "slot-icon")
        icon.set_size_request(36, 36)
        row.pack_start(icon, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        text.set_valign(Gtk.Align.CENTER)
        text.pack_start(lbl(name, "stat-name"), False, False, 0)
        val = lbl("…", "stat-val", ellipsize=True)
        val.set_max_width_chars(18)
        text.pack_start(val, False, False, 0)
        row.pack_start(text, True, True, 0)
        b.add(row)
        b.connect("clicked", lambda *_a: self.hub.go(tab))
        frame.pack_start(b, False, False, 0)
        self.h_stats[key] = (b, val, None)

    def _launch(self, argv):
        import subprocess

        try:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            return
        self.hub.close()

    # ---------- chế độ ----------
    def _apply_mode(self):
        for k, b in self.mode_btns.items():
            set_cls(b, "on", k == self.mode)
        for k, b in self.range_btns.items():
            set_cls(b, "on", k == self.range)
        self.range_box.set_visible(self.mode == "chart")
        self.range_box.set_no_show_all(self.mode != "chart")
        child = self.stack.get_child_by_name(self.mode)
        if child is not None:
            child.show_all()  # Gtk.Stack bỏ qua trang con chưa show → kẹt ở trang biểu đồ khi đang lưu "numbers"
        self.stack.set_visible_child_name(self.mode)

    def set_mode(self, mode):
        if mode == "chart" and self.charts is None:
            return
        self.mode = mode
        write_state(self.mode, self.range)
        self._apply_mode()
        self.hub.refresh(force=True)

    def set_range(self, rng):
        self.range = rng
        write_state(self.mode, self.range)
        self._apply_mode()
        self.hub.refresh(force=True)

    def on_enter(self, arg):
        if arg in ("chart", "numbers"):
            self.set_mode(arg)
        else:
            self._apply_mode()  # vào tab lần đầu: trang con giờ mới hiện được

    def on_key(self, ev):
        from gi.repository import Gdk

        name = Gdk.keyval_name(ev.keyval) or ""
        if name in ("Tab", "ISO_Left_Tab"):
            self.set_mode("numbers" if self.mode == "chart" else "chart")
            return True
        return False

    # ---------- nạp / vẽ ----------
    def load(self):
        now = time.monotonic()
        stamp, today, week = self._scr
        if today is None or now - stamp >= SCREEN_EVERY:
            today, week = screen_today(3), screen_days(7)
            self._scr = (now, today, week)
        d = {"mode": self.mode, "screen": today, "week": week}
        if self.mode == "chart":
            d["hist"] = load_history(self.range)
            return d
        be = self.be
        if self.hud is not None:
            d["hud"] = self.hud.sample()
        d["health"] = health_summary()
        d["wifi"], d["bt"], d["bat"], d["power"] = (
            be.wifi_state(),
            be.bt_state(),
            be.battery(),
            be.power_profile_get(),
        )
        return d

    def show(self, d):
        self.data = d or {}
        if self.data.get("mode") == "chart":
            hist = self.data.get("hist")
            if hist is None:
                self.chart_hint.set_text(
                    "Chưa có lịch sử: daemon sysstat.py chưa chạy (tự chạy khi đăng nhập; "
                    "chạy tay: ~/.config/hypr/scripts/sysstat.py daemon)."
                )
            else:
                self.chart_hint.set_text(
                    "Rê chuột lên biểu đồ để xem giá trị từng thời điểm · mẫu 5 giây (24 giờ = trung bình phút) · "
                    "Tab: đổi dạng"
                )
            for area in self.areas.values():
                area.queue_draw()
            return
        self._show_numbers(self.data)

    def _draw(self, key, widget, ctx):
        ch = self.charts
        if ch is None:
            return False
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        style = "pixel" if self.pixel else "flat"
        if key == "screen":
            week = self.data.get("week") or []
            total = sum(sec for _lab, sec in week)
            ch.bar_chart(
                ctx,
                w,
                h,
                [(lab, sec / 3600) for lab, sec in week],
                color=ch.rgb(C_SCREEN),
                style=style,
                title="SCREEN TIME" if self.pixel else "Thời gian dùng máy · 7 ngày",
                subtitle=("tổng " + ch.fmt_dur_short(total)) if total else "chưa có dữ liệu",
                value_fmt=lambda v: ch.fmt_dur_short(v * 3600) if v else "",
            )
            return False
        pts = self.data.get("hist") or []
        span = dict((r[0], r[2]) for r in RANGES)[self.range]
        t1 = time.time()
        t0 = t1 - span
        step = 60 if self.range == "24h" else 5

        def series(field, color, label, fill=False):
            return {"label": label, "color": ch.rgb(color), "fill": fill, "points": with_gaps(pts, field, step)}

        spec = {
            "cpu": ([series("cpu", C_CPU, "CPU", True)], 0, 100, "CPU", lambda v: f"{v:.0f}%"),
            "temp": ([series("temp", C_TMP, "TMP", True)], 30, 100, "NHIỆT ĐỘ CPU", lambda v: f"{v:.0f}°C"),
            "ram": ([series("ram", C_RAM, "RAM", True)], 0, 100, "RAM", lambda v: f"{v:.0f}%"),
            "net": (
                [series("down", C_DOWN, "↓ tải về", True), series("up", C_UP, "↑ gửi đi")],
                0,
                None,
                "MẠNG",
                lambda v: ch.fmt_rate(v) + "/s",
            ),
        }[key]
        ser, lo, hi, title, fmt = spec
        ch.metric_card(
            ctx,
            w,
            h,
            ser,
            t0=t0,
            t1=t1,
            y_min=lo,
            y_max=hi,
            style=style,
            title=title,
            fmt=fmt,
            cursor_x=self.cursor.get(key),
        )
        return False

    def _show_numbers(self, d):
        def stat(key, text, level=None, frac=None):
            b, v, bar = self.h_stats[key]
            v.set_text(text)
            set_cls(b, "warn", level == "warn")
            set_cls(b, "crit", level == "crit")
            set_cls(b, "off", level == "off")
            if bar is not None and frac is not None:
                bar.set_value(round(max(0.0, min(1.0, frac)) * 10))

        h = d.get("hud") or {}
        if h:
            cpu = h.get("cpu", 0)
            stat("cpu", f"{cpu:.0f}%", "crit" if cpu >= 90 else "warn" if cpu >= 70 else None, cpu / 100)
            used = 100 - h.get("mp", 0)
            tot_gb = h.get("mem_tot", 0) / 1048576
            stat(
                "ram",
                f"{used:.0f}%·{tot_gb:.0f}G",
                "crit" if used >= 92 else "warn" if used >= 80 else None,
                used / 100,
            )
            t = h.get("temp")
            stat(
                "temp",
                "—" if t is None else f"{t:.0f}°C",
                None if t is None else "crit" if t >= 90 else "warn" if t >= 80 else None,
                None if t is None else (t - 30) / 70,
            )
            down, upr = h.get("net", (0, 0))
            stat("net", f"{self.hud.human_rate(down)} ↓  {self.hud.human_rate(upr)} ↑")
            hours, rem = divmod(int(h.get("uptime", 0)), 3600)
            stat("uptime", f"{rem // 60} phút" if not hours else f"{hours} giờ {rem // 60:02d}")
        text, level = d.get("health") or ("chưa cài", None)
        stat("health", text, level)
        wifi, bt = d.get("wifi") or {}, d.get("bt") or {}
        if not wifi.get("enabled"):
            stat("l-wifi", "Đã tắt", "off")
        else:
            stat("l-wifi", wifi.get("ssid") or "Chưa kết nối", None if wifi.get("ssid") else "off")
        conn = next((x for x in bt.get("devices", []) if x.get("paired") and x.get("connected")), None)
        stat(
            "l-bt",
            conn["name"] if conn else ("Bật · chưa nối" if bt.get("powered") else "Đã tắt"),
            None if conn else "off",
        )
        bat = d.get("bat") or {}
        power = POWER_NAME.get(d.get("power"), d.get("power") or "")
        if bat.get("present") and bat.get("percent") is not None:
            pct = bat["percent"]
            chg = {"charging": " · sạc", "full": " · đầy"}.get(bat.get("state"), "")
            low = bat.get("state") not in ("charging", "full") and pct <= 20
            stat("l-bat", f"{pct}%{chg} · {power}".rstrip(" ·"), "crit" if low else None)
        else:
            stat("l-bat", power or "Không có pin")

        scr = d.get("screen") or {}
        total = int(scr.get("total") or 0)
        self.scr_total.set_text(fmt_dur(total) if total else "chưa có dữ liệu")
        apps = scr.get("apps") or []
        for i, (row, name, bar, val) in enumerate(self.scr_rows):
            if i < len(apps) and total:
                cls, sec = apps[i][0], int(apps[i][1])
                name.set_text(app_label(cls))
                bar.set_value(sec / total)
                val.set_text(fmt_dur(sec))
                row.set_no_show_all(False)
                row.show_all()
            else:
                row.hide()


# ------------------------------------------------------------------ selftest
def selftest():
    import tempfile

    import fake_backends

    global STATE_FILE, SYSSTAT_FILE
    old = STATE_FILE, SYSSTAT_FILE
    with tempfile.TemporaryDirectory() as td:
        STATE_FILE = os.path.join(td, "hub-stats")
        SYSSTAT_FILE = os.path.join(td, "sysstat.json")
        now = time.time()
        fine = [
            {"t": int(now - 600 + i * 5), "cpu": 20 + i % 30, "ram": 40.0, "temp": None if i == 7 else 55.0,
             "down": 1000 * i, "up": 200, "bat": 90}
            for i in range(120)
        ]  # fmt: skip
        with open(SYSSTAT_FILE, "w") as f:
            json.dump({"v": 1, "interval": 5, "fine": fine, "coarse": fine[::12]}, f)
        assert len(load_history("15m", now)) == 120 and load_history("1h", now)
        assert load_history("1h", now, os.path.join(td, "khong-co.json")) is None
        write_state("numbers", "24h")
        assert read_state() == ("numbers", "24h")
        assert with_gaps([{"t": 0, "cpu": 1}, {"t": 5, "cpu": 2}, {"t": 100, "cpu": 3}], "cpu", 5) == [
            (0, 1),
            (5, 2),
            (10, None),
            (100, 3),
        ]
        assert len(screen_days(7)) == 7 and fmt_dur(3720) == "1 giờ 02" and app_label("com.x.Discord") == "Discord"
        for pixel in (False, True):
            hub = FakeHub(pixel=pixel)
            hub.be = fake_backends
            page = Page(hub)
            win = Gtk.OffscreenWindow()
            win.add(page.widget)
            win.set_size_request(540, 600)
            win.show_all()
            for mode in ("chart", "numbers"):
                page.set_mode(mode)
                for rng in ("15m", "1h", "24h"):
                    page.set_range(rng)
                    page.show(page.load())
                    while Gtk.events_pending():
                        Gtk.main_iteration_do(False)
            page.on_enter("chart")
            assert page.mode == "chart"
            win.destroy()
            print(f"  {'pixel' if pixel else 'phẳng'}: ok")
    STATE_FILE, SYSSTAT_FILE = old
    print("hub_stats.py selftest OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    print(__doc__.strip())
