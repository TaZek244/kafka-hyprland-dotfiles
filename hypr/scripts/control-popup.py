#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""control-popup.py — KAFKA HUB: MỘT popup cho mọi nút của Waybar, chia tab.
Dùng: control-popup.py [<tab>[:<trang con>]] [--fake]  tab: home settings wifi bluetooth audio vpn calendar system
  (tên cũ "main" = home). Chưa mở -> mở đúng tab. Đang mở cùng tab (hoặc không ghi tab) -> đóng. Đang mở tab khác ->
  chuyển tab (ghi $XDG_RUNTIME_DIR/kafka-control-popup.page + SIGUSR1). Pid ở $XDG_RUNTIME_DIR/kafka-control-popup.pid.
  Mở hub thì đóng các popup cũ còn mở (lịch, nhạc) để chỉ có MỘT popup. --selftest: dựng mọi tab bằng dữ liệu giả.
Tab home/settings/wifi/bluetooth/audio ở file này; vpn/calendar/system là module hub_<tab>.py (giao diện: xem hub_ui.py;
thiếu/lỗi thì tab tự ẩn). Home = thẻ nhân vật (LV = giờ máy chạy + 1, EXP = phút trong giờ, HP = pin, MP = ổ đĩa /
còn trống — cùng số liệu với HUD hud.py), bảng chỉ số, ô kết nối/thiết bị (bấm = sang tab đó). Cài đặt nhanh
là tab riêng "settings". Thanh tab = MỘT CỘT dọc bên trái khung.
Cửa sổ OVERLAY trong suốt phủ cả màn hình: bấm ra ngoài khung = đóng; Esc ở tab khác = về Home, ở Home = đóng;
Alt+1..8 = nhảy tab. Khung ở TRÊN-GIỮA màn hình, ngay dưới đồng hồ của thanh trên (POP_TOP).
Dữ liệu: control_backends.py (libnm/nmcli, D-Bus bluez, pactl, brightnessctl, powerprofilesctl, dunstctl, fcitx5).
Mọi lệnh backend chạy ở luồng phụ, kết quả về luồng GTK bằng GLib.idle_add. Làm mới định kỳ tab đang xem nhưng
KHÔNG khi đang kéo thanh trượt hay đang gõ mật khẩu; danh sách chỉ vẽ lại khi dữ liệu đổi.
"""

import importlib
import json
import os
import signal
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")  # thiếu dòng này PyGObject có thể nạp nhầm Gdk 4
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import GLib, Gtk, Gdk, GtkLayerShell  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from hub_ui import G, add_cls, bt_glyph, clear, lbl, set_cls, status_lbl, wifi_glyph  # noqa: E402
import palette

RUNDIR = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
HERE = os.path.dirname(os.path.realpath(__file__))
PIDFILE = os.path.join(RUNDIR, "kafka-control-popup.pid")
PAGEFILE = os.path.join(RUNDIR, "kafka-control-popup.page")
# (khoá, glyph, nhãn trên thanh tab, tiêu đề pixel). Tab module (hub_<khoá>.py) thiếu thì bị bỏ.
TABS = (
    ("home", "\U000f02dc", "Home", "HOME"),
    ("stats", "\U000f0128", "Thống kê", "STATS"),
    ("settings", "\U000f0493", "Cài đặt", "SETTINGS"),
    ("wifi", "\U000f0928", "Wi-Fi", "WI-FI"),
    ("bluetooth", "\U000f00af", "Bluetooth", "BLUETOOTH"),
    ("audio", "\U000f057e", "Âm thanh", "AUDIO"),
    ("vpn", "\U000f0582", "VPN", "VPN"),
    ("calendar", "\U000f00ed", "Lịch", "CALENDAR"),
    ("system", "\U000f05f6", "Hệ thống", "SYSTEM"),
)
MODULE_TABS = ("stats", "vpn", "calendar", "system")
PAGES = tuple(t[0] for t in TABS)
ALIASES = {"main": "home"}
OTHER_POPUPS = {"kafka-media-popup.pid": b"media-popup.py"}  # popup cũ: đóng khi hub mở (chỉ MỘT popup)

# Góc khung: thanh trên cao 40 (gắn sát mép) + khe 8; dock rộng 48 + khe 8. Đổi Waybar thì đo lại.
POP_TOP = 48  # mép trên khung: ngay dưới thanh trên (cao 40) + khe 8px
BAR_H, DOCK_W = 40, 48  # vùng của Waybar: chuột ở đây lọt xuống Waybar (xem _pass_bars)
PANEL_W = 720  # cột tab (SIDE_W) + nội dung ~540; cố định cho mọi trang, đổi trang không nhảy bề rộng
SIDE_W = 150  # cột tab bên trái: icon + tên
PILL_W = 72  # ô ON/OFF/giá trị ở cột phải (bản pixel): rộng cố định để thẳng cột
REFRESH_MS = {"home": 2000, "settings": 2000, "wifi": 5000, "bluetooth": 2500, "audio": 2000}

G_NIGHT = "\U000f0594"  # nf-md-weather_night: lọc ánh sáng xanh (nightlight.sh / hyprsunset)


def night_on(d):
    return bool((d.get("night") or {}).get("enabled"))


def night_text(d):
    n = d.get("night") or {}
    if not n.get("installed", True):
        return "Chưa cài hyprsunset"
    return f"{n.get('temp', 4000)}K" if n.get("enabled") else "Tắt"


POWER_NAME = {
    "power-saver": ("Tiết kiệm", G["saver"]),
    "balanced": ("Cân bằng", G["balanced"]),
    "performance": ("Hiệu năng", G["perf"]),
}

CSS = (
    palette.gtk_defines()
    + """
/* ĐỒNG BỘ với waybar/style.css: màu nhấn = màu khối Kafka @accent (chữ trắng 4.5:1), chữ màu Kafka trên nền
   tối = @accent_fg. Ô tắt = xám trung tính (để popup không ngập hồng), ô bật = nền Kafka đặc + chữ trắng. */
* { font-family: "Adwaita Sans", "FiraCode Nerd Font"; font-feature-settings: "tnum"; color: @on_accent; font-size: 11.5pt; font-weight: 600; }
/* chữ: Adwaita Sans — FiraCode thiếu ế/ồ/ấ… dựng sẵn, HarfBuzz tách thành ê + dấu sắc rời đè lên dấu mũ (mất dấu); glyph Nerd rơi về FiraCode. Đậm 600: bản 500 bị chê "mờ" */
window { background: transparent; }
.panel { padding: 14px; border: 1px solid alpha(@shine, 0.12); border-radius: 16px; background-color: alpha(@bg_solid, 0.98); }
.title { font-size: 14.5pt; font-weight: 800; }
.sub { color: @text; font-size: 10pt; font-weight: 600; }
.icon { font-family: "FiraCode Nerd Font Propo"; font-size: 18pt; } /* fontlint: ascii — chỉ vẽ icon Nerd Font */
.section { color: @accent_fg; font-weight: 800; font-size: 10pt; margin-top: 6px; }
.error { color: @crit; font-size: 10pt; }
.status { color: @text; font-size: 10pt; }

button { background-image: none; background-color: transparent; border: none; border-radius: 10px;
         box-shadow: none; padding: 4px 8px; transition: background-color 150ms ease, box-shadow 150ms ease; }
button:hover { background-color: alpha(@shine, 0.14); box-shadow: inset 0 0 0 1px alpha(@shine, 0.20); }
button.flat-icon { padding: 2px 8px; }
button.flat-icon label { font-family: "FiraCode Nerd Font Propo"; font-size: 16pt; color: @text; } /* fontlint: ascii — nút icon phẳng, chỉ chứa glyph Nerd Font */

/* Ô cài đặt nhanh: tắt = xám nhạt chữ sáng; bật = nền sáng trung tính chữ tối */
.tile { border-radius: 14px; background-color: alpha(@shine, 0.09); }
.tile .icon { color: @text; }
.tile.on { background-color: @accent; }
.tile.on label, .tile.on button.flat-icon label { color: @on_accent; }
.tile.on .sub { color: @text; }
.tile.on .icon { color: @on_accent; }
.tile button { border-radius: 14px; min-height: 56px; }
.tile button:hover { background-color: alpha(@shine, 0.10); box-shadow: inset 0 0 0 1px alpha(@shine, 0.18); }
.tile.on button:hover { background-color: alpha(@shine, 0.12); box-shadow: inset 0 0 0 1px alpha(@shine, 0.25); }
.tile button.half-right { border-radius: 0 14px 14px 0; border-left: 1px solid alpha(@shine, 0.18); padding: 0 6px; }
.tile button.half-left { border-radius: 14px 0 0 14px; }
.tile .name { font-weight: 800; }
.tile .sub { font-size: 9.5pt; }

.row { border-radius: 10px; background-color: alpha(@shine, 0.07); padding: 6px 8px; min-height: 32px; }
.row:hover { background-color: alpha(@shine, 0.14); box-shadow: inset 0 0 0 1px alpha(@shine, 0.20); }
.row.active { background-color: alpha(@accent, 0.40); box-shadow: inset 3px 0 0 0 @accent_fg; }
.row.active .icon { color: @on_accent; }
.row .sub { font-size: 9.5pt; }

scale { padding: 0; }
scale trough { min-height: 6px; background-color: alpha(@shine, 0.14); border: none; border-radius: 4px; }
scale highlight { min-height: 6px; background-color: @accent; background-image: none; border: none; border-radius: 4px; }
scale slider { min-width: 16px; min-height: 16px; margin: -5px; border-radius: 50%; background-color: @on_accent;
               background-image: none; border: none; box-shadow: none; }
scale slider:hover { background-color: #ffe6f1; }
switch { background-color: alpha(@shine, 0.16); border: none; border-radius: 12px; background-image: none; }
switch:checked { background-color: @accent; }
switch slider { background-color: @on_accent; border-radius: 50%; background-image: none; border: none; }
entry { background-color: alpha(@shine, 0.08); border: 1px solid transparent; border-radius: 8px; color: @text; padding: 4px 8px; }
entry:focus { border-color: @accent_fg; }
scrolledwindow, viewport { background: transparent; border: none; }
/* thanh tab */
.tabbar { padding-right: 10px; border-right: 1px solid alpha(@shine, 0.10); }
button.tab { padding: 8px 10px; border-radius: 10px; }
button.tab .tab-icon { font-family: "FiraCode Nerd Font Propo"; font-size: 14pt; color: @dim; } /* fontlint: ascii — chỉ vẽ icon Nerd Font của tab */
button.tab .tab-name { font-size: 10.5pt; font-weight: 700; color: @dim; }
button.tab .tab-key { font-size: 8pt; color: @faint; }
button.tab.on .tab-key { color: #f6c6dc; }
button.tab.on { background-color: @accent; }
button.tab.on .tab-icon, button.tab.on .tab-name { color: @on_accent; }
/* Home: thẻ nhân vật + ô chỉ số */
.hero { padding: 10px; border-radius: 14px; background-color: alpha(@shine, 0.07); }
.hero-face { border-radius: 10px; box-shadow: inset 0 0 0 2px @accent_fg; padding: 2px; }
.hero-name { font-size: 16pt; font-weight: 800; }
.hero-sub { font-size: 9pt; color: #a091b1; }
.home-sec { color: #a091b1; font-size: 8.5pt; font-weight: 800; letter-spacing: 1px; margin: 2px 0 2px 2px; }
.home-box { padding: 8px; border-radius: 14px; background-color: alpha(@shine, 0.04); }
.stat-abbr { font-size: 9.5pt; font-weight: 800; color: @dim; }
button.stat-row .stat-val { font-size: 10.5pt; }
button.slot-row { padding: 5px 8px; }
.slot-icon { border-radius: 10px; background-color: alpha(@shine, 0.08); }
levelbar.stat-bar trough { min-height: 8px; background: none; }
levelbar.stat-bar block { margin: 0 1px; border-radius: 2px; min-width: 6px; }
levelbar.stat-bar block.empty { background-color: alpha(@shine, 0.10); }
levelbar.stat-bar block.filled { background-color: @accent; }
button.stat.warn levelbar.stat-bar block.filled { background-color: @warn; }
button.stat.crit levelbar.stat-bar block.filled { background-color: @crit; }
button.stat.off .stat-val { color: @faint; }
.hero-lv { font-weight: 800; color: #1a1422; background-color: @px_gold; border-radius: 6px; padding: 0 8px; }
.hero-key { font-family: "FiraCode Nerd Font Propo"; font-size: 12pt; } /* fontlint: ascii — chỉ vẽ icon Nerd Font HP/MP/EXP */
.hero-key.hp { color: #ff9aae; } .hero-key.mp { color: @meter_mp; } .hero-key.exp { color: @px_gold; }
.hero-val { font-size: 9.5pt; color: @text; }
.hero { border-radius: 14px; padding: 0; background: none; }
.hero .hero-name { font-size: 18pt; }
.hero .hero-sub { color: @text; }
.home-card { border-radius: 14px; background-color: alpha(@shine, 0.07); padding: 10px 12px; }
button.clock-card:hover { background-color: alpha(@shine, 0.12); }
.media-art { border-radius: 10px; }
button.media-art-btn { padding: 0; border-radius: 10px; }
.media-title { font-size: 11.5pt; font-weight: 800; }
.media-artist { font-size: 9.5pt; color: @dim; }
.media-state { font-size: 9pt; color: #a091b1; }
.media-state.playing { color: @accent_fg; }
button.media-btn { font-size: 14pt; padding: 2px 8px; }
.home-clock { font-size: 28pt; font-weight: 800; color: @accent_fg; }
.clock-date { font-size: 11pt; font-weight: 700; }
.clock-lunar { font-size: 9pt; color: #a091b1; }
button.qt { border-radius: 14px; background-color: alpha(@shine, 0.07); padding: 6px 4px; }
button.qt:hover { background-color: alpha(@shine, 0.14); box-shadow: inset 0 0 0 1px alpha(@shine, 0.2); }
button.qt.on { background-color: @accent; }
.qt-icon { font-family: "FiraCode Nerd Font Propo"; font-size: 16pt; color: @text; } /* fontlint: ascii — chỉ vẽ icon Nerd Font của ô nút nhanh */
.qt-name { font-size: 9.5pt; font-weight: 700; }
.qt-sub { font-size: 8pt; color: #a091b1; }
button.qt.on .qt-icon, button.qt.on .qt-name { color: @on_accent; }
button.qt.on .qt-sub { color: @text; }
levelbar trough { min-height: 8px; border-radius: 4px; background-color: alpha(@shine, 0.10); border: none; }
levelbar block.filled { border-radius: 4px; border: none; }
levelbar.hp block.filled { background-color: @px_crit; }
levelbar.hp.low block.filled { background-color: #ff3b5c; }
levelbar.mp block.filled { background-color: #7d6cf0; }
levelbar.exp block.filled { background-color: @meter_exp; }
levelbar block.empty { background-color: transparent; border: none; }
button.stat { border-radius: 12px; background-color: alpha(@shine, 0.07); padding: 6px 8px; }
button.stat .icon { font-size: 15pt; color: @accent_fg; }
button.stat .stat-name { font-size: 9pt; color: #a091b1; }
button.stat .stat-val { font-size: 11.5pt; font-weight: 800; }
button.stat.warn .stat-val { color: @warn; } button.stat.crit .stat-val { color: @crit; }
"""
)


def hero_face(size):
    """Chân dung Kafka cắt theo FACE_CROP của HUD (ảnh trong wallpapers/, gitignore) — giữ nét, không pixel hoá."""
    try:
        import hud
        from gi.repository import GdkPixbuf

        x, y, w, h = hud.FACE_CROP
        src = GdkPixbuf.Pixbuf.new_from_file(hud.FACE_SRC)
        sub = src.new_subpixbuf(x, y, min(w, src.get_width() - x), min(h, src.get_height() - y))
        return sub.scale_simple(size, size, GdkPixbuf.InterpType.HYPER)
    except Exception:  # thiếu ảnh / GdkPixbuf lỗi → icon mặc định
        return None


HERO_H, HERO_FACE, HERO_PAD = (150, 96, 22)  # banner Home: cao, cạnh avatar, lề trái avatar
ART = 72  # cạnh ảnh bìa ở thẻ Đang phát
QT_W, QT_H = 104, 74  # ô nút nhanh (lưới 2×3)
QUICK = (  # (khoá, icon, tên, tab chi tiết cho chuột phải) — khoá dùng chung _tile_click của tab Cài đặt
    ("wifi", G["wifi"], "Wi-Fi", "wifi"),
    ("bluetooth", G["bt"], "Bluetooth", "bluetooth"),
    ("idle", G["idle"], "Giữ sáng", None),
    ("night", "\U000f0594", "Lọc xanh", "settings"),
    ("dnd", G["dnd"], "Không phiền", None),
    ("power", G["balanced"], "Nguồn", "settings"),
)


def fmt_mmss(sec):
    sec = int(sec or 0)
    return f"{sec // 60}:{sec % 60:02d}"


G_THEME, G_WALL, G_CURSOR = ("\U000f03d8", "\U000f02e9", "\U000f01bf")  # palette, image, cursor-default
G_ICONS, G_LAYOUT, G_CHART = ("\U000f024b", "\U000f0570", "\U000f0128")  # folder, view-column, chart-line


_GS_CACHE = {}


def _gsetting(key):
    """gsettings org.gnome.desktop.interface <key>, nhớ 30s (Home làm mới 2s/lần)."""
    hit = _GS_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < 30:
        return hit[1]
    _GS_CACHE[key] = (time.monotonic(), _gsetting_now(key))
    return _GS_CACHE[key][1]


def _gsetting_now(key):
    try:
        out = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", key], capture_output=True, text=True, timeout=2
        ).stdout
        return out.strip().strip("'") or None
    except (OSError, subprocess.SubprocessError):
        return None


def profile_info():
    """Lựa chọn cá nhân hoá hiện tại (luồng phụ): giao diện, hình nền, con trỏ, icon, bố cục."""
    state = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kafka")

    def read(name, default):
        try:
            return open(os.path.join(state, name)).read().strip() or default
        except OSError:
            return default

    wall = os.path.realpath(os.path.expanduser("~/.cache/kafka_current_wallpaper"))
    return {
        "theme": read("ui-theme", "flat"),
        "wall": wall if os.path.isfile(wall) else None,
        "cursor": os.environ.get("XCURSOR_THEME") or _gsetting("cursor-theme"),
        "icons": _gsetting("icon-theme"),
        "layout": read("layout-mode", "scroll"),
    }


def close_other_popups():
    """Hub là popup DUY NHẤT: đóng popup nhạc (media-popup.py) nếu đang mở."""
    for name, script in OTHER_POPUPS.items():
        try:
            with open(os.path.join(RUNDIR, name)) as f:
                pid = int(f.read().strip())
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if script in f.read():
                    os.kill(pid, signal.SIGTERM)
        except (OSError, ValueError):
            pass


class ControlPopup(Gtk.Window):
    def __init__(self, be, page, arg=None):
        super().__init__(title="kafka-control")
        self.be = be
        self.dragging = 0  # số thanh trượt đang bị kéo
        self.updating = False  # đang cập nhật công tắc từ dữ liệu -> bỏ qua tín hiệu
        self.loading = set()  # trang đang tải (tránh chồng lệnh)
        self.sig = {}  # chữ ký dữ liệu danh sách đã vẽ
        self.wifi_open = None  # SSID đang mở ô mật khẩu
        self.bt_menu = None  # path thiết bị đang hiện nút "Gỡ"
        self.wifi_menu = None  # SSID đang hiện nút "Quên"
        self.power_cur = None
        self.state = {}
        self.page, self.sub = "home", None
        self.gen = {}
        self.mods, self.mod_pages = {}, {}
        self._load_modules()
        self._build_window()
        self._build_pages()
        self.show_all()
        self.go(page, arg)
        GLib.timeout_add(250, self._tick)
        self._since = 0

    def _load_modules(self):
        """Nạp hub_<tab>.py; lỗi thì in ra stderr và bỏ tab đó (hub vẫn chạy)."""
        import kafka_theme as kt

        css, px = [], []
        for key in MODULE_TABS:
            try:
                mod = importlib.import_module("hub_" + key)
                css.append(getattr(mod, "CSS", ""))
                if hasattr(mod, "px_css"):
                    px.append(mod.px_css(kt))
                self.mods[key] = mod
            except Exception as exc:  # module tab hỏng không được làm hỏng cả hub
                print(f"control-popup: bỏ tab {key}: {exc}", file=sys.stderr)
        self.mod_css, self.mod_px_css = "\n".join(css), "\n".join(px)

    def tabs(self):
        return [t for t in TABS if t[0] not in MODULE_TABS or t[0] in self.mods]

    # ---------- cửa sổ ----------
    def _build_window(self):
        prov = Gtk.CssProvider()
        prov.load_from_data((CSS + self.mod_css).encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
        )  # trên ~/.config/gtk-3.0/gtk.css (màu nhấn hồng chung) để thanh trượt ra màu tím
        import kafka_theme as kt  # giao diện pixel mềm (đồng bộ Waybar) nếu đang bật

        self.pixel = kt.apply(
            kt.panel(".panel", "2px", titled=True)
            + f"""
.section {{ color: {kt.PINK_FG}; }}
.tile {{ {kt.CARD} }}
.tile.on {{ {kt.CARD_ON} }}
.tile button {{ border-radius: 7px; }}
.tile button:hover {{ background-color: alpha(@shine, 0.08); box-shadow: none; }}
.tile button.half-left {{ border-radius: 7px 0 0 7px; }}
.tile button.half-right {{ border-radius: 0 7px 7px 0; border-left: 1px solid {kt.EDGE};
                           box-shadow: inset 1px 0 0 0 alpha(@shine, 0.10); }}
.row {{ {kt.CARD} }}
.row:hover {{ {kt.CARD_HOVER} }}
.row.active {{ {kt.CARD_ON} }}
.sub, .status {{ color: {kt.DIM}; }}
.tile.on .sub {{ color: @text; }}
.pixel-header .system {{ font-family: "Kafka Pixel"; font-size: 14px; color: @px_pinkfg; }} /* fontlint: ascii — tiêu đề pixel ASCII "QUICK MENU" */
.pixel-header .battery {{ font-family: "Adwaita Sans", "FiraCode Nerd Font"; font-size: 10pt; color: {kt.DIM}; }}
.opt-row {{ min-height: 34px; padding: 0 8px; background-color: #1a1422; background-image: none;
            border: none; border-radius: 0; box-shadow: inset 0 0 0 2px @px_edge; }}
.opt-row:hover, .opt-row:focus {{ background-color: #2c2238; box-shadow: inset 0 0 0 2px @px_edge; }}
.opt-row .opt-cursor {{ font-family: "Kafka Pixel"; font-size: 14px; color: @px_pinkfg; opacity: 0; }} /* fontlint: ascii — chỉ vẽ con trỏ ASCII ">" */
.opt-row .opt-icon {{ font-family: "FiraCode Nerd Font Propo"; font-size: 16pt; color: @text; }} /* fontlint: ascii — chỉ vẽ icon Nerd Font của dòng cài đặt */
.opt-row .opt-name {{ font-family: "Adwaita Sans", "FiraCode Nerd Font"; font-size: 11.5pt; font-weight: 700; color: @text; }}
.opt-row .opt-dim {{ color: @px_faint; font-size: 10pt; }}
.opt-row .opt-value {{ font-family: "Adwaita Sans", "FiraCode Nerd Font"; font-size: 10pt; color: @px_gold; }}
.opt-pill {{ font-family: "Kafka Pixel"; font-size: 14px; padding: 2px 6px; }} /* fontlint: ascii — chỉ hiện nhãn ASCII "[ON]" / "[OFF]" */
.opt-pill.opt-on {{ color: @on_accent; background-color: @accent;
                    box-shadow: inset 0 0 0 2px @px_accent_edge, inset 0 2px 0 @px_pinkfg; }}
.opt-pill.opt-off {{ color: @px_faint; background-color: #1a1422;
                     box-shadow: inset 0 0 0 2px @px_edge; }}
.pixel-gauge-label {{ font-family: "Adwaita Sans", "FiraCode Nerd Font"; font-size: 11.5pt; font-weight: 700; color: @text; }}  /* nhãn tiếng Việt: font pixel không có dấu */
.pixel-gauge-value {{ font-family: "Kafka Pixel"; font-size: 14px; color: @px_gold; }} /* fontlint: ascii — chỉ hiện số phần trăm độ sáng */
scale.pixel-gauge trough {{ min-height: 12px; border-radius: 0; background-color: #1a1422; border: none;
                             box-shadow: inset 0 0 0 2px @px_edge; }}
scale.pixel-gauge highlight {{ min-height: 12px; border-radius: 0; background-color: @accent;
                                background-image: repeating-linear-gradient(90deg, @accent 0px, @accent 8px, #1a1422 8px, #1a1422 10px);
                                border: none; box-shadow: none; }}
scale.pixel-gauge slider {{ min-width: 10px; min-height: 16px; border-radius: 0; background-color: @on_accent;
                            background-image: none; border: none; box-shadow: inset 0 0 0 2px @px_edge; }}
.opt-pill {{ min-width: 60px; }}   /* [ON] và [OFF] cùng rộng → thẳng cột */

/* ---- TRANG CON (Wi-Fi / Bluetooth / Âm thanh) cùng ngôn ngữ với trang STATUS ---- */
.title {{ font-family: "Adwaita Sans", "FiraCode Nerd Font"; font-size: 12.5pt; font-weight: 800; color: @text; }}
.section {{ color: @px_pinkfg; font-size: 9.5pt; font-weight: 800; margin-top: 6px; }}
button.flat-icon, button.flat-icon:hover {{ border-radius: 0; }}
button.flat-icon:hover {{ background-color: #2c2238; box-shadow: inset 0 0 0 2px @px_edge; }}
.row, .row:hover, .row.active {{ border-radius: 0; background-image: none; }}
.row {{ background-color: #1a1422; box-shadow: inset 0 0 0 2px @px_edge; padding: 6px 10px; }}
.row:hover {{ background-color: #2c2238; box-shadow: inset 0 0 0 2px @px_edge; }}
.row.active {{ background-color: #2c2238; box-shadow: inset 0 0 0 2px @px_pinkfg, inset 6px 0 0 0 @accent; }}
.row.active label {{ color: @on_accent; }}
.row.active .icon {{ color: @px_pinkfg; }}
.row button {{ border-radius: 0; }}
.row button:hover {{ background-color: alpha(@px_pinkfg, 0.08); box-shadow: none; }}
.row .sub {{ color: @px_faint; }}
.row.active .sub {{ color: @dim; }}
scale trough {{ min-height: 10px; border-radius: 0; background-color: #120d18; border: none;
                box-shadow: inset 0 0 0 2px @px_edge; }}
scale highlight {{ min-height: 10px; border-radius: 0; background-color: @accent;
                   background-image: repeating-linear-gradient(90deg, @accent 0px, @accent 8px, #1a1422 8px, #1a1422 10px);
                   border: none; box-shadow: none; }}
scale slider {{ min-width: 10px; min-height: 16px; margin: -3px; border-radius: 0; background-color: @on_accent;
                background-image: none; border: none; box-shadow: inset 0 0 0 2px @px_edge; }}
entry {{ border-radius: 0; background-color: #120d18; border: none; box-shadow: inset 0 0 0 2px @px_edge; }}
entry:focus {{ box-shadow: inset 0 0 0 2px @px_pinkfg; }}
button.px-toggle {{ border-radius: 0; padding: 2px 6px; background-image: none; border: none; }}
button.px-toggle label {{ font-family: "Kafka Pixel"; font-size: 14px; }} /* fontlint: ascii — công tắc pixel chỉ hiện "[ON]" / "[OFF]" */
button.px-toggle.opt-off {{ background-color: #1a1422; box-shadow: inset 0 0 0 2px @px_edge; }}
button.px-toggle.opt-off label {{ color: @px_faint; }}
button.px-toggle.opt-on {{ background-color: @accent; box-shadow: inset 0 0 0 2px @px_accent_edge, inset 0 2px 0 @px_pinkfg; }}
button.px-toggle.opt-on label {{ color: @on_accent; }}
button.px-toggle:hover {{ box-shadow: inset 0 0 0 2px @px_pinkfg; }}
/* ---- HUB: thanh tab kiểu menu game + thẻ nhân vật ---- */
button.tab {{ border-radius: 0; {kt.CARD} }}
button.tab:hover {{ {kt.CARD_HOVER} }}
button.tab.on {{ {kt.CARD_ON} }}
button.tab .tab-name {{ color: {kt.DIM}; }}
button.tab.on .tab-name {{ color: @on_accent; }}
.tabbar {{ border-right: none; padding-right: 6px; box-shadow: inset -2px 0 0 @px_edge; }}
.hero-sub {{ color: {kt.DIM}; }}
.home-sec {{ font-family: "Kafka Pixel"; font-size: 14px; letter-spacing: 0; color: @px_pinkfg; margin: 0 0 4px 2px; }} /* fontlint: ascii — tiêu đề mục pixel HOA ASCII (STATS, EQUIP, SCREEN TIME) */
.home-box {{ padding: 10px; border-radius: 0; {kt.CARD_FLAT} }}
.stat-abbr {{ font-family: "Adwaita Sans", "FiraCode Nerd Font Propo"; font-size: 14px; color: @text; }}
button.stat .stat-val {{ color: @px_gold; }}
button.slot-row .stat-val {{ color: @text; }}
button.stat.off .stat-val {{ color: @faint; }}
button.stat.warn .stat-val {{ color: @warn; }} button.stat.crit .stat-val {{ color: @crit; }}
.slot-icon {{ border-radius: 0; background-color: #120d18; color: @px_pinkfg;
              box-shadow: inset 0 0 0 2px @px_edge, inset 2px 2px 0 2px #2c2238; }}
levelbar.stat-bar trough {{ min-height: 10px; background: none; box-shadow: none; }}
levelbar.stat-bar block {{ margin: 0 1px; border-radius: 0; min-width: 6px; }}
levelbar.stat-bar block.empty {{ background-color: #120d18; box-shadow: inset 0 0 0 1px @px_edge; }}
.hero {{ border-radius: 0; {kt.CARD_FLAT} }}
.hero-face {{ border-radius: 0; box-shadow: inset 0 0 0 2px @px_edge, inset 0 0 0 4px @px_pinkfg; padding: 4px; }}
.hero-name {{ font-family: "Adwaita Sans", "FiraCode Nerd Font Propo"; font-size: 14px; color: @px_pinkfg; }}
.hero-lv {{ font-family: "Kafka Pixel"; font-size: 14px; border-radius: 0; padding: 3px 8px 2px; box-shadow: inset 0 0 0 2px @meter_exp; }} /* fontlint: ascii — chỉ hiện cấp độ ASCII "LV <số>" */
levelbar trough {{ min-height: 10px; border-radius: 0; background-color: #120d18; box-shadow: inset 0 0 0 2px @px_edge; }}
levelbar block.filled {{ border-radius: 0; }}
button.stat {{ border-radius: 0; {kt.CARD} }}
button.stat:hover {{ {kt.CARD_HOVER} }}
.hero {{ border-radius: 0; background: none; box-shadow: none; }}
.home-card {{ border-radius: 0; {kt.CARD_FLAT} }}
button.clock-card:hover {{ {kt.CARD_HOVER} }}
.media-art, button.media-art-btn {{ border-radius: 0; }}
.media-title {{ color: @text; }}
.media-state.playing {{ color: @px_gold; }}
/* fontlint: ascii — đồng hồ số chỉ hiện HH:MM */
.home-clock {{ font-family: "Kafka Pixel", "FiraCode Nerd Font"; font-size: 35px; color: @px_pinkfg; font-weight: 400;
               text-shadow: 2px 2px 0 @px_accent_edge; }}
button.qt {{ border-radius: 0; {kt.CARD} }}
button.qt:hover {{ {kt.CARD_HOVER} }}
button.qt.on {{ {kt.CARD_ON} }}
.qt-icon {{ color: @px_pinkfg; }}
.qt-name {{ font-family: "Adwaita Sans", "FiraCode Nerd Font Propo"; }}
"""
            + self.mod_px_css
        )
        self.set_app_paintable(True)
        vis = self.get_screen().get_rgba_visual()
        if vis:
            self.set_visual(vis)
        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "kafka-control")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        for e in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM, GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self, e, True)
        GtkLayerShell.set_exclusive_zone(self, -1)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.EXCLUSIVE)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect("button-press-event", self._outside)
        self.connect("key-press-event", self._key)
        self.connect("destroy", lambda *_: Gtk.main_quit())
        self.connect("size-allocate", self._pass_bars)

        self.panel = add_cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), "panel")
        self.panel.set_halign(Gtk.Align.CENTER)  # trên-giữa: ngay dưới đồng hồ (cụm giữa của thanh trên)
        self.panel.set_valign(Gtk.Align.START)
        self.panel.set_margin_top(POP_TOP)
        self.panel.set_size_request(PANEL_W, -1)
        self.add(self.panel)
        self.px_title = kt.title_label("HOME") if self.pixel else None
        if self.px_title:
            self.panel.pack_start(self.px_title, False, False, 0)
        body = Gtk.Box(spacing=12)  # [cột tab][nội dung tab]
        self.panel.pack_start(body, True, True, 0)
        self.tabbar = add_cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4), "tabbar")
        self.tabbar.set_size_request(SIDE_W, -1)
        self.tab_btns = {}
        for i, (key, glyph, name, _px) in enumerate(self.tabs()):
            b = add_cls(Gtk.Button(), "tab")
            inner = Gtk.Box(spacing=10)  # một dòng: icon · tên · phím tắt
            icon = lbl(glyph, "tab-icon", 0.5)
            icon.set_width_chars(2)
            inner.pack_start(icon, False, False, 0)
            inner.pack_start(lbl(name, "tab-name"), True, True, 0)
            if i < 9:
                inner.pack_end(lbl(str(i + 1), "tab-key", 1.0), False, False, 0)
            b.add(inner)
            b.set_tooltip_text(f"{name}  (Alt+{i + 1})")
            b.connect("clicked", lambda _b, k=key: self.go(k))
            self.tabbar.pack_start(b, False, False, 0)
            self.tab_btns[key] = b
        body.pack_start(self.tabbar, False, False, 0)
        self.stack = Gtk.Stack()
        self.stack.set_vhomogeneous(False)
        self.stack.set_hhomogeneous(True)
        self.stack.set_interpolate_size(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_UP_DOWN)  # tab dọc → trượt dọc
        self.stack.set_transition_duration(150)
        body.pack_start(self.stack, True, True, 0)

    def _pass_bars(self, _w, alloc):
        """Vùng nhận chuột = cả màn hình TRỪ thanh trên (BAR_H) và dock (DOCK_W): bấm nút Waybar khi hub đang mở
        thì cú bấm tới Waybar → `control-popup.py <tab khác>` chuyển tab (không có thì chỉ đóng hub, phải bấm lần 2)."""
        size = (alloc.width, alloc.height)
        if getattr(self, "_shape_size", None) == size or alloc.width < 200:
            return
        self._shape_size = size
        import cairo

        w, h = size
        region = cairo.Region(cairo.RectangleInt(0, BAR_H, max(1, w - DOCK_W), max(1, h - BAR_H)))
        self.input_shape_combine_region(region)

    def _outside(self, _w, ev):
        a = self.panel.get_allocation()
        if not (a.x <= ev.x <= a.x + a.width and a.y <= ev.y <= a.y + a.height):
            self.quit()
        return False

    def _key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            if self.page != "home":
                self.go("home")
            else:
                self.quit()
            return True
        if ev.state & Gdk.ModifierType.MOD1_MASK and Gdk.KEY_1 <= ev.keyval <= Gdk.KEY_9:
            tabs = self.tabs()
            n = ev.keyval - Gdk.KEY_1
            if n < len(tabs):
                self.go(tabs[n][0])
            return True
        page = self.mod_pages.get(self.page)
        if page is not None and hasattr(page, "on_key"):
            return bool(page.on_key(ev))
        return False

    def close(self, *_):
        self.quit()

    def quit(self, *_):
        try:
            with open(PIDFILE) as f:
                if f.read().strip() == str(os.getpid()):
                    os.unlink(PIDFILE)
        except OSError:
            pass
        Gtk.main_quit()

    # ---------- luồng phụ ----------
    def bg(self, fn, *args, done=None):
        def work():
            try:
                res = fn(*args)
            except Exception as exc:  # backend không được ném, nhưng phòng hờ
                res = (False, str(exc))
            if done:
                GLib.idle_add(lambda: (done(res), False)[1])

        threading.Thread(target=work, daemon=True).start()

    def act(self, fn, *args, then=None, status=None):
        """Chạy một hành động; xong thì tải lại trang đang xem (và báo lỗi nếu có)."""
        if status is not None:
            status.set_text("Đang thực hiện …")

        def done(res):
            ok, msg = res if isinstance(res, tuple) and len(res) == 2 else (True, "")
            if status is not None:
                status.set_text("" if ok else (msg or "Không thực hiện được"))
                set_cls(status, "error", not ok)
            if then:
                then(res)
            self.refresh(force=True)

        self.bg(fn, *args, done=done)

    # ---------- trang ----------
    def _build_pages(self):
        self.stack.add_named(self._page_home(), "home")
        self.stack.add_named(self._page_main_pixel() if self.pixel else self._page_main(), "settings")
        self.stack.add_named(self._page_wifi(), "wifi")
        self.stack.add_named(self._page_bt(), "bluetooth")
        self.stack.add_named(self._page_audio(), "audio")
        for key, mod in list(self.mods.items()):
            try:
                page = mod.Page(self)
                self.mod_pages[key] = page
                self.stack.add_named(page.widget, key)
            except Exception as exc:
                print(f"control-popup: tab {key} lỗi khi dựng: {exc}", file=sys.stderr)
                self.mods.pop(key, None)
                if key in getattr(self, "tab_btns", {}):
                    self.tab_btns.pop(key).destroy()

    def go(self, page, arg=None):
        page = ALIASES.get(page, page)
        if self.stack.get_child_by_name(page) is None:
            page = "home"
        if page != self.page and self.page in self.mod_pages and hasattr(self.mod_pages[self.page], "on_leave"):
            self.mod_pages[self.page].on_leave()
        self.page = page
        self.sub = arg
        if self.page != "wifi":  # rời tab Wi-Fi = bỏ ô mật khẩu/nút Quên đang mở (không thì busy_ui kẹt)
            self.wifi_open = self.wifi_menu = None
        if self.page != "bluetooth":
            self.bt_menu = None
        self.stack.set_visible_child_name(self.page)
        for key, b in getattr(self, "tab_btns", {}).items():
            set_cls(b, "on", key == self.page)
        if self.px_title:
            self.px_title.set_text("> " + next((t[3] for t in TABS if t[0] == self.page), "HOME"))
        mod_page = self.mod_pages.get(self.page)
        if mod_page is not None and hasattr(mod_page, "on_enter"):
            try:
                mod_page.on_enter(arg)
            except Exception:
                import traceback

                traceback.print_exc()
        self.refresh(force=True)
        if self.page == "wifi":
            self.wifi_rescan()

    def wifi_rescan(self):
        """Quét lại mạng (~4s) ở nền; trong lúc đó vẫn hiện danh sách cũ."""
        self.wifi_status.set_text("Đang quét mạng …")
        set_cls(self.wifi_status, "error", False)

        def done(rows):
            if self.wifi_status.get_text().startswith("Đang quét"):
                self.wifi_status.set_text("")
            self.refresh(force=not self.busy_ui())  # đang gõ mật khẩu thì đợi, không xoá ô nhập

        self.bg(self.be.wifi_list, True, done=done)

    def _tick(self):
        self._since += 250
        mod = self.mods.get(self.page)
        every = getattr(mod, "REFRESH_MS", 2000) if mod else REFRESH_MS.get(self.page, 2000)
        if every and self._since >= every:
            self.refresh()
        return True

    def busy_ui(self):
        if self.dragging:
            return True
        if self.page == "wifi" and self.wifi_open:
            return True
        page = self.mod_pages.get(self.page)
        if page is not None and hasattr(page, "busy") and page.busy():
            return True
        return False

    def refresh(self, force=False, rescan=False):
        self._since = 0
        if not force and (self.busy_ui() or self.page in self.loading):
            return
        page = self.page
        self.loading.add(page)
        self.gen[page] = gen = self.gen.get(page, 0) + 1  # chỉ nhận kết quả của lần tải MỚI NHẤT
        mod_page = self.mod_pages.get(page)
        loaders = {
            "home": self._load_home,
            "settings": self._load_main,
            "wifi": lambda: self._load_wifi(rescan),
            "bluetooth": self._load_bt,
            "audio": self._load_audio,
        }
        shows = {
            "home": self._show_home,
            "settings": self._show_main,
            "wifi": self._show_wifi,
            "bluetooth": self._show_bt,
            "audio": self._show_audio,
        }
        raw_loader = mod_page.load if mod_page is not None else loaders[page]
        show = mod_page.show if mod_page is not None else shows[page]
        failed = object()

        def loader():
            try:
                return raw_loader()
            except Exception:  # tab tải lỗi: ghi log, giữ nguyên dữ liệu đang hiện
                import traceback

                traceback.print_exc()
                return failed

        def done(data):
            if gen != self.gen.get(page):
                return  # đã có lần tải mới hơn (đổi tháng, bấm liên tục…) → bỏ kết quả cũ
            self.loading.discard(page)
            if data is failed:
                return
            if self.page == page and not self.dragging:
                try:
                    show(data)
                except Exception:  # tab vẽ lỗi: ghi log, hub vẫn chạy
                    import traceback

                    traceback.print_exc()

        self.bg(loader, done=done)

    def header(self, box, title, back=False):  # có thanh tab nên trang con không cần nút quay lại
        row = Gtk.Box(spacing=6)
        if back:
            b = add_cls(Gtk.Button(label=G["back"]), "flat-icon")
            b.set_tooltip_text("Về Home (Esc)")
            b.connect("clicked", lambda *_: self.go("home"))
            row.pack_start(b, False, False, 0)
        row.pack_start(lbl(title, "title"), True, True, 0)
        box.pack_start(row, False, False, 0)
        return row

    def make_slider(self, lo, hi, on_change):
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 1)
        s.set_draw_value(False)
        s.set_hexpand(True)
        s._timer = None
        s._quiet = False

        def changed(scale):
            if scale._quiet:
                return
            if scale._timer:
                GLib.source_remove(scale._timer)

            def fire():
                scale._timer = None
                self.bg(on_change, int(scale.get_value()))
                return False

            scale._timer = GLib.timeout_add(80, fire)

        s.connect("value-changed", changed)
        s.connect("button-press-event", lambda *_: setattr(self, "dragging", self.dragging + 1) or False)
        s.connect("button-release-event", lambda *_: setattr(self, "dragging", max(0, self.dragging - 1)) or False)
        s.connect("scroll-event", lambda *_: False)
        return s

    @staticmethod
    def set_slider(s, value):
        if s._timer:  # đang gửi giá trị người dùng vừa kéo
            return
        s._quiet = True
        s.set_value(value)
        s._quiet = False

    def make_switch(self):
        """Gtk.Switch (phẳng) hoặc nút bật/tắt [ON]/[OFF] (pixel, giống trang STATUS). Cả hai có
        thuộc tính `active` + tín hiệu notify::active nên code gọi không cần phân biệt."""
        if not self.pixel:
            return Gtk.Switch()
        b = add_cls(Gtk.ToggleButton(label="[OFF]"), "px-toggle", "opt-off")
        b.set_size_request(PILL_W, -1)

        def paint(btn, *_):
            on = btn.get_active()
            btn.set_label("[ON]" if on else "[OFF]")
            set_cls(btn, "opt-on", on)
            set_cls(btn, "opt-off", not on)

        b.connect("notify::active", paint)
        return b

    def set_switch(self, sw, on):
        self.updating = True
        sw.set_active(bool(on))
        self.updating = False

    # ===== Tab Home: thẻ nhân vật + chỉ số + kết nối/thiết bị =====
    def _page_home(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        try:
            self._build_hero(box)
        except Exception:  # thẻ nhân vật lỗi (hud.py, pixelfont, ảnh…): bỏ thẻ, hub vẫn chạy
            import traceback

            traceback.print_exc()
            self.hud = None
            for child in box.get_children():
                box.remove(child)
            box.pack_start(lbl("Không dựng được thẻ nhân vật (xem log)", "sub"), False, False, 0)
        return box

    def _home_box(self, title_px, title_flat):
        """Một bảng của màn hình nhân vật: tiêu đề (pixel = chữ HOA ASCII vì font pixel không có dấu) + thân."""
        frame = add_cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4), "home-box")
        frame.pack_start(lbl(title_px if self.pixel else title_flat, "home-sec"), False, False, 0)
        return frame

    def _build_hero(self, box):
        """Home kiểu Noctalia (người dùng 2026-12-08, ảnh tham khảo lemmy): banner nền = hình nền đang dùng
        (làm tối) + avatar + tên + máy/thời gian chạy + LV/EXP/HP/MP gọn; dưới: [Đang phát][Đồng hồ] | lưới 2×3
        nút nhanh. Số liệu máy nằm ở tab Thống kê."""
        import hud

        self.hud = hud
        self._wall_shown, self._wall_pix, self._face = None, None, hero_face(HERO_FACE)
        banner = add_cls(Gtk.Overlay(), "hero")
        area = Gtk.DrawingArea()
        area.set_size_request(-1, HERO_H)
        area.connect("draw", self._draw_banner)
        banner.add(area)
        self.h_banner = area
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        col.set_margin_start(HERO_PAD + HERO_FACE + 18)
        col.set_margin_end(14)
        col.set_valign(Gtk.Align.CENTER)
        top = Gtk.Box(spacing=8)
        top.pack_start(lbl(hud.PLAYER_NAME, "hero-name"), False, False, 0)
        self.h_lv = lbl("LV 1", "hero-lv")
        self.h_lv.set_valign(Gtk.Align.CENTER)
        top.pack_start(self.h_lv, False, False, 0)
        col.pack_start(top, False, False, 0)
        u = os.uname()
        user = os.environ.get("USER") or "user"
        col.pack_start(lbl(f"{user}@{u.nodename} · Linux {u.release.split('-')[0]}", "hero-sub"), False, False, 0)
        self.h_up = lbl("", "hero-sub")
        col.pack_start(self.h_up, False, False, 0)
        self.h_prof = lbl("", "hero-sub", ellipsize=True)
        col.pack_start(self.h_prof, False, False, 0)
        bars = Gtk.Box(spacing=10, homogeneous=True)
        bars.set_margin_top(4)
        self.h_bars = {}
        for key, glyph, tip in (
            ("exp", "\U000f04ce", "EXP: phút trong giờ — đủ 60 phút là lên cấp (LV = số giờ máy đã chạy + 1)"),
            ("hp", hud.ICON_HP, "HP: pin máy"),
            ("mp", hud.ICON_MP, "MP: ổ đĩa / còn trống"),
        ):
            row = Gtk.Box(spacing=4)
            row.set_tooltip_text(tip)
            k = lbl(glyph, f"hero-key {key}")
            bar = add_cls(Gtk.LevelBar(), key)
            bar.set_min_value(0)
            bar.set_max_value(1)
            bar.set_valign(Gtk.Align.CENTER)
            for name in ("low", "high", "full"):  # bỏ màu mặc định của GTK, màu do CSS theo lớp
                bar.remove_offset_value(name)
            val = lbl("", "hero-val", 1.0)
            val.set_width_chars(5)
            for w, ex in ((k, False), (bar, True), (val, False)):
                row.pack_start(w, ex, ex, 0)
            bars.pack_start(row, True, True, 0)
            self.h_bars[key] = (bar, val)
        col.pack_start(bars, False, False, 0)
        banner.add_overlay(col)
        box.pack_start(banner, False, False, 0)

        grid = Gtk.Box(spacing=10)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        left.pack_start(self._build_media(), True, True, 0)  # giãn cao bằng lưới nút nhanh bên phải
        left.pack_start(self._build_clock(), True, True, 0)
        grid.pack_start(left, True, True, 0)
        grid.pack_start(self._build_quick(), False, False, 0)
        box.pack_start(grid, False, False, 0)

    # --- banner: hình nền phủ (cover) + lớp tối + avatar, vẽ bằng cairo ---
    def _draw_banner(self, widget, ctx):
        import cairo

        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        ctx.save()
        if not self.pixel:  # bo góc bản phẳng
            r = 14
            ctx.new_sub_path()
            ctx.arc(w - r, r, r, -1.5708, 0)
            ctx.arc(w - r, h - r, r, 0, 1.5708)
            ctx.arc(r, h - r, r, 1.5708, 3.1416)
            ctx.arc(r, r, r, 3.1416, 4.7124)
            ctx.close_path()
            ctx.clip()
        ctx.set_source_rgb(0.17, 0.14, 0.2)
        ctx.paint()
        pix = self._wall_pix
        if pix is not None:
            sc = max(w / pix.get_width(), h / pix.get_height())
            ctx.save()
            ctx.translate((w - pix.get_width() * sc) / 2, (h - pix.get_height() * sc) / 2)
            ctx.scale(sc, sc)
            Gdk.cairo_set_source_pixbuf(ctx, pix, 0, 0)
            ctx.paint()
            ctx.restore()
        grad = cairo.LinearGradient(0, 0, w, 0)  # tối bên trái (chữ đọc rõ), nhạt dần sang phải (thấy hình nền)
        grad.add_color_stop_rgba(0, 0.08, 0.055, 0.1, 0.88)
        grad.add_color_stop_rgba(0.55, 0.08, 0.055, 0.1, 0.62)
        grad.add_color_stop_rgba(1, 0.08, 0.055, 0.1, 0.25)
        ctx.set_source(grad)
        ctx.paint()
        ctx.restore()
        x, y, s = HERO_PAD, (h - HERO_FACE) / 2, HERO_FACE
        face = self._face
        ctx.save()
        if self.pixel:
            ctx.set_source_rgb(0.08, 0.055, 0.1)
            ctx.rectangle(x - 6, y - 6, s + 12, s + 12)
            ctx.fill()
            ctx.set_source_rgb(0.94, 0.55, 0.73)
            ctx.rectangle(x - 4, y - 4, s + 8, s + 8)
            ctx.fill()
            ctx.rectangle(x, y, s, s)
            ctx.clip()
        else:
            ctx.arc(x + s / 2, y + s / 2, s / 2 + 3, 0, 6.2832)
            ctx.set_source_rgb(0.88, 0.33, 0.6)
            ctx.fill()
            ctx.arc(x + s / 2, y + s / 2, s / 2, 0, 6.2832)
            ctx.clip()
        if face is not None:
            Gdk.cairo_set_source_pixbuf(ctx, face, x, y)
            ctx.paint()
        else:
            ctx.set_source_rgb(0.3, 0.24, 0.36)
            ctx.paint()
        ctx.restore()
        if self.pixel:  # khung pixel: viền tối 2px + mép sáng trên-trái
            ctx.set_source_rgb(0.08, 0.055, 0.1)
            ctx.set_line_width(2)
            ctx.rectangle(1, 1, w - 2, h - 2)
            ctx.stroke()
            ctx.set_source_rgba(1, 1, 1, 0.18)
            ctx.rectangle(2, 2, w - 4, 2)
            ctx.fill()
        return False

    # --- Đang phát (playerctl/MPRIS) ---
    def _build_media(self):
        card = add_cls(Gtk.EventBox(), "home-card", "media-card")
        row = Gtk.Box(spacing=12)
        self.m_art = add_cls(Gtk.Image(), "media-art")
        self.m_art.set_size_request(ART, ART)
        art_btn = add_cls(Gtk.Button(), "flat-icon", "media-art-btn")
        art_btn.add(self.m_art)
        art_btn.set_tooltip_text("Mở trình phát (lời bài hát, sóng nhạc)")
        art_btn.connect("clicked", lambda *_a: self._launch([os.path.join(HERE, "media-popup.py"), "--x", "960"]))
        row.pack_start(art_btn, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_valign(Gtk.Align.CENTER)
        self.m_title = lbl("", "media-title", ellipsize=True)
        self.m_title.set_max_width_chars(22)
        self.m_artist = lbl("", "media-artist", ellipsize=True)
        self.m_artist.set_max_width_chars(24)
        self.m_state = lbl("", "media-state")
        for w in (self.m_title, self.m_artist, self.m_state):
            text.pack_start(w, False, False, 0)
        self.m_ctrl = Gtk.Box(spacing=4)
        self.m_ctrl.set_margin_top(4)
        self.m_btns = {}
        for action, glyph in (("previous", "\U000f04ae"), ("play-pause", "\U000f040a"), ("next", "\U000f04ad")):
            b = add_cls(Gtk.Button(label=glyph), "flat-icon", "media-btn")
            b.connect("clicked", lambda *_a, act=action: self.act(self.be.media_cmd, act))
            self.m_ctrl.pack_start(b, False, False, 0)
            self.m_btns[action] = b
        text.pack_start(self.m_ctrl, False, False, 0)
        row.pack_start(text, True, True, 0)
        card.add(row)
        self._media_sig = None
        return card

    # --- đồng hồ + ngày + âm lịch (bấm = tab Lịch) ---
    def _build_clock(self):
        b = add_cls(Gtk.Button(), "home-card", "clock-card")
        b.set_tooltip_text("Mở lịch tháng")
        b.connect("clicked", lambda *_a: self.go("calendar"))
        row = Gtk.Box(spacing=14)
        self.c_time = lbl("--:--", "home-clock")
        row.pack_start(self.c_time, False, False, 0)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        col.set_valign(Gtk.Align.CENTER)
        self.c_date = lbl("", "clock-date")
        self.c_lunar = lbl("", "clock-lunar", ellipsize=True)
        col.pack_start(self.c_date, False, False, 0)
        col.pack_start(self.c_lunar, False, False, 0)
        row.pack_start(col, True, True, 0)
        b.add(row)
        return b

    # --- lưới 2×3 nút nhanh (trái = bật/tắt, phải = mở tab chi tiết nếu có) ---
    def _build_quick(self):
        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True, row_homogeneous=True)
        self.q_btns = {}
        for i, (key, glyph, name, tab) in enumerate(QUICK):
            b = add_cls(Gtk.Button(), "qt")
            b.set_size_request(QT_W, QT_H)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.set_valign(Gtk.Align.CENTER)
            icon = lbl(glyph, "qt-icon", 0.5)
            name_l = lbl(name, "qt-name", 0.5, ellipsize=True)
            sub = lbl("", "qt-sub", 0.5, ellipsize=True)
            sub.set_max_width_chars(12)
            for w in (icon, name_l, sub):
                col.pack_start(w, False, False, 0)
            b.add(col)
            b.connect("clicked", lambda *_a, k=key: self._tile_click(k))
            if tab:
                b.set_tooltip_text("Chuột phải: mở chi tiết")
                b.connect("button-press-event", lambda _w, ev, t=tab: (ev.button == 3 and self.go(t)) or False)
            grid.attach(b, i % 2, i // 2, 1, 1)
            self.q_btns[key] = (b, icon, sub)
        return grid

    def _studio(self, page):
        self._launch([os.path.join(HERE, "studio.py"), "--page", page])

    def _launch(self, argv):
        try:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            return
        self.quit()

    def _load_home(self):
        d = self._load_main()
        d["profile"] = profile_info()
        d["media"] = self.be.media_state() if hasattr(self.be, "media_state") else {"status": "none"}
        if self.hud is not None:
            d["hud"] = self.hud.sample()
        return d

    def _show_home(self, d):
        if self.hud is None:
            return
        self.state = {k: v for k, v in d.items() if k not in ("hud", "profile", "media")}
        h = d.get("hud") or {}
        up = h.get("uptime", 0)
        self.h_lv.set_text(f"LV {h.get('lv', 1)}")
        hours, rem = divmod(int(up), 3600)
        self.h_up.set_text("Đã chạy " + (f"{hours} giờ {rem // 60} phút" if hours else f"{rem // 60} phút"))
        mins = int(up % 3600 // 60)
        bar, val = self.h_bars["exp"]
        bar.set_value(h.get("exp", 0))
        val.set_text(f"{mins}/60")
        bar, val = self.h_bars["hp"]
        bat = h.get("bat")
        bar.set_value((bat or 0) / 100)
        set_cls(bar, "low", bat is not None and bat <= 20 and not h.get("charging"))
        val.set_text("—" if bat is None else f"{bat}%")
        bar, val = self.h_bars["mp"]
        bar.set_value(h.get("disk", 0) / 100)
        val.set_text(f"{h.get('disk', 0):.0f}%")
        p = d.get("profile") or {}
        theme = {"pixel": "Pixel", "flat": "Phẳng"}.get(p.get("theme"), p.get("theme") or "?")
        layout = {"desktop": "Desktop"}.get(p.get("layout"), "Cuộn")
        self.h_prof.set_text(" · ".join(x for x in (theme, p.get("cursor"), p.get("icons"), layout) if x))
        wall = p.get("wall")
        if wall != self._wall_shown:
            self._wall_shown = wall
            try:
                from gi.repository import GdkPixbuf

                self._wall_pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(wall, 900, -1, True) if wall else None
            except Exception:
                self._wall_pix = None
            self.h_banner.queue_draw()
        self._show_media(d.get("media") or {})
        self._show_clock()
        self._show_quick(d)

    def _show_media(self, m):
        st = m.get("status", "none")
        sig = (st, m.get("title"), m.get("artist"), m.get("art"))
        if sig != self._media_sig:
            self._media_sig = sig
            pix = None
            if m.get("art"):
                try:
                    from gi.repository import GdkPixbuf

                    pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(m["art"], ART, ART, False)
                except Exception:
                    pix = None
            if pix is not None:
                self.m_art.set_from_pixbuf(pix)
            else:
                self.m_art.set_from_icon_name("audio-x-generic", Gtk.IconSize.DIALOG)
            if st == "none":
                self.m_title.set_text("Không có nhạc")
                self.m_artist.set_text("Mở trình phát để điều khiển ở đây")
            else:
                self.m_title.set_text(m.get("title") or "Không rõ tên bài")
                self.m_artist.set_text(m.get("artist") or m.get("player") or "")
            self.m_ctrl.set_visible(st != "none")
        if st == "none":
            self.m_state.set_text("")
            return
        word = {"playing": "Đang phát", "paused": "Tạm dừng", "stopped": "Đã dừng"}.get(st, st)
        pos, length = m.get("position") or 0, m.get("length")
        t = f" · {fmt_mmss(pos)}" + (f" / {fmt_mmss(length)}" if length else "")
        self.m_state.set_text(word + (t if st != "stopped" else ""))
        set_cls(self.m_state, "playing", st == "playing")
        self.m_btns["play-pause"].set_label("\U000f03e4" if st == "playing" else "\U000f040a")

    def _show_clock(self):
        import datetime as _dt

        now = _dt.datetime.now()
        self.c_time.set_text(now.strftime("%H:%M"))
        thu = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")[now.weekday()]
        self.c_date.set_text(f"{thu}, {now.day:02d}/{now.month:02d}/{now.year}")
        try:
            import lunar_vn

            self.c_lunar.set_text("Âm lịch: " + lunar_vn.lunar_label(now.day, now.month, now.year))
        except Exception:
            self.c_lunar.set_text("")

    def _show_quick(self, d):
        wifi, bt = d.get("wifi") or {}, d.get("bt") or {}
        conn = next((x for x in bt.get("devices", []) if x.get("paired") and x.get("connected")), None)
        night = d.get("night") or {}
        power_name, power_glyph = POWER_NAME.get(d.get("power"), (d.get("power") or "?", G["balanced"]))
        vals = {
            "wifi": (wifi.get("enabled"), (wifi.get("ssid") or "Chưa nối") if wifi.get("enabled") else "Tắt", None),
            "bluetooth": (bt.get("powered"), conn["name"] if conn else ("Bật" if bt.get("powered") else "Tắt"), None),
            "idle": (d.get("idle"), "Bật" if d.get("idle") else "Tắt", None),
            "night": (
                night_on(d),
                "Chưa cài"
                if not night.get("installed", True)
                else (f"{night.get('temp', 4000)}K" if night_on(d) else "Tắt"),
                None,
            ),
            "dnd": (d.get("dnd"), "Bật" if d.get("dnd") else "Tắt", None),
            "power": (d.get("power") == "performance", power_name, power_glyph),
        }
        for key, (on, sub, glyph) in vals.items():
            b, icon, sub_l = self.q_btns[key]
            set_cls(b, "on", bool(on))
            sub_l.set_text(sub)
            if glyph:
                icon.set_text(glyph)

    # ===== Tab Cài đặt (cài đặt nhanh) =====
    def _page_main(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        top = Gtk.Box(spacing=8)
        top.pack_start(lbl("Cài đặt nhanh", "title"), True, True, 0)
        self.bat_lbl = lbl("", "sub", 1.0)
        top.pack_end(self.bat_lbl, False, False, 0)
        box.pack_start(top, False, False, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=8, column_homogeneous=True)
        self.tiles = {}
        specs = [
            ("wifi", G["wifi"], "Wi-Fi", True),
            ("bluetooth", G["bt"], "Bluetooth", True),
            ("dnd", G["dnd"], "Không làm phiền", False),
            ("idle", G["idle"], "Giữ màn hình sáng", False),
            ("power", G["balanced"], "Chế độ nguồn", False),
            ("ime", G["keyboard"], "Bộ gõ", False),
            ("night", G_NIGHT, "Lọc ánh sáng xanh", False),
        ]
        for i, (key, glyph, name, split) in enumerate(specs):
            tile = self._tile(key, glyph, name, split)
            grid.attach(tile, i % 2, i // 2, 1, 1)
        box.pack_start(grid, False, False, 0)

        # độ sáng (âm lượng ở tab Âm thanh)
        brow = Gtk.Box(spacing=6)
        bicon = add_cls(Gtk.Button(label=G["bright"]), "flat-icon")
        bicon.set_sensitive(False)
        self.bri_scale = self.make_slider(1, 100, self.be.brightness_set)
        self.bri_lbl = lbl("", "sub", 1.0)
        self.bri_lbl.set_width_chars(5)
        for w, expand in ((bicon, False), (self.bri_scale, True), (self.bri_lbl, False)):
            brow.pack_start(w, expand, expand, 0)
        box.pack_start(brow, False, False, 0)
        self.main_status = status_lbl()
        box.pack_start(self.main_status, False, False, 0)
        return box

    def _page_main_pixel(self):
        """Trang chính kiểu menu option của RPG; nhánh flat ở _page_main không đổi."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top = add_cls(Gtk.Box(spacing=8), "pixel-header")
        top.pack_start(lbl("QUICK MENU", "system"), True, True, 0)
        self.pixel_bat_lbl = lbl("", "battery", 1.0)
        top.pack_end(self.pixel_bat_lbl, False, False, 0)
        box.pack_start(top, False, False, 0)

        self.opt_rows = {}
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        specs = [
            ("wifi", G["wifi"], "Wi-Fi"),
            ("bluetooth", G["bt"], "Bluetooth"),
            ("vpn", G["lock"], "VPN"),
            ("dnd", G["dnd"], "Không làm phiền"),
            ("idle", G["idle"], "Giữ màn hình sáng"),
            ("night", G_NIGHT, "Lọc ánh sáng xanh"),
            ("power", G["balanced"], "Chế độ nguồn"),
            ("ime", G["keyboard"], "Bộ gõ"),
        ]
        for key, glyph, name in specs:
            row = self._pixel_option_row(key, glyph, name)
            menu.pack_start(row, False, False, 0)
        box.pack_start(menu, False, False, 0)

        self.main_status = status_lbl()
        box.pack_start(self.main_status, False, False, 0)
        self._pixel_gauge(box, G["bright"], "Độ sáng")
        return box

    def _pixel_option_row(self, key, glyph, name):
        row = add_cls(Gtk.Button(), "opt-row")
        row.set_can_focus(True)
        row.set_size_request(-1, 34)
        h = Gtk.Box(spacing=7)
        cursor = lbl(">", "opt-cursor")
        icon = lbl(glyph, "opt-icon")
        title = lbl(name, "opt-name", ellipsize=True)
        value = Gtk.Box(spacing=6)  # [chữ mờ co giãn][ô cố định 64px: pill hoặc giá trị vàng]
        value.set_halign(Gtk.Align.END)  # KHÔNG hexpand: GTK3 coi hexpand = giãn → chia chỗ trống với tên, cột lệch
        row.add(h)
        h.pack_start(cursor, False, False, 0)
        h.pack_start(icon, False, False, 0)
        h.pack_start(title, True, True, 0)
        h.pack_end(value, False, False, 0)
        row.connect("enter-notify-event", lambda *_: cursor.set_opacity(1.0) or False)
        row.connect("leave-notify-event", lambda *_: cursor.set_opacity(0.0) or False)
        row.connect("focus-in-event", lambda *_: cursor.set_opacity(1.0) or False)
        row.connect("focus-out-event", lambda *_: cursor.set_opacity(0.0) or False)
        row.connect("clicked", lambda *_: self._pixel_option_click(key))
        if key in ("wifi", "bluetooth"):
            row.connect("button-press-event", lambda _w, ev: self._pixel_option_right(key, ev))
        self.opt_rows[key] = {"row": row, "cursor": cursor, "icon": icon, "value": value}
        return row

    def _pixel_option_right(self, key, ev):
        if ev.button == 3:
            st = self.state
            if key == "wifi":
                self.act(self.be.wifi_set_enabled, not st.get("wifi", {}).get("enabled"), status=self.main_status)
            else:
                self.act(self.be.bt_set_powered, not st.get("bt", {}).get("powered"), status=self.main_status)
            return True
        return False

    def _pixel_option_click(self, key):
        if key == "wifi":
            self.go("wifi")
        elif key == "bluetooth":
            self.go("bluetooth")
        elif key == "vpn":
            self.act(self._vpn_toggle, status=self.main_status)
        else:
            self._tile_click(key)

    def _pixel_gauge(self, box, glyph, name):
        """Thước đo độ sáng kiểu game (âm lượng ở tab Âm thanh)."""
        row = Gtk.Box(spacing=6)
        icon = add_cls(Gtk.Button(label=glyph), "flat-icon")
        icon.set_sensitive(False)
        text = add_cls(lbl(name), "pixel-gauge-label")
        value = add_cls(lbl("0%", "pixel-gauge-value", 1.0), "pixel-gauge-value")
        value.set_margin_end(4)
        row.pack_start(icon, False, False, 0)
        row.pack_start(text, True, True, 0)
        row.pack_end(value, False, False, 0)
        scale = add_cls(self.make_slider(1, 100, self.be.brightness_set), "pixel-gauge")
        box.pack_start(row, False, False, 0)
        box.pack_start(scale, False, False, 0)
        self.bri_scale, self.bri_lbl = scale, value

    def _vpn_status(self):
        path = os.path.expanduser("~/.config/hypr/scripts/vpn.sh")
        try:
            out = subprocess.run([path, "status"], text=True, capture_output=True, timeout=3, check=True).stdout
            data = json.loads(out)
            return data if isinstance(data, dict) else {"class": "none", "tooltip": ""}
        except (OSError, ValueError, subprocess.SubprocessError):
            return {"class": "none", "tooltip": ""}

    def _vpn_toggle(self):
        path = os.path.expanduser("~/.config/hypr/scripts/vpn.sh")
        try:
            p = subprocess.run([path, "toggle"], text=True, capture_output=True, timeout=8)
            return p.returncode == 0, p.stderr.strip() if p.returncode else ""
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    def _tile(self, key, glyph, name, split):
        frame = add_cls(Gtk.Box(), "tile")
        left = Gtk.Button()
        inner = Gtk.Box(spacing=8)
        icon = lbl(glyph, "icon")
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.set_valign(Gtk.Align.CENTER)
        texts.pack_start(lbl(name, "name", ellipsize=True), False, False, 0)
        sub = lbl("…", "sub", ellipsize=True)
        texts.pack_start(sub, False, False, 0)
        inner.pack_start(icon, False, False, 0)
        inner.pack_start(texts, True, True, 0)
        left.add(inner)
        left.connect("clicked", lambda *_: self._tile_click(key))
        frame.pack_start(left, True, True, 0)
        if split:
            add_cls(left, "half-left")
            right = add_cls(Gtk.Button(label=G["next"]), "half-right", "flat-icon")
            right.set_tooltip_text("Mở danh sách")
            right.connect("clicked", lambda *_: self.go(key))
            frame.pack_start(right, False, False, 0)
        self.tiles[key] = (frame, icon, sub)
        return frame

    def _tile_click(self, key):
        st = self.state
        if key == "wifi":
            self.act(self.be.wifi_set_enabled, not st.get("wifi", {}).get("enabled"), status=self.main_status)
        elif key == "bluetooth":
            self.act(self.be.bt_set_powered, not st.get("bt", {}).get("powered"), status=self.main_status)
        elif key == "dnd":
            self.act(self.be.dnd_set, not st.get("dnd"), status=self.main_status)
        elif key == "idle":
            self.act(self.be.idle_inhibit_set, not st.get("idle"), status=self.main_status)
        elif key == "night":
            self.act(self.be.nightlight_set, not (st.get("night") or {}).get("enabled"), status=self.main_status)
        elif key == "ime":
            self.act(self.be.ime_toggle, status=self.main_status)
        elif key == "power":
            profiles = st.get("profiles") or ["power-saver", "balanced", "performance"]
            cur = st.get("power")
            nxt = profiles[(profiles.index(cur) + 1) % len(profiles)] if cur in profiles else profiles[0]
            self.act(self.be.power_profile_set, nxt, status=self.main_status)

    def _load_main(self):
        be = self.be
        data = {
            "wifi": be.wifi_state(),
            "bt": be.bt_state(),
            "dnd": be.dnd_get(),
            "idle": be.idle_inhibit_get(),
            "power": be.power_profile_get(),
            "profiles": be.power_profiles(),
            "ime": be.ime_get(),
            "bat": be.battery(),
            "bri": be.brightness_get(),
            "night": be.nightlight_get(),
        }
        if self.pixel:
            data["vpn"] = self._vpn_status()
        return data

    def _show_main(self, d):
        if self.pixel:
            self._show_main_pixel(d)
            return
        self.state = d
        wifi, bt = d["wifi"], d["bt"]
        conn = next((x for x in bt.get("devices", []) if x.get("paired") and x.get("connected")), None)
        power_name, power_glyph = POWER_NAME.get(d["power"], (d["power"] or "?", G["balanced"]))
        values = {
            "wifi": (
                wifi.get("enabled"),
                (wifi.get("ssid") or "Chưa kết nối")
                if wifi.get("enabled")
                else ("Khoá phần cứng" if wifi.get("hw_blocked") else "Đã tắt"),
                wifi_glyph(wifi.get("strength"))
                if wifi.get("ssid")
                else (G["wifi"] if wifi.get("enabled") else G["wifi_off"]),
            ),
            "bluetooth": (
                bt.get("powered"),
                conn["name"] if conn else ("Bật" if bt.get("powered") else "Đã tắt"),
                G["bt_on"] if conn else (G["bt"] if bt.get("powered") else G["bt_off"]),
            ),
            "dnd": (d["dnd"], "Đang bật" if d["dnd"] else "Tắt", G["dnd"]),
            "idle": (d["idle"], "Không tự khoá" if d["idle"] else "Tắt", G["idle"]),
            "power": (d["power"] == "performance", power_name, power_glyph),
            "ime": (d["ime"] == "vi", {"vi": "Tiếng Việt", "en": "English"}.get(d["ime"], "Tắt"), G["keyboard"]),
            "night": (night_on(d), night_text(d), G_NIGHT),
        }
        for key, (on, sub, glyph) in values.items():
            frame, icon, sublbl = self.tiles[key]
            set_cls(frame, "on", bool(on))
            sublbl.set_text(sub)
            icon.set_text(glyph)
        bat = d["bat"]
        if bat.get("present") and bat.get("percent") is not None:
            g = G["bat_chg"] if bat.get("state") in ("charging", "full") else G["bat"]
            extra = {"charging": " · đang sạc", "full": " · đầy"}.get(bat.get("state"), "")
            t = f" · {bat['time']}" if bat.get("time") else ""
            self.bat_lbl.set_text(f"{g} {bat['percent']}%{extra}{t}")
        self.set_slider(self.bri_scale, d["bri"])
        self.bri_lbl.set_text(f"{d['bri']}%")

    def _show_main_pixel(self, d):
        self.state = d
        sig = json.dumps(d, sort_keys=True)
        if sig == self.sig.get("main-pixel"):
            return
        self.sig["main-pixel"] = sig
        wifi, bt = d["wifi"], d["bt"]
        conn = next((x for x in bt.get("devices", []) if x.get("paired") and x.get("connected")), None)
        power = {"power-saver": "TIẾT KIỆM", "balanced": "CÂN BẰNG", "performance": "HIỆU NĂNG"}.get(
            d.get("power"), "?"
        )
        ime = "VI" if d.get("ime") == "vi" else "EN"
        vpn = d.get("vpn") or {}
        tooltip = vpn.get("tooltip") or ""
        vpn_name = tooltip.split(" — ", 1)[0].strip() if tooltip else "Không kết nối"
        values = {
            "wifi": (
                wifi.get("enabled"),
                wifi.get("ssid") or "Chưa kết nối",
                wifi_glyph(wifi.get("strength")) if wifi.get("ssid") else G["wifi"],
            ),
            "bluetooth": (bt.get("powered"), conn["name"] if conn else "Chưa kết nối", G["bt_on"] if conn else G["bt"]),
            "vpn": (vpn.get("class") == "on", vpn_name, G["lock"]),
            "dnd": (d.get("dnd"), "", G["dnd"]),
            "idle": (d.get("idle"), "", G["idle"]),
            "power": (False, power, G["balanced"]),
            "ime": (d.get("ime") == "vi", ime, G["keyboard"]),
            "night": (
                night_on(d),
                "" if (d.get("night") or {}).get("installed", True) else "chưa cài hyprsunset",
                G_NIGHT,
            ),
        }
        for key, (on, value, glyph) in values.items():
            item = self.opt_rows[key]
            item["icon"].set_text(glyph)
            set_cls(item["row"], "active", bool(on))
            clear(item["value"])
            slot = Gtk.Box()  # ô phải CỐ ĐỊNH: mọi pill/giá trị thẳng một cột
            slot.set_size_request(PILL_W, -1)
            if key in ("wifi", "bluetooth", "vpn", "night") and value:
                dim = lbl(value, "opt-dim", 1.0, ellipsize=True)
                dim.set_max_width_chars(16)
                item["value"].pack_start(dim, False, False, 0)
            if key in ("wifi", "bluetooth", "vpn", "dnd", "idle", "night"):
                pill = add_cls(lbl("[ON]" if on else "[OFF]", xalign=0.5), "opt-pill", "opt-on" if on else "opt-off")
                pill.set_size_request(PILL_W, -1)
                slot.pack_end(pill, False, False, 0)
            else:
                slot.pack_end(lbl(value, "opt-value", 1.0), True, True, 0)
            item["value"].pack_end(slot, False, False, 0)
            item["value"].show_all()

        bat = d["bat"]
        if bat.get("present") and bat.get("percent") is not None:
            g = G["bat_chg"] if bat.get("state") in ("charging", "full") else G["bat"]
            extra = {"charging": " · đang sạc", "full": " · đầy"}.get(bat.get("state"), "")
            t = f" · {bat['time']}" if bat.get("time") else ""
            self.pixel_bat_lbl.set_text(f"{g} {bat['percent']}%{extra}{t}")
        self.set_slider(self.bri_scale, d["bri"])
        self.bri_lbl.set_text(f"{d['bri']}%")

    # ===== Wi-Fi =====
    def _page_wifi(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        row = self.header(box, "Wi-Fi")
        scan = add_cls(Gtk.Button(label=G["refresh"]), "flat-icon")
        scan.set_tooltip_text("Quét lại")
        scan.connect("clicked", lambda *_: self.wifi_rescan())
        self.wifi_sw = self.make_switch()
        self.wifi_sw.set_valign(Gtk.Align.CENTER)
        self.wifi_sw.connect("notify::active", self._wifi_toggle)
        row.pack_end(self.wifi_sw, False, False, 0)
        row.pack_end(scan, False, False, 0)
        self.wifi_status = status_lbl()
        box.pack_start(self.wifi_status, False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_propagate_natural_height(True)
        sw.set_max_content_height(380)
        self.wifi_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        sw.add(self.wifi_list)
        box.pack_start(sw, False, False, 0)
        return box

    def _wifi_toggle(self, sw, _p):
        if not self.updating:
            self.act(self.be.wifi_set_enabled, sw.get_active(), status=self.wifi_status)

    def _load_wifi(self, rescan=False):
        st = self.be.wifi_state()
        return {"state": st, "list": self.be.wifi_list(rescan) if st.get("enabled") else []}

    def _show_wifi(self, d):
        self.set_switch(self.wifi_sw, d["state"].get("enabled"))
        sig = json.dumps([d["state"].get("enabled"), d["list"], self.wifi_open, self.wifi_menu], sort_keys=True)
        if sig == self.sig.get("wifi"):
            return
        self.sig["wifi"] = sig
        clear(self.wifi_list)
        if not d["state"].get("enabled"):
            self.wifi_list.pack_start(lbl("Wi-Fi đang tắt", "sub"), False, False, 0)
        elif not d["list"]:
            self.wifi_list.pack_start(lbl("Không thấy mạng nào — bấm quét lại", "sub"), False, False, 0)
        for net in d["list"]:
            self.wifi_list.pack_start(self._wifi_row(net), False, False, 0)
        self.wifi_list.show_all()

    def _wifi_row(self, net):
        ssid = net["ssid"]
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        btn = add_cls(Gtk.Button(), "row")
        set_cls(btn, "active", net.get("active"))
        h = Gtk.Box(spacing=8)
        h.pack_start(lbl(wifi_glyph(net.get("strength")), "icon"), False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.pack_start(lbl(ssid, ellipsize=True), False, False, 0)
        sub = (
            "Đã kết nối · bấm để ngắt"
            if net.get("active")
            else ("Đã lưu" if net.get("known") else ("Bảo mật" if net.get("secure") else "Mở"))
        )
        texts.pack_start(lbl(sub, "sub"), False, False, 0)
        h.pack_start(texts, True, True, 0)
        if net.get("secure"):
            h.pack_end(lbl(G["lock"], "sub"), False, False, 0)
        if net.get("active"):
            h.pack_end(lbl(G["check"], "icon"), False, False, 0)
        btn.add(h)
        btn.connect("clicked", lambda *_: self._wifi_click(net))
        btn.connect("button-press-event", lambda _b, ev: self._wifi_right(ev, net))
        outer.pack_start(btn, False, False, 0)
        if self.wifi_menu == ssid and net.get("known"):
            forget = add_cls(Gtk.Button(label="Quên mạng này"), "row")
            forget.connect(
                "clicked",
                lambda *_: (
                    setattr(self, "wifi_menu", None),
                    self.act(self.be.wifi_forget, ssid, status=self.wifi_status),
                ),
            )
            outer.pack_start(forget, False, False, 0)
        if self.wifi_open == ssid:
            pw = Gtk.Box(spacing=6)
            entry = Gtk.Entry()
            entry.set_visibility(False)
            entry.set_placeholder_text("Mật khẩu")
            entry.set_hexpand(True)
            eye = add_cls(Gtk.Button(label="\U000f0208"), "flat-icon")  # 󰈈 hiện/ẩn
            eye.connect("clicked", lambda *_: entry.set_visibility(not entry.get_visibility()))
            go = add_cls(Gtk.Button(label="Kết nối"), "row")

            def connect(*_):
                password = entry.get_text()
                self.wifi_open = None
                self.wifi_status.set_text(f"Đang kết nối {ssid} …")
                self.act(self.be.wifi_connect, ssid, password, status=self.wifi_status)

            go.connect("clicked", connect)
            entry.connect("activate", connect)
            for w, e in ((entry, True), (eye, False), (go, False)):
                pw.pack_start(w, e, e, 0)
            outer.pack_start(pw, False, False, 0)
            GLib.idle_add(lambda: (entry.grab_focus(), False)[1])
        return outer

    def _wifi_click(self, net):
        ssid = net["ssid"]
        if net.get("active"):
            self.act(self.be.wifi_disconnect, status=self.wifi_status)
        elif net.get("known") or not net.get("secure"):
            self.wifi_status.set_text(f"Đang kết nối {ssid} …")
            self.act(self.be.wifi_connect, ssid, None, status=self.wifi_status)
        else:
            self.wifi_open = None if self.wifi_open == ssid else ssid
            self.sig.pop("wifi", None)
            self.refresh(force=True)

    def _wifi_right(self, ev, net):
        if ev.button == 3 and net.get("known"):
            self.wifi_menu = None if self.wifi_menu == net["ssid"] else net["ssid"]
            self.sig.pop("wifi", None)
            self.refresh(force=True)
            return True
        return False

    # ===== Bluetooth =====
    def _page_bt(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        row = self.header(box, "Bluetooth")
        self.bt_scan = add_cls(Gtk.Button(label="Tìm"), "row")
        self.bt_scan.set_tooltip_text("Tìm thiết bị mới (20 giây)")
        self.bt_scan.connect("clicked", self._bt_discover)
        self.bt_sw = self.make_switch()
        self.bt_sw.set_valign(Gtk.Align.CENTER)
        self.bt_sw.connect("notify::active", self._bt_toggle)
        row.pack_end(self.bt_sw, False, False, 0)
        row.pack_end(self.bt_scan, False, False, 0)
        self.bt_status = status_lbl()
        box.pack_start(self.bt_status, False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_propagate_natural_height(True)
        sw.set_max_content_height(400)
        self.bt_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        sw.add(self.bt_list)
        box.pack_start(sw, False, False, 0)
        return box

    def _bt_toggle(self, sw, _p):
        if not self.updating:
            self.act(self.be.bt_set_powered, sw.get_active(), status=self.bt_status)

    def _bt_discover(self, *_):
        self.bt_scan.set_sensitive(False)
        self.bt_status.set_text("Đang tìm thiết bị …")
        self.bg(self.be.bt_set_discovering, True, done=lambda _r: self.refresh(force=True))

        def stop():
            self.bg(self.be.bt_set_discovering, False, done=lambda _r: self.refresh(force=True))
            self.bt_scan.set_sensitive(True)
            self.bt_status.set_text("")
            return False

        GLib.timeout_add_seconds(20, stop)

    def _load_bt(self):
        return self.be.bt_state()

    def _show_bt(self, st):
        self.set_switch(self.bt_sw, st.get("powered"))
        sig = json.dumps([st, self.bt_menu], sort_keys=True)
        if sig == self.sig.get("bt"):
            return
        self.sig["bt"] = sig
        clear(self.bt_list)
        if not st.get("available"):
            self.bt_list.pack_start(lbl("Không có Bluetooth", "sub"), False, False, 0)
        elif not st.get("powered"):
            self.bt_list.pack_start(lbl("Bluetooth đang tắt", "sub"), False, False, 0)
        else:
            devs = st.get("devices", [])
            for title, paired in (("Đã ghép", True), ("Thiết bị mới", False)):
                group = [x for x in devs if bool(x.get("paired")) == paired]
                if not group and not paired and not st.get("discovering"):
                    continue
                self.bt_list.pack_start(lbl(title, "section"), False, False, 0)
                if not group:
                    self.bt_list.pack_start(lbl("Đang tìm …", "sub"), False, False, 0)
                for dev in group:
                    self.bt_list.pack_start(self._bt_row(dev), False, False, 0)
        self.bt_list.show_all()

    def _bt_row(self, dev):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        btn = add_cls(Gtk.Button(), "row")
        set_cls(btn, "active", dev.get("connected"))
        h = Gtk.Box(spacing=8)
        h.pack_start(lbl(bt_glyph(dev.get("icon")), "icon"), False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.pack_start(lbl(dev.get("name") or dev.get("address", "?"), ellipsize=True), False, False, 0)
        if dev.get("connected"):
            sub = "Đã kết nối · bấm để ngắt"
        elif dev.get("paired"):
            sub = "Bấm để kết nối · chuột phải để gỡ"
        else:
            sub = "Bấm để ghép đôi"
        texts.pack_start(lbl(sub, "sub"), False, False, 0)
        h.pack_start(texts, True, True, 0)
        if dev.get("battery") is not None:
            h.pack_end(lbl(f"{G['bat']} {dev['battery']}%", "sub"), False, False, 0)
        btn.add(h)
        path = dev["path"]
        if dev.get("connected"):
            fn, msg = self.be.bt_disconnect, "Đang ngắt …"
        elif dev.get("paired"):
            fn, msg = self.be.bt_connect, "Đang kết nối …"
        else:
            fn, msg = self.be.bt_pair, "Đang ghép đôi …"

        def click(*_):
            self.bt_status.set_text(msg)
            self.act(fn, path, status=self.bt_status)

        btn.connect("clicked", click)

        def right(_b, ev):
            if ev.button == 3 and dev.get("paired"):
                self.bt_menu = None if self.bt_menu == path else path
                self.sig.pop("bt", None)
                self.refresh(force=True)
                return True
            return False

        btn.connect("button-press-event", right)
        outer.pack_start(btn, False, False, 0)
        if self.bt_menu == path:
            rm = add_cls(Gtk.Button(label="Gỡ thiết bị này"), "row")
            rm.connect(
                "clicked",
                lambda *_: (setattr(self, "bt_menu", None), self.act(self.be.bt_remove, path, status=self.bt_status)),
            )
            outer.pack_start(rm, False, False, 0)
        return outer

    # ===== Âm thanh =====
    def _page_audio(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.header(box, "Âm thanh")
        self.audio_status = status_lbl()
        box.pack_start(self.audio_status, False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_propagate_natural_height(True)
        sw.set_max_content_height(460)
        self.audio_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        sw.add(self.audio_list)
        box.pack_start(sw, False, False, 0)
        self.audio_sliders = {}
        return box

    def _load_audio(self):
        be = self.be
        return {"out": be.audio_outputs(), "in": be.audio_inputs(), "apps": be.audio_streams()}

    def _show_audio(self, d):
        # Cấu trúc (danh sách thiết bị/app, cái nào mặc định) đổi -> vẽ lại; chỉ âm lượng đổi -> cập nhật thanh trượt.
        shape = json.dumps(
            [
                [(x["name"], x["default"], x["muted"]) for x in d["out"]],
                [(x["name"], x["default"], x["muted"]) for x in d["in"]],
                [(x["index"], x["app"], x["muted"]) for x in d["apps"]],
            ]
        )
        if shape != self.sig.get("audio"):
            self.sig["audio"] = shape
            self._build_audio(d)
        for x in d["out"] + d["in"]:
            s = self.audio_sliders.get(("dev", x["name"]))
            if s:
                self.set_slider(s, x["volume"])
        for x in d["apps"]:
            s = self.audio_sliders.get(("app", x["index"]))
            if s:
                self.set_slider(s, x["volume"])

    def _build_audio(self, d):
        clear(self.audio_list)
        self.audio_sliders = {}
        for title, kind, items, glyph in (
            ("Loa / tai nghe", "output", d["out"], G["speaker"]),
            ("Micro", "input", d["in"], G["mic"]),
        ):
            self.audio_list.pack_start(lbl(title, "section"), False, False, 0)
            if not items:
                self.audio_list.pack_start(lbl("Không có thiết bị", "sub"), False, False, 0)
            for dev in items:
                self.audio_list.pack_start(self._audio_dev(dev, kind, glyph), False, False, 0)
        self.audio_list.pack_start(lbl("Ứng dụng", "section"), False, False, 0)
        if not d["apps"]:
            self.audio_list.pack_start(lbl("Không có ứng dụng nào phát âm thanh", "sub"), False, False, 0)
        for app in d["apps"]:
            row = add_cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2), "row")
            row.pack_start(
                lbl(app["app"] + (" (tắt tiếng)" if app.get("muted") else ""), "sub", ellipsize=True), False, False, 0
            )
            s = self.make_slider(0, 100, lambda v, i=app["index"]: self.be.audio_set_stream_volume(i, v))
            self.set_slider(s, app["volume"])
            row.pack_start(s, False, False, 0)
            self.audio_sliders[("app", app["index"])] = s
            self.audio_list.pack_start(row, False, False, 0)
        self.audio_list.show_all()

    def _audio_dev(self, dev, kind, glyph):
        outer = add_cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2), "row")
        set_cls(outer, "active", dev.get("default"))
        btn = Gtk.Button()
        h = Gtk.Box(spacing=8)
        h.pack_start(lbl(G["check"] if dev.get("default") else glyph, "icon"), False, False, 0)
        h.pack_start(lbl(dev.get("description") or dev["name"], ellipsize=True), True, True, 0)
        if dev.get("muted"):
            h.pack_end(lbl("tắt tiếng", "sub"), False, False, 0)
        btn.add(h)
        btn.set_tooltip_text("Đang dùng" if dev.get("default") else "Bấm để dùng thiết bị này")
        btn.connect(
            "clicked", lambda *_: self.act(self.be.audio_set_default, kind, dev["name"], status=self.audio_status)
        )
        outer.pack_start(btn, False, False, 0)
        if dev.get("default"):  # chỉ thiết bị đang dùng mới có thanh âm lượng cho gọn
            s = self.make_slider(0, 100, lambda v, n=dev["name"]: self.be.audio_set_volume(kind, v, n))
            self.set_slider(s, dev["volume"])
            outer.pack_start(s, False, False, 0)
            self.audio_sliders[("dev", dev["name"])] = s
        return outer


# ---------- một bản duy nhất ----------
def other_instance():
    try:
        with open(PIDFILE) as f:
            pid = int(f.read().strip())
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            if b"control-popup" in f.read():
                return pid
    except (OSError, ValueError):
        pass
    return None


def current_page_of_running():
    try:
        with open(PAGEFILE) as f:
            return f.read().strip()
    except OSError:
        return None


def selftest():
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        print("selftest bỏ qua: không có display")
        return 0
    import fake_backends as be

    Gtk.init([])
    w = ControlPopup.__new__(ControlPopup)
    Gtk.Window.__init__(w, title="kafka-control-test")
    w.be, w.dragging, w.updating, w.loading, w.sig = be, 0, False, set(), {}
    w.wifi_open = w.bt_menu = w.wifi_menu = None
    w.state, w.page, w._since, w.gen = {}, "home", 0, {}
    w.pixel = False
    w.mods, w.mod_pages = {}, {}
    w._load_modules()
    w.stack = Gtk.Stack()
    w._build_pages()
    w._show_home(w._load_home())
    w._show_home(w._load_home())  # lần 2: CPU/mạng có mẫu trước
    w.px_title, w.tab_btns, w.refresh = None, {}, lambda **_k: None
    for key, page in w.mod_pages.items():
        page.show(page.load())
        print(f"  tab {key}: ok")
    for key in PAGES + ("main", "khong-co"):  # chuyển tab (kể cả tên cũ / tên sai) không được ném lỗi
        w.wifi_rescan = lambda: None
        w.go(key)
        if key in PAGES and (key not in MODULE_TABS or key in w.mod_pages):
            assert w.page == key, (key, w.page)  # tab có thật phải mở đúng, không rơi về Home
    # nhánh pixel (menu tùy chọn kiểu game) cũng phải dựng + đổ dữ liệu được
    wp = ControlPopup.__new__(ControlPopup)
    Gtk.Window.__init__(wp, title="kafka-control-test-pixel")
    wp.be, wp.dragging, wp.updating, wp.loading, wp.sig = be, 0, False, set(), {}
    wp.wifi_open = wp.bt_menu = wp.wifi_menu = None
    wp.state, wp.page, wp._since, wp.pixel, wp.gen = {}, "home", 0, True, {}
    wp.mods, wp.mod_pages = {}, {}
    wp._load_modules()
    wp.stack = Gtk.Stack()
    wp._build_pages()
    wp._show_home(wp._load_home())
    wp._show_main(wp._load_main())  # tab Cài đặt bản pixel
    w._show_main(w._load_main())  # tab Cài đặt bản phẳng
    w._show_wifi(w._load_wifi())
    w.wifi_open = be.wifi_list()[1]["ssid"] if len(be.wifi_list()) > 1 else None
    w.sig.clear()
    w._show_wifi(w._load_wifi())
    w._show_bt(w._load_bt())
    w._show_audio(w._load_audio())
    w._show_audio(w._load_audio())  # lần 2: chỉ cập nhật thanh trượt
    print("selftest ok")
    return 0


def main():
    args = sys.argv[1:]
    if "--selftest" in args:
        sys.exit(selftest())
    page, arg = None, None
    for a in args:
        if a.startswith("-"):
            continue
        name, _, sub = a.partition(":")
        name = ALIASES.get(name, name)
        if name in PAGES:
            page, arg = name, (sub or None)
            break
    import fcntl

    lock = open(os.path.join(RUNDIR, "kafka-control-popup.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # bản sau có thể gửi SIGUSR1 trước khi GLib cài hàm xử lý → mặc định là CHẾT; bỏ qua cho tới lúc đó
        signal.signal(signal.SIGUSR1, signal.SIG_IGN)
        pid = None
    except OSError:  # bản khác đang chạy (có thể chưa kịp ghi pid): đợi nó ghi rồi gửi yêu cầu cho nó
        pid = None
        for _ in range(20):
            pid = other_instance()
            if pid:
                break
            import time

            time.sleep(0.05)
        if not pid:
            return
    if pid:
        running = (current_page_of_running() or "").partition(":")[0]
        running_sub = (current_page_of_running() or "").partition(":")[2] or None
        if page is None or (page == running and arg in (None, running_sub)):
            os.kill(pid, signal.SIGTERM)  # bấm lại cùng nút = đóng
        else:
            with open(PAGEFILE, "w") as f:
                f.write(page + (":" + arg if arg else ""))
            os.kill(pid, signal.SIGUSR1)  # bấm nút khác = chuyển tab
        return
    close_other_popups()
    if "--fake" in args:
        import fake_backends as be
    else:
        import control_backends as be
    page = page or "home"
    with open(PAGEFILE, "w") as f:  # bản khác gửi yêu cầu trong lúc đang dựng sẽ ghi đè file này
        f.write(page + (":" + arg if arg else ""))
    first_request = page + (":" + arg if arg else "")
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    win = ControlPopup(be, page, arg)

    # ghi trang đang xem để lần bấm sau biết "cùng trang" hay "trang khác"
    def remember(*_):
        try:
            with open(PAGEFILE, "w") as f:
                f.write(win.page + (":" + win.sub if win.sub and win.page in MODULE_TABS else ""))
        except OSError:
            pass

    def on_usr1():
        name, _, sub = (current_page_of_running() or "").partition(":")
        if name in PAGES:
            win.go(name, sub or None)
            remember()
        return True

    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix

        add_signal = GLibUnix.signal_add
    except (ValueError, ImportError):
        add_signal = GLib.unix_signal_add
    add_signal(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, on_usr1)
    add_signal(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: (win.quit(), False)[1])
    add_signal(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: (win.quit(), False)[1])
    if (current_page_of_running() or "") != first_request:
        on_usr1()  # có yêu cầu tới trong lúc dựng cửa sổ (SIGUSR1 khi đó bị bỏ qua)
    win.stack.connect("notify::visible-child-name", remember)
    remember()
    try:
        Gtk.main()
    finally:
        try:
            with open(PIDFILE) as f:
                if f.read().strip() == str(os.getpid()):
                    os.unlink(PIDFILE)
        except OSError:
            pass


if __name__ == "__main__":
    main()
