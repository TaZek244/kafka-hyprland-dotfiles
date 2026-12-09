#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Tab VPN của Kafka Hub: trạng thái Cloudflare WARP / WireGuard và chọn kết nối.

Dùng: python3 hub_vpn.py --selftest        (tab thật do control-popup.py nạp)

Dữ liệu lấy từ hypr/scripts/vpn.sh:
    • vpn.sh status -> JSON {"text", "class", "tooltip"} (class: on | connecting | off | none)
    • vpn.sh list   -> mỗi dòng "<* nếu đang chọn> <tên>\t<kiểu>\t<trạng thái>"
Hành động: vpn.sh up / down (qua công tắc) và vpn.sh select <tên> (bấm một dòng).
vpn.sh tự chạy `pkill -RTMIN+16 waybar` sau mỗi lệnh đổi trạng thái nên tab không bắn lại tín hiệu đó.
"""

import json
import os
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from hub_ui import G, FakeHub, add_cls, clear, lbl, set_cls, status_lbl  # noqa: E402
import palette

TITLE = "VPN"
PX_TITLE = "VPN"
REFRESH_MS = 10000  # vpn.sh tự báo Waybar khi đổi; warp-cli chậm

VPN_SH = os.path.join(os.path.dirname(os.path.realpath(__file__)), "vpn.sh")

# Glyph Nerd Font Material Design (ghi bằng mã, không dán ký tự): khiên / khoá / vpn
SHIELD = "\U000f0498"
LOCK = "\U000f033e"
VPN_GLYPH = "\U000f0582"

TYPE_NAME = {"warp-cli": "WARP", "wireguard": "WireGuard", "vpn": "VPN"}
STATE_TEXT = {"on": "Đang bật", "connecting": "Đang kết nối…", "off": "Đang tắt", "none": "Chưa có VPN"}

CSS = (
    palette.gtk_defines()
    + """
/* Tab VPN — chỉ dùng lớp .vpn-* để không đè tab khác. Thẻ trạng thái trên cùng, danh sách kết nối bên dưới. */
.vpn-card { border-radius: 14px; background-color: alpha(@shine, 0.07); padding: 10px 12px; }
.vpn-card.on { background-color: alpha(@accent, 0.40); box-shadow: inset 3px 0 0 0 @accent_fg; }
.vpn-card.connecting { background-color: alpha(@accent, 0.22); box-shadow: inset 3px 0 0 0 @gold; }
.vpn-shield { font-family: "FiraCode Nerd Font Propo"; font-size: 26pt; color: @accent_fg; } /* fontlint: ascii — chỉ vẽ icon khiên Nerd Font */
.vpn-card.on .vpn-shield { color: @on_accent; }
.vpn-name { font-size: 12pt; font-weight: 800; }
.vpn-state { font-size: 9.5pt; color: @text; }
.vpn-card.on .vpn-state { color: @text; }
.vpn-card.connecting .vpn-state { color: #f4e4c2; }
.vpn-hint { font-size: 9pt; color: @dim; }
"""
)


def run_vpn(*args):
    """Chạy vpn.sh ở luồng phụ (timeout 8 giây); trả về CompletedProcess."""
    return subprocess.run([VPN_SH, *args], capture_output=True, text=True, timeout=8)


def parse_status(text):
    """Đọc JSON của `vpn.sh status`; hỏng thì trả {} để tab vẫn vẽ được."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def parse_list(text):
    """Tách `vpn.sh list`: dòng "<* nếu đang chọn> <tên>\t<kiểu>\t<trạng thái>"."""
    conns = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue  # dòng gợi ý "Chưa có kết nối VPN nào…" không có tab
        raw = parts[0]
        # vpn.sh in dấu chọn ở cột 0 rồi một dấu cách: "* tên" hoặc "  tên".
        name = raw[2:] if len(raw) > 2 and raw[1:2] == " " else raw
        name = name.strip()
        if not name:
            continue
        conns.append(
            {"name": name, "type": parts[1].strip(), "state": parts[2].strip(), "selected": raw.startswith("*")}
        )
    return conns


def type_name(kind):
    return TYPE_NAME.get((kind or "").strip().lower(), "VPN")


def state_text(state):
    return STATE_TEXT.get((state or "").strip().lower(), "")


def type_glyph(kind):
    kind = (kind or "").strip().lower()
    if kind == "warp-cli":
        return SHIELD
    if kind == "wireguard":
        return LOCK
    return VPN_GLYPH


def px_css(kt):
    """CSS thêm ở giao diện pixel: thẻ/dòng vuông vẽ bằng kt.CARD, chữ hồng theo kt.PINK_FG."""
    return f"""
.vpn-card {{ {kt.CARD} padding: 8px 10px; }}
.vpn-card.on {{ {kt.CARD_ON} }}
.vpn-card.connecting {{ {kt.CARD_HOVER} }}
.vpn-shield {{ color: {kt.PINK_FG}; font-size: 24pt; }}
.vpn-card.on .vpn-shield {{ color: @on_accent; }}
.vpn-name {{ color: {kt.TEXT}; }}
.vpn-card.on .vpn-name {{ color: @on_accent; }}
.vpn-state {{ color: {kt.DIM}; }}
.vpn-card.on .vpn-state {{ color: @text; }}
.vpn-card.connecting .vpn-state {{ color: {kt.TEXT}; }}
.vpn-hint {{ color: {kt.DIM}; }}
"""


class Page:
    def __init__(self, hub):
        self.hub = hub
        self._quiet = False  # đang đặt công tắc từ dữ liệu -> bỏ qua tín hiệu của người dùng
        self._list_sig = None  # chữ ký danh sách đã vẽ (chỉ dựng lại khi nội dung đổi)
        self._err_shown = False  # dòng trạng thái hiện tại là lỗi do load() đặt

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        # ---- thẻ trạng thái: khiên lớn, tên kết nối đang chọn, trạng thái, công tắc ----
        self.card = add_cls(Gtk.Box(spacing=10), "vpn-card")
        self.shield = lbl(SHIELD, "vpn-shield")
        self.shield.set_valign(Gtk.Align.CENTER)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        texts.set_valign(Gtk.Align.CENTER)
        self.name_lbl = lbl("VPN", "vpn-name", ellipsize=True)
        self.state_lbl = lbl("Đang kiểm tra…", "vpn-state")
        texts.pack_start(self.name_lbl, False, False, 0)
        texts.pack_start(self.state_lbl, False, False, 0)
        self.switch = hub.make_switch()
        self.switch.set_valign(Gtk.Align.CENTER)
        self.switch.set_tooltip_text("Bật/tắt VPN đang chọn")
        self.switch.connect("notify::active", self._on_switch)
        self.card.pack_start(self.shield, False, False, 0)
        self.card.pack_start(texts, True, True, 0)
        self.card.pack_end(self.switch, False, False, 0)
        self.widget.pack_start(self.card, False, False, 0)

        # ---- danh sách kết nối ----
        self.widget.pack_start(lbl("Kết nối", "section"), False, False, 0)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(320)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scroller.add(self.list)
        self.widget.pack_start(scroller, False, False, 0)

        self.hint = lbl("Thêm WireGuard: vpn.sh import <file.conf>", "vpn-hint")
        self.hint.set_line_wrap(True)
        self.widget.pack_start(self.hint, False, False, 0)

        self.status = status_lbl()
        self.widget.pack_start(self.status, False, False, 0)

    # ---------- dữ liệu (luồng phụ) ----------
    def load(self):
        data = {"status": {}, "conns": [], "err": ""}
        try:
            proc = run_vpn("status")
        except (OSError, subprocess.SubprocessError) as exc:
            data["err"] = str(exc)
        else:
            if proc.returncode == 0:
                data["status"] = parse_status(proc.stdout)
            else:
                data["err"] = (proc.stderr or "").strip()
        try:
            proc = run_vpn("list")
        except (OSError, subprocess.SubprocessError) as exc:
            data["err"] = data["err"] or str(exc)
        else:
            if proc.returncode == 0:
                data["conns"] = parse_list(proc.stdout)
            else:
                data["err"] = data["err"] or (proc.stderr or "").strip()
        return data

    # ---------- vẽ (luồng GTK) ----------
    def show(self, data):
        if not isinstance(data, dict):
            msg = data[1] if isinstance(data, tuple) and len(data) == 2 else ""
            self._set_error(str(msg) if msg else "Không đọc được trạng thái VPN")
            return
        status = data.get("status") or {}
        conns = data.get("conns") or []
        cls = (status.get("class") or "none").strip() or "none"

        self.name_lbl.set_text(self._card_name(status, conns, cls))
        self.state_lbl.set_text(STATE_TEXT.get(cls, "Chưa có VPN"))
        for name in ("on", "connecting"):
            set_cls(self.card, name, cls == name)
        self._quiet = True
        try:
            self.hub.set_switch(self.switch, cls in ("on", "connecting"))
        finally:
            self._quiet = False
        self.switch.set_sensitive(cls != "none")
        self._set_error(data.get("err") or "")

        sig = tuple((c["name"], c["type"], c["state"], c["selected"]) for c in conns)
        if sig == self._list_sig:
            return
        self._list_sig = sig
        clear(self.list)
        if not conns:
            self.list.pack_start(lbl("Chưa có kết nối VPN nào — nhập file WireGuard ở dưới", "sub"), False, False, 0)
        for conn in conns:
            self.list.pack_start(self._conn_row(conn), False, False, 0)
        self.list.show_all()

    @staticmethod
    def _card_name(status, conns, cls):
        """Tên kết nối đang chọn: lấy từ tooltip của vpn.sh status, thiếu thì lấy dòng có dấu *."""
        if cls == "none":
            return "Chưa có VPN"
        tooltip = (status.get("tooltip") or "").strip()
        first = tooltip.split("\n", 1)[0]
        name = first.split(" — ", 1)[0].strip()
        if name and name != first:
            return name
        return next((c["name"] for c in conns if c["selected"]), "") or "VPN"

    def _conn_row(self, conn):
        button = add_cls(Gtk.Button(), "row", "vpn-row")
        set_cls(button, "active", conn["selected"])
        body = Gtk.Box(spacing=8)
        body.pack_start(lbl(type_glyph(conn["type"]), "icon"), False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        texts.pack_start(lbl(conn["name"], ellipsize=True), False, False, 0)
        sub = type_name(conn["type"])
        state = state_text(conn["state"])
        if state:
            sub = f"{sub} · {state}"
        texts.pack_start(lbl(sub, "sub"), False, False, 0)
        body.pack_start(texts, True, True, 0)
        if conn["selected"]:
            body.pack_end(lbl(G["check"], "icon"), False, False, 0)
        button.add(body)
        button.set_tooltip_text("Đang dùng — bấm để chọn lại" if conn["selected"] else "Bấm để chọn kết nối này")
        button.connect("clicked", lambda *_args, name=conn["name"]: self._choose(name))
        return button

    # ---------- hành động ----------
    def _on_switch(self, switch, _param):
        if self._quiet:
            return
        self.hub.act(self._run, "up" if switch.get_active() else "down", status=self.status)

    def _choose(self, name):
        self.hub.act(self._select, name, status=self.status)

    def _select(self, name):
        return self._run("select", name)

    @staticmethod
    def _run(*args):
        """Chạy một lệnh đổi trạng thái; trả (ok, thông báo lỗi) cho hub.act.

        vpn.sh đã tự bắn `pkill -RTMIN+16 waybar` sau up/down/select nên không bắn lại ở đây.
        """
        try:
            proc = run_vpn(*args)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        if proc.returncode == 0:
            return True, ""
        return False, (proc.stderr or proc.stdout or "Không thực hiện được").strip()

    def _set_error(self, msg):
        """Chỉ xoá dòng trạng thái nếu chính load() đã đặt lỗi (để lỗi của hub.act không bị xoá ngay)."""
        if msg:
            self.status.set_text(msg)
            set_cls(self.status, "error", True)
            self._err_shown = True
        elif self._err_shown:
            self.status.set_text("")
            set_cls(self.status, "error", False)
            self._err_shown = False


def selftest():
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        print("selftest bỏ qua: không có display")
        return 0
    try:
        ok, _argv = Gtk.init_check([])
    except Exception:
        ok = False
    if not ok:
        print("selftest bỏ qua: không có display")
        return 0

    status_on = (
        '{"text":"VPN","class":"on","tooltip":"Cloudflare WARP — Đang bật\\nTrái: bật/tắt · Phải: chọn kết nối"}'
    )
    status_none = (
        '{"text":"VPN","class":"none","tooltip":"Chưa có VPN. Nhập file WireGuard: vpn.sh import <file.conf>"}'
    )
    list_on = " KafkaWG\twireguard\toff\n* warp\twarp-cli\ton\n"
    list_empty = "Chưa có kết nối VPN nào. Nhập file WireGuard: vpn.sh import <file.conf>\n"

    state = {"status": status_on, "list": list_on}
    calls = []

    class FakeProc:
        def __init__(self, stdout="", returncode=0, stderr=""):
            self.stdout, self.returncode, self.stderr = stdout, returncode, stderr

    def fake(*args):
        calls.append(args)
        if args[:1] == ("status",):
            return FakeProc(state["status"])
        if args[:1] == ("list",):
            return FakeProc(state["list"])
        return FakeProc("")

    global run_vpn
    original = run_vpn
    run_vpn = fake
    try:
        for pixel in (False, True):
            page = Page(FakeHub(pixel=pixel))
            data = page.load()
            assert data["status"]["class"] == "on", data
            assert [c["name"] for c in data["conns"]] == ["KafkaWG", "warp"], data
            assert data["conns"][1]["selected"], data
            page.show(data)
            assert page.name_lbl.get_text() == "Cloudflare WARP", page.name_lbl.get_text()
            assert page.state_lbl.get_text() == "Đang bật", page.state_lbl.get_text()
            assert page.switch.get_active(), "công tắc phải bật khi VPN đang bật"
            assert len(page.list.get_children()) == 2, page.list.get_children()

            first_row = page.list.get_children()[0]
            page.show(page.load())
            assert page.list.get_children()[0] is first_row, "dữ liệu không đổi thì không được dựng lại danh sách"

            calls.clear()
            page._select("KafkaWG")
            assert calls[-1] == ("select", "KafkaWG"), calls
            calls.clear()
            page.switch.set_active(False)  # người dùng tắt -> vpn.sh down
            assert ("down",) in calls, calls

            state["status"], state["list"] = status_none, list_empty
            blank = Page(FakeHub(pixel=pixel))
            blank.show(blank.load())
            assert blank.name_lbl.get_text() == "Chưa có VPN", blank.name_lbl.get_text()
            assert blank.list.get_children(), "danh sách trống vẫn phải có dòng gợi ý"
            assert not blank.switch.get_sensitive(), "chưa có VPN thì công tắc phải mờ"
            state["status"], state["list"] = status_on, list_on

        print("selftest hub_vpn: ok")
        return 0
    except Exception as exc:
        print(f"selftest hub_vpn: lỗi: {exc}")
        return 1
    finally:
        run_vpn = original


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        raise SystemExit(selftest())
