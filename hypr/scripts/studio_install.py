#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Trang Cài đặt & bảo trì cho Kafka Studio; không tự sửa REPO."""

import os
import re
import shutil
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gtk, Pango  # noqa: E402
import palette

TITLE = "Cài đặt & bảo trì"
ICON = "\U000f03d3"
GROUP = "Hệ thống"
DESC = "Chạy install.sh từng bước, xem trạng thái, cài màn hình đăng nhập và công cụ thêm"
STEPS = ("packages", "fonts", "link", "assets", "system", "fcitx", "services", "check")
STEP_DESC = {
    "packages": "Cài gói hệ thống và công cụ cần thiết",
    "fonts": "Nerd Font (FiraCode, JetBrainsMono)",
    "link": "Liên kết cấu hình vào ~/.config, có sao lưu",
    "assets": "Tạo ảnh phụ từ wallpapers/",
    "system": "Quyền chạy, font pixel, icon, con trỏ và GTK tối",
    "fcitx": "Bộ gõ tiếng Việt fcitx5 + Unikey",
    "services": "Bật dịch vụ mạng, Bluetooth, nguồn và elephant",
    "check": "Kiểm tra lệnh thiếu, cấu hình và selftest",
}
EXTRA_DESC = {"grub": "grub-theme-3os và màn hình KAFKA.SYS", "health": "pc-health-watch và hộp đen systemd --user"}
CSS = (
    palette.gtk_defines()
    + """
.ins-title { font-size: 18pt; font-weight: bold; color: @text; }
.ins-subtitle, .ins-hint { color: #b9a9c5; }
.ins-card { background: alpha(@shine, .045); border: 1px solid alpha(@shine, .08); border-radius: 12px; padding: 10px; }
.ins-status { font-weight: bold; }
.ins-ok { color: @kind_ok; } .ins-warn { color: @warn; } .ins-unknown { color: #a091b1; }
.ins-danger { color: #f28b9d; font-weight: bold; }
button.ins-action { padding: 4px 10px; border-radius: 8px; }
"""
)


def px_css():
    return (
        CSS
        + """
.ins-card { border-radius: 0; border: 2px solid @px_edge; background: #241a2d; }
button.ins-action { border-radius: 0; border: 1px solid @px_edge; }
.ins-title { background: @accent; padding: 5px 8px; }
"""
    )


def parse_list(text):
    steps, extras = [], []
    section = None
    for line in str(text).splitlines():
        line = line.strip()
        if line.startswith("Các bước"):
            section = "steps"
        elif line.startswith("Công cụ thêm"):
            section = "extras"
        elif section and line:
            match = re.match(r"^(packages|fonts|link|assets|system|fcitx|services|check|grub|health)\s+(.*)$", line)
            if match:
                (steps if section == "steps" else extras).append((match.group(1), match.group(2).strip()))
    return steps, extras


def repo_link_dirs(repo):
    try:
        text = open(os.path.join(repo, "install.sh"), encoding="utf-8").read()
    except OSError:
        return []
    match = re.search(r"^LINK_DIRS=\(([^)]*)\)", text, re.MULTILINE)
    return re.findall(r"[A-Za-z0-9_.-]+", match.group(1)) if match else []


def _run(argv, cwd=None, timeout=0.2):
    try:
        return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check_status(repo):
    home = os.path.expanduser("~")
    config = os.path.join(home, ".config")
    result = {}
    commands = ("Hyprland", "waybar", "kitty", "rofi", "walker", "hyprlock", "dunst")
    missing = [name for name in commands if shutil.which(name) is None]
    result["packages"] = ("ok", "Các lệnh chính đã có") if not missing else ("warn", "Thiếu: " + ", ".join(missing[:3]))
    result["fonts"] = (
        ("ok", "Có FiraCode Nerd")
        if _run(["bash", "-c", "command -v fc-list >/dev/null && fc-list | grep -qi 'FiraCode Nerd'"])
        else ("warn", "Thiếu FiraCode Nerd")
    )
    links = repo_link_dirs(repo)
    bad = [
        name
        for name in links
        if os.path.realpath(os.path.join(config, name)) != os.path.realpath(os.path.join(repo, name))
    ]
    result["link"] = ("ok", f"{len(links)} liên kết đúng") if not bad else ("warn", "Thiếu/sai: " + ", ".join(bad[:3]))
    assets = (
        "rofi/kafka-banner.jpg",
        "walker/themes/kafka/bg.jpg",
        "wallpapers/Kafka_thumbail.jpg",
        "greetd/greeter-bg.jpg",
    )
    missing = [item for item in assets if not os.path.isfile(os.path.join(repo, item))]
    result["assets"] = ("ok", "Đủ ảnh phụ") if not missing else ("warn", "Thiếu: " + ", ".join(missing[:2]))
    system_files = ("waybar/theme.css", "waybar/palette.css")
    checks = [os.path.isfile(os.path.join(repo, item)) for item in system_files]
    checks += [
        os.path.isfile(os.path.join(home, ".local/bin/kafka")),
        _run(["bash", "-c", "gsettings get org.gnome.desktop.interface icon-theme 2>/dev/null | grep -q Kafka"]),
        os.path.isdir(os.path.join(home, ".local/share/icons/Kafka-Cursor")),
    ]
    result["system"] = ("ok", "Đủ file hệ thống") if all(checks) else ("warn", "Thiếu file/icon/con trỏ")
    profile = os.path.join(config, "fcitx5", "profile")
    result["fcitx"] = (
        ("ok", "Đã có Unikey")
        if os.path.isfile(profile) and "unikey" in open(profile, encoding="utf-8", errors="ignore").read().lower()
        else ("warn", "Thiếu cấu hình Unikey")
    )
    units = ("NetworkManager", "bluetooth", "power-profiles-daemon")
    active = [_run(["systemctl", "is-active", unit]) for unit in units] + [
        _run(["systemctl", "--user", "is-active", "elephant"])
    ]
    result["services"] = ("ok", "Dịch vụ đang hoạt động") if all(active) else ("warn", "Có dịch vụ chưa chạy")
    result["check"] = ("unknown", "Chạy để kiểm")
    return result


def distro_name(repo):
    command = "source lib/distro.sh; distro_detect; printf '%s' \"$DISTRO_NAME\""
    try:
        out = subprocess.run(["bash", "-c", command], cwd=repo, capture_output=True, text=True, timeout=0.5)
        return out.stdout.strip() or "Không rõ"
    except (OSError, subprocess.SubprocessError):
        return "Không rõ"


class Page:
    def __init__(self, app):
        self.app = app
        self.repo = os.path.realpath(app.repo)
        self.statuses = {}
        self._step_buttons = {}
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.add(self.body)
        self.widget = self.scrolled  # Studio nhận khung cuộn (giao diện trang: Page.widget)
        screen = Gdk.Screen.get_default()
        if screen:
            provider = Gtk.CssProvider()
            provider.load_from_data((px_css() if app.pixel else CSS).encode())
            Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.body.set_margin_top(14)
        self.body.set_margin_bottom(14)
        self.body.set_margin_start(16)
        self.body.set_margin_end(16)
        self._draw_shell()
        self.refresh()

    def _draw_shell(self):
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.distro = Gtk.Label(label="Đang phát hiện distro…")
        self.distro.set_xalign(0)
        self.distro.get_style_context().add_class("ins-subtitle")
        heading.pack_start(self.distro, False, False, 0)
        hint = Gtk.Label(label="Lệnh cần sudo sẽ hỏi mật khẩu trong khung terminal ở đáy cửa sổ")
        hint.set_xalign(0)
        hint.get_style_context().add_class("ins-hint")
        heading.pack_start(hint, False, False, 0)
        self.body.pack_start(heading, False, False, 0)
        actions = Gtk.Box(spacing=6)
        for label, argv in (
            ("Cài đầy đủ", ["./install.sh", "-y"]),
            ("Thử trước toàn bộ", ["./install.sh", "--dry-run", "-y"]),
            ("Kiểm tra", ["./install.sh", "--only", "check", "-y"]),
        ):
            button = self._button(label, lambda _b, a=argv, l=label: self._run(a, l, confirm=l == "Cài đầy đủ"))
            actions.pack_start(button, False, False, 0)
        self.body.pack_start(actions, False, False, 0)
        self.steps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.body.pack_start(self.steps_box, False, False, 0)
        self.extra_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.body.pack_start(self.extra_box, False, False, 0)
        self.greet_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.body.pack_start(self.greet_box, False, False, 0)

    @staticmethod
    def _button(label, callback):
        button = Gtk.Button(label=label)
        button.get_style_context().add_class("ins-action")
        button.connect("clicked", callback)
        return button

    def _run(self, argv, title, confirm=False):
        if self.app.term is not None and self.app.term.busy():
            self._notice("Đang chạy lệnh khác")
            return
        if confirm and not self.app.confirm("Cài đầy đủ có thể thay đổi gói và cấu hình hệ thống.", "Tiếp tục?"):
            return
        # Studio có run_term (hiện khung terminal ở đáy cửa sổ); app tối giản chỉ có term
        runner = getattr(self.app, "run_term", None) or self.app.term.run
        runner(argv, title, cwd=self.repo, on_exit=lambda _code: self.refresh())

    def summary(self):
        """(chữ to, chữ nhỏ) cho trang Tổng quan của Studio."""
        st = self.statuses or {}
        known = {k: v for k, v in st.items() if v[0] != "unknown"}
        ok = sum(1 for v in known.values() if v[0] == "ok")
        bad = [k for k, v in known.items() if v[0] != "ok"]
        return f"{ok}/{len(known)} bước ổn", ("Thiếu: " + ", ".join(bad)) if bad else "Mọi bước đã cài xong"

    def _notice(self, text):
        self.distro.set_text(text)

    def refresh(self):
        self.app.bg(lambda: (distro_name(self.repo), check_status(self.repo), self._list_text()), self._refreshed)

    def _refreshed(self, data):
        if isinstance(data, Exception):
            self.distro.set_text(f"Không đọc được trạng thái: {data}")
            self.statuses = {}
            self.extras = []
            self._rebuild(self.steps_box, self.extra_box, self.greet_box)
            return
        name, self.statuses, list_text = data
        self.extras = parse_list(list_text)[1]
        self.distro.set_text(f"Bản phân phối: {name}")
        self._rebuild(self.steps_box, self.extra_box, self.greet_box)

    def _rebuild(self, steps_box, extra_box, greet_box):
        for box in (steps_box, extra_box, greet_box):
            for child in box.get_children():
                box.remove(child)
        self._step_buttons.clear()
        for step in STEPS:
            state, text = self.statuses.get(step, ("unknown", "Đang kiểm…"))
            card = Gtk.Box(spacing=8)
            card.get_style_context().add_class("ins-card")
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            body.set_hexpand(True)
            label = Gtk.Label(label=step)
            label.set_xalign(0)
            body.pack_start(label, False, False, 0)
            desc = Gtk.Label(label=STEP_DESC[step])
            desc.set_xalign(0)
            desc.set_line_wrap(True)  # không wrap thì nhãn dài ép cả cửa sổ Studio rộng ra
            desc.get_style_context().add_class("ins-subtitle")
            body.pack_start(desc, False, False, 0)
            card.pack_start(body, True, True, 0)
            badge = Gtk.Label(label={"ok": "✓ ", "warn": "⚠ ", "unknown": "? "}[state] + text)
            badge.set_ellipsize(Pango.EllipsizeMode.END)
            badge.set_max_width_chars(30)
            badge.set_tooltip_text(text)
            badge.get_style_context().add_class("ins-status")
            badge.get_style_context().add_class("ins-" + state)
            card.pack_start(badge, False, False, 0)
            run = self._button("Chạy", lambda _b, s=step: self._run(["./install.sh", "--only", s, "-y"], s))
            dry = self._button("Thử", lambda _b, s=step: self._run(["./install.sh", "--only", s, "--dry-run", "-y"], s))
            card.pack_start(run, False, False, 0)
            card.pack_start(dry, False, False, 0)
            steps_box.pack_start(card, False, False, 0)
            self._step_buttons[step] = run
        extras = self.extras
        for extra, desc in extras:
            card = Gtk.Box(spacing=8)
            card.get_style_context().add_class("ins-card")
            label = Gtk.Label(label=f"{extra}: {desc}")
            label.set_line_wrap(True)
            label.set_xalign(0)
            label.set_hexpand(True)
            card.pack_start(label, True, True, 0)
            if extra == "grub":
                warning = Gtk.Label(label="Đọc README trước, viết cho máy đa boot của tác giả")
                warning.set_line_wrap(True)
                warning.get_style_context().add_class("ins-danger")
                card.pack_start(warning, False, False, 0)
            card.pack_start(self._button("Cài", lambda _b, x=extra: self._extra(x, False)), False, False, 0)
            card.pack_start(self._button("Thử", lambda _b, x=extra: self._extra(x, True)), False, False, 0)
            extra_box.pack_start(card, False, False, 0)
        greet = Gtk.Label(label="Màn hình đăng nhập (greetd) — cần sudo, hỏi mật khẩu trong khung terminal")
        greet.set_xalign(0)
        greet.set_line_wrap(True)
        greet.get_style_context().add_class("ins-subtitle")
        greet_box.pack_start(greet, False, False, 0)
        grid = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        for i, (option, desc) in enumerate(
            (
                ("--kafka", "Dùng KAFKA.SYS (đăng nhập pixel)"),
                ("--regreet", "Quay lại ReGreet"),
                ("--theme", "Chép giao diện theo theme đang dùng"),
                ("--cursors", "Chép bộ con trỏ Kafka cho màn đăng nhập"),
                ("--revert", "Về đăng nhập dạng chữ (khi bị lỗi)"),
            )
        ):
            button = self._button(desc, lambda _b, x=option: self._greet(x))
            button.set_tooltip_text(f"greetd/install-greetd.sh {option}")
            grid.attach(button, i % 2, i // 2, 1, 1)
        greet_box.pack_start(grid, False, False, 0)
        self.body.show_all()

    def _list_text(self):
        try:
            return subprocess.run(
                ["./install.sh", "--list"], cwd=self.repo, capture_output=True, text=True, timeout=2
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def _extra(self, extra, dry):
        if extra == "grub" and not self.app.confirm(
            "Đọc README trước; GRUB có thể ảnh hưởng máy đa boot.", "Tiếp tục?"
        ):
            return
        argv = ["./install.sh", "--only", "none", "--extras", extra, "-y"]
        if dry:
            argv.insert(3, "--dry-run")
        self._run(argv, extra)

    def _greet(self, option):
        if option in ("--kafka", "--regreet", "--revert") and not self.app.confirm(
            "Thao tác này đổi cấu hình trình đăng nhập.", "Tiếp tục?"
        ):
            return
        self._run(["./greetd/install-greetd.sh", option], option)


class _FakeTerm:
    def __init__(self):
        self.argv = []

    def busy(self):
        return False

    def run(self, argv, title=None, **_kwargs):
        self.argv.append(argv)
        return True


class _FakeApp:
    def __init__(self, repo):
        self.repo = repo
        self.term = _FakeTerm()
        self.pixel = False

    def bg(self, fn, done):
        done(fn())

    def confirm(self, *_args):
        return True


def selftest():
    repo = os.environ.get("KAFKA_REPO") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    sample = "Các bước:\n  link  Liên kết\n  check  Kiểm tra\nCông cụ thêm (--extras):\n  grub  GRUB\n  health  Health"
    assert parse_list(sample) == (
        [("link", "Liên kết"), ("check", "Kiểm tra")],
        [("grub", "GRUB"), ("health", "Health")],
    )
    assert isinstance(check_status(repo), dict) and isinstance(distro_name(repo), str)
    Gtk.init([])
    for pixel in (False, True):
        app = _FakeApp(repo)
        app.pixel = pixel
        page = Page(app)
        win = Gtk.OffscreenWindow()
        win.add(page.widget)
        win.show_all()
        page._step_buttons["link"].clicked()
        assert app.term.argv[-1] == ["./install.sh", "--only", "link", "-y"]
    print("studio_install.py selftest OK")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
