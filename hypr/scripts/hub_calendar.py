#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Tab Lịch của Kafka Hub: đồng hồ, lịch dương và lịch âm Việt Nam."""

import calendar
import datetime as dt
import os
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
try:
    import lunar_vn
except Exception:  # Lịch dương vẫn hoạt động nếu mô-đun âm lịch bị thiếu.
    lunar_vn = None

from hub_ui import FakeHub, add_cls, clear  # noqa: E402
import palette

TITLE = "Lịch"
PX_TITLE = "CALENDAR"
REFRESH_MS = 1000

WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
HEAD = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]

CSS = (
    palette.gtk_defines()
    + """
.cal-page { min-width: 480px; }
.cal-clock { font-size: 30pt; font-weight: 800; color: @text; }
.cal-date { font-size: 11pt; }
.cal-lunar { font-size: 10pt; color: @gold; }
.cal-sep { min-height: 1px; background-color: alpha(@accent, 0.35); margin: 4px 0; }
.cal-nav { padding: 2px 10px; border: 1px solid @px_line; border-radius: 999px;
           background-image: none; background-color: rgba(58, 21, 48, 0.55); box-shadow: none; }
.cal-nav:hover { background-color: @accent; border-color: @accent; }
.cal-month { font-size: 12pt; font-weight: 800; }
.cal-head { font-size: 9pt; color: @dim; }
.cal-head.sun { color: @accent_fg; }
.cal-day { min-width: 56px; min-height: 45px; padding: 0; border: 1px solid transparent;
           border-radius: 12px; background-image: none; background-color: transparent; box-shadow: none; }
.cal-day:hover { background-color: @accent; border-color: @accent; }
.cal-day .cal-num { font-size: 11pt; }
.cal-day .cal-lun { font-size: 7pt; color: @dim; }
.cal-day .cal-lun.first { color: @gold; }
.cal-day.sun .cal-num { color: @accent_fg; }
.cal-day.other .cal-num, .cal-day.other .cal-lun { color: #5a4a66; }
.cal-day.picked { border-color: @accent; }
.cal-day.today { background-color: @accent; border-color: @gold; }
.cal-day.today .cal-num, .cal-day.today .cal-lun { color: @on_accent; }
.cal-foot { font-size: 9pt; color: @dim; }
"""
)


def lunar_text(day):
    if not lunar_vn:
        return ""
    try:
        return lunar_vn.lunar_label(day.day, day.month, day.year)
    except Exception:
        return ""


def lunar_small(day):
    """Trả về chữ âm lịch nhỏ dưới ô và cờ mùng một."""
    if not lunar_vn:
        return "", False
    try:
        lunar_day, lunar_month, _lunar_year, leap = lunar_vn.solar_to_lunar(day.day, day.month, day.year)
    except Exception:
        return "", False
    if lunar_day == 1:
        return f"1/{lunar_month}{'N' if leap else ''}", True
    return str(lunar_day), False


def _month_data(view, today, picked):
    days = []
    for week in calendar.Calendar(firstweekday=0).monthdatescalendar(view.year, view.month):
        days.extend(
            {
                "day": day,
                "other": day.month != view.month,
                "today": day == today,
                "sunday": day.weekday() == 6,
                "picked": day == picked,
                "lunar": lunar_small(day),
            }
            for day in week
        )
    return days


class Page:
    def __init__(self, hub):
        self.hub = hub
        self.view = dt.date.today().replace(day=1)
        self.picked = None
        self._month_key = None
        self._scroll_acc = 0.0

        self.widget = add_cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), "cal-page")
        self.clock_lbl = add_cls(Gtk.Label(xalign=0.5), "cal-clock")
        self.widget.pack_start(self.clock_lbl, False, False, 0)
        self.date_lbl = add_cls(Gtk.Label(xalign=0.5), "cal-date")
        self.widget.pack_start(self.date_lbl, False, False, 0)
        self.lunar_lbl = add_cls(Gtk.Label(xalign=0.5), "cal-lunar")
        self.widget.pack_start(self.lunar_lbl, False, False, 0)

        sep = add_cls(Gtk.Box(), "cal-sep")
        self.widget.pack_start(sep, False, False, 4)
        nav = Gtk.Box(spacing=8)
        self.month_lbl = add_cls(Gtk.Label(xalign=0.0, hexpand=True), "cal-month")
        nav.pack_start(self.month_lbl, True, True, 4)
        prev_button = self._button("‹")
        next_button = self._button("›")
        today_button = self._button("Hôm nay")
        prev_button.connect("clicked", lambda *_: self.shift(-1))
        next_button.connect("clicked", lambda *_: self.shift(1))
        today_button.connect("clicked", lambda *_: self.go_today())
        nav.pack_start(prev_button, False, False, 0)
        nav.pack_start(next_button, False, False, 0)
        nav.pack_start(today_button, False, False, 0)
        self.widget.pack_start(nav, False, False, 2)

        self.grid = Gtk.Grid(column_spacing=2, row_spacing=2, halign=Gtk.Align.CENTER)
        self.grid_event = Gtk.EventBox()
        self.grid_event.add(self.grid)
        self.grid_event.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.grid_event.connect("scroll-event", self.on_scroll)
        self.widget.pack_start(self.grid_event, False, False, 0)
        self.foot_lbl = add_cls(Gtk.Label(xalign=0.5), "cal-foot")
        self.foot_lbl.set_line_wrap(True)
        self.widget.pack_start(self.foot_lbl, False, False, 2)

    @staticmethod
    def _button(text):
        button = add_cls(Gtk.Button(label=text), "cal-nav")
        button.set_relief(Gtk.ReliefStyle.NONE)
        return button

    def load(self):
        """Tính dữ liệu ngoài luồng; không truy cập widget GTK ở đây."""
        now = dt.datetime.now()
        today = now.date()
        picked = self.picked
        view = self.view
        return {
            "now": now,
            "today": today,
            "view": view,
            "picked": picked,
            "month": _month_data(view, today, picked),
            "lunar": lunar_text(today),
            "picked_lunar": lunar_text(picked) if picked else "",
        }

    def show(self, data):
        now = data["now"]
        self.clock_lbl.set_text(now.strftime("%H:%M:%S"))
        self.date_lbl.set_text(f"{WEEKDAYS[now.weekday()]}, {now.day} tháng {now.month}, {now.year}")
        lunar = data["lunar"]
        self.lunar_lbl.set_text(f"Âm lịch: {lunar}" if lunar else "")
        self.lunar_lbl.set_visible(bool(lunar))

        key = (data["view"], data["today"], data["picked"])
        if key != self._month_key:
            self._month_key = key
            self._build_month(data)

    def _build_month(self, data):
        clear(self.grid)
        view = data["view"]
        self.month_lbl.set_text(f"Tháng {view.month}, {view.year}")
        for column, text in enumerate(HEAD):
            label = add_cls(Gtk.Label(label=text), "cal-head")
            if column == 6:
                add_cls(label, "sun")
            self.grid.attach(label, column, 0, 1, 1)
        for index, item in enumerate(data["month"]):
            self.grid.attach(self._day_button(item), index % 7, index // 7 + 1, 1, 1)
        self.grid.show_all()
        self._update_footer(data["picked"], data["picked_lunar"])

    def _day_button(self, item):
        day = item["day"]
        button = add_cls(Gtk.Button(), "cal-day")
        button.set_relief(Gtk.ReliefStyle.NONE)
        for enabled, name in (
            (item["other"], "other"),
            (item["today"], "today"),
            (item["sunday"], "sun"),
            (item["picked"], "picked"),
        ):
            if enabled:
                add_cls(button, name)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, valign=Gtk.Align.CENTER)
        box.pack_start(add_cls(Gtk.Label(label=str(day.day)), "cal-num"), False, False, 0)
        small, first = item["lunar"]
        if small:
            lunar = add_cls(Gtk.Label(label=small), "cal-lun")
            if first:
                add_cls(lunar, "first")
            box.pack_start(lunar, False, False, 0)
        button.add(box)
        button.connect("clicked", lambda *_: self.pick(day))
        return button

    def _update_footer(self, picked, picked_lunar):
        if not picked:
            self.foot_lbl.set_text("Cuộn chuột hoặc ‹ › để đổi tháng · chọn một ngày để xem chi tiết")
            return
        solar = f"{WEEKDAYS[picked.weekday()]}, ngày {picked.day} tháng {picked.month} năm {picked.year}"
        self.foot_lbl.set_text(f"{solar} · {picked_lunar}" if picked_lunar else solar)

    def _request_refresh(self):
        self.hub.refresh(force=True)  # hub đánh số lần tải: kết quả cũ về muộn bị bỏ

    def pick(self, day):
        self.picked = None if self.picked == day else day
        if day.month != self.view.month or day.year != self.view.year:
            self.view = day.replace(day=1)
        self._request_refresh()

    def shift(self, amount):
        month = self.view.month + amount
        year = self.view.year + (month - 1) // 12
        self.view = dt.date(year, (month - 1) % 12 + 1, 1)
        self._request_refresh()

    def go_today(self):
        self.view = dt.date.today().replace(day=1)
        self.picked = None
        self._request_refresh()

    def on_scroll(self, _widget, event):
        if event.direction == Gdk.ScrollDirection.UP:
            self.shift(-1)
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.shift(1)
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            _ok, _dx, dy = event.get_scroll_deltas()
            self._scroll_acc += dy
            if abs(self._scroll_acc) >= 1.0:
                self.shift(1 if self._scroll_acc > 0 else -1)
                self._scroll_acc = 0.0
        return True

    def on_key(self, event):
        key = event.keyval
        if key == Gdk.KEY_Left:
            self.shift(-1)
        elif key == Gdk.KEY_Right:
            self.shift(1)
        elif key in (Gdk.KEY_Home, Gdk.KEY_t):
            self.go_today()
        else:
            return False
        return True

    def on_enter(self, _arg):
        self.view = dt.date.today().replace(day=1)
        self.picked = None  # hub tự refresh ngay sau on_enter


def px_css(kt):
    return f"""
.cal-clock {{ font-family: \"{kt.PIXEL_FONT}\"; font-size: 42px; font-weight: normal; }}
.cal-day {{ min-width: 56px; min-height: 45px; border-radius: 0; background-color: transparent; border-color: transparent; }}
.cal-day:hover {{ {kt.CARD_HOVER} }}
.cal-day.picked {{ border-color: transparent; box-shadow: inset 0 0 0 1px @px_pinkfg, inset 0 0 0 2px {kt.EDGE}; }}
.cal-day.today {{ {kt.CARD_ON} }}
.cal-nav {{ {kt.CARD} }}
.cal-nav:hover {{ {kt.CARD_HOVER} }}
.cal-date, .cal-lunar, .cal-month, .cal-foot {{ color: {kt.TEXT}; }}
.cal-head, .cal-day .cal-lun, .cal-foot {{ color: {kt.DIM}; }}
.cal-lunar, .cal-day .cal-lun.first {{ color: {kt.PINK_FG}; }}
.cal-head.sun, .cal-day.sun .cal-num {{ color: #ff9aae; }}
.cal-day.other .cal-num, .cal-day.other .cal-lun {{ color: #55486a; }}
"""


def selftest():
    try:
        ok, _argv = Gtk.init_check([])
    except Exception:
        ok = False
    if not ok or not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        print("selftest bỏ qua: không có display")
        return 0
    try:
        for pixel in (False, True):
            hub = FakeHub(pixel=pixel)
            page = Page(hub)
            page.load()
            page.show(page.load())
        print("selftest hub_calendar: ok")
        return 0
    except Exception as exc:
        print(f"selftest hub_calendar: lỗi: {exc}")
        return 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        raise SystemExit(selftest())
