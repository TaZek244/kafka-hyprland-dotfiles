"""hub_ui.py — tiện ích dùng chung cho popup Kafka Hub (control-popup.py) và các tab hub_*.py.

KAFKA HUB = MỘT popup duy nhất cho mọi nút của Waybar, chia tab:
    home · wifi · bluetooth · audio · vpn · calendar · system
control-popup.py <tab>[:<trang con>]  (vd `control-popup.py system:boot`) — chưa mở thì mở đúng tab, đang mở cùng
tab thì đóng, tab khác thì chuyển. Tab home/wifi/bluetooth/audio nằm trong control-popup.py; các tab còn lại là
MODULE RIÊNG hub_<tab>.py theo giao diện dưới (thiếu file / lỗi import thì tab tự ẩn, hub vẫn chạy).

GIAO DIỆN MỘT MODULE TAB (hub_vpn.py, hub_calendar.py, hub_system.py):
    TITLE = "Lịch"            # tiêu đề bản phẳng (có dấu)
    PX_TITLE = "CALENDAR"      # dải tiêu đề bản pixel: CHỮ HOA ASCII không dấu (font pixel không có dấu)
    REFRESH_MS = 60000         # chu kỳ hub gọi load()/show() khi tab đang mở; 0 = không tự làm mới
    CSS = "..."                # CSS bản phẳng, chọn theo lớp riêng (.cal-…, .vpn-…) để không đè tab khác
    def px_css(kt) -> str      # (tuỳ chọn) CSS thêm khi theme pixel; kt = module kafka_theme (kt.CARD, kt.CARD_HOVER,
                               #   kt.CARD_ON, kt.CARD_FLAT, kt.PINK_FG, kt.DIM, kt.EDGE…); viền vuông, không bo
    class Page:
        def __init__(self, hub)   # dựng widget, gán self.widget (Gtk.Box dọc); KHÔNG gọi lệnh chậm ở đây
        def load(self)            # chạy ở LUỒNG PHỤ: đọc dữ liệu (lệnh, file), KHÔNG đụng GTK; trả dữ liệu
        def show(self, data)      # luồng GTK: vẽ dữ liệu; chỉ dựng lại danh sách khi dữ liệu đổi (tránh nháy)
        def on_enter(self, arg)   # (tuỳ chọn) tab vừa hiện; arg = trang con từ dòng lệnh hoặc None
        def on_key(self, ev)      # (tuỳ chọn) phím khi tab đang mở; True = đã xử lý (Esc do hub lo)
        def busy(self)            # (tuỳ chọn) True = đừng tự làm mới (đang gõ, đang kéo)
    def selftest() -> int         # dựng Page với FakeHub (dưới đây) cho CẢ phẳng lẫn pixel, gọi load/show, in "ok"

Hub truyền vào Page: hub.pixel (bool), hub.bg(fn, *a, done=cb) (chạy fn ở luồng phụ, cb(kết quả) ở luồng GTK),
hub.act(fn, *a, then=cb, status=label) (hành động rồi tự làm mới tab), hub.refresh(force=True), hub.go(tab, arg=None),
hub.close(), hub.make_switch(), hub.set_switch(sw, on) (đặt mà không bắn tín hiệu), hub.make_slider(lo, hi, cb),
hub.set_slider(s, v). Khung rộng PANEL_W (520px); nội dung dài thì tự bọc Gtk.ScrolledWindow (cao tối đa ~560px).
Lớp CSS dùng chung sẵn có: title, sub, section, row, row.active, status, error, icon, flat-icon (nút icon).
"""
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk  # noqa: E402

# Glyph Nerd Font (ghi bằng mã, không dán ký tự)
G = {
    "wifi": "\U000f0928",
    "wifi_off": "\U000f092e",
    "wifi_lv": ("\U000f091f", "\U000f0922", "\U000f0925", "\U000f0928"),
    "bt": "\U000f00af",
    "bt_off": "\U000f00b2",
    "bt_on": "\U000f00b1",
    "headphones": "\U000f02cb",
    "headset": "\U000f02ce",
    "mouse": "\U000f037d",
    "keyboard": "\U000f030c",
    "phone": "\U000f03f2",
    "speaker": "\U000f04c3",
    "mic": "\U000f036c",
    "dnd": "\U000f009b",
    "idle": "\U000f0176",
    "saver": "\U000f0f86",
    "balanced": "\U000f0f85",
    "perf": "\U000f04c5",
    "vol": "\U000f057e",
    "mute": "\U000f075f",
    "bright": "\U000f00e0",
    "bat": "\U000f0079",
    "bat_chg": "\U000f0084",
    "lock": "\U000f033e",
    "refresh": "\U000f0450",
    "next": "\U000f0142",
    "back": "\U000f0141",
    "check": "\U000f012c",
}


def lbl(text="", cls=None, xalign=0.0, ellipsize=False):
    w = Gtk.Label(label=text, xalign=xalign)
    if ellipsize:
        from gi.repository import Pango

        w.set_ellipsize(Pango.EllipsizeMode.END)
        w.set_max_width_chars(24)
    for c in (cls or "").split():
        w.get_style_context().add_class(c)
    return w


def status_lbl():
    """Dòng trạng thái: tự ẩn khi rỗng (khỏi chiếm chỗ ở đáy khung)."""
    w = lbl("", "status")
    w.set_line_wrap(True)
    w.set_no_show_all(True)
    w.connect("notify::label", lambda l, _p: l.set_visible(bool(l.get_text())))
    return w


def add_cls(widget, *classes):
    for c in classes:
        widget.get_style_context().add_class(c)
    return widget


def set_cls(widget, cls, on):
    ctx = widget.get_style_context()
    (ctx.add_class if on else ctx.remove_class)(cls)


def clear(box):
    for c in box.get_children():
        box.remove(c)
        c.destroy()


def wifi_glyph(strength):
    s = strength or 0
    return G["wifi_lv"][0 if s < 25 else 1 if s < 50 else 2 if s < 75 else 3]


def bt_glyph(icon):
    icon = icon or ""
    if "headset" in icon:
        return G["headset"]
    if "headphone" in icon or icon.startswith("audio"):
        return G["headphones"]
    if "mouse" in icon:
        return G["mouse"]
    if "keyboard" in icon:
        return G["keyboard"]
    if "phone" in icon:
        return G["phone"]
    return G["bt"]


class FakeHub:
    """Hub giả cho selftest của module tab: chạy mọi việc đồng bộ, không cần cửa sổ."""

    def __init__(self, pixel=False):
        self.pixel = pixel
        self.page = None
        self.closed = False

    def bg(self, fn, *args, done=None):
        res = fn(*args)
        if done:
            done(res)

    def act(self, fn, *args, then=None, status=None):
        res = fn(*args)
        if then:
            then(res)
        return res

    def refresh(self, force=False):
        pass

    def go(self, page, arg=None):
        self.page = (page, arg)

    def close(self):
        self.closed = True

    def make_switch(self):
        return Gtk.Switch()

    def set_switch(self, sw, on):
        sw.set_active(bool(on))

    def make_slider(self, lo, hi, cb):
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 1)
        s.set_draw_value(False)
        return s

    def set_slider(self, s, value):
        s.set_value(value)
