#!/usr/bin/env python3
"""sys-health.py — gắn hai công cụ thêm vào dock Kafka: pc-health-watch (sức khỏe máy) + grub-theme-3os (màn hình khởi động).

sys-health.py waybar      chạy liên tục cho ô `custom/health` trên dock (ngăn SYS): đọc file trạng thái mà daemon
                          pc-health-watch ghi mỗi 5s ($XDG_RUNTIME_DIR/pc-health-watch-status.json) + trạng thái
                          freeze watchdog (/run/pc-health-watch/watchdog-status.json), KHÔNG gọi lệnh; chỉ in khi đổi.
                          Chưa cài healthwatch → chữ rỗng = ô ẩn. SIGUSR1 = đọc lại ngay.
sys-health.py popup [--page health|boot]
                          popup "SYSTEM" bên trái dock (một bản, chạy lại = đóng): trang Sức khỏe (cảnh báo đang bật,
                          số đo, watchdog, lần khởi động trước, nút báo cáo/kiểm tra/lịch sử/log) và trang Khởi động
                          (grub-theme-3os: chế độ menu, ảnh xem trước, các lệnh install.sh — lệnh cần sudo chạy trong kitty
                          để người dùng thấy và tự gõ mật khẩu).
sys-health.py alert <severity> <title> <body>
                          hook `notify.command` của pc-health-watch → bảng cảnh báo kiểu game `alert-popup.py --kind health`.
sys-health.py --selftest
"""

import html
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(os.path.realpath(__file__)).parent
REPO = HERE.parent.parent


def _runtime_dir():
    """Cùng thứ tự với util.runtime_dir() của pc-health-watch, để đọc đúng file daemon ghi."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return Path(base)
    system_dir = Path("/run/user/%d" % os.getuid())
    return system_dir if system_dir.is_dir() else Path("/tmp/pc-health-watch-%d" % os.getuid())


RUNTIME = _runtime_dir()
STATUS = RUNTIME / "pc-health-watch-status.json"
WATCHDOG = Path("/run/pc-health-watch/watchdog-status.json")
PIDFILE = RUNTIME / "kafka-sys-health.pid"
STALE = 120  # giây: daemon ghi mỗi 5s, quá lâu không ghi = coi như không chạy (giống `healthwatch status`)

# glyph Nerd Font Material Design (nf-md-*), cùng họ với phần còn lại của giao diện
ICON_OK = "\U000f05f6"  # heart-pulse
ICON_WARN = "\U000f0f64"  # heart-flash
ICON_OFF = "\U000f02d1"  # heart-outline
SEVERITY_RANK = {"ok": 0, "info": 0, "warning": 1, "critical": 2}


# ---------------------------------------------------------------- dữ liệu


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


DAEMON_CMDLINE = b"healthwatch"  # selftest đổi để chính tiến trình thử được coi là daemon


def _alive(pid, needle=None):
    """PID còn sống VÀ đúng là tiến trình healthwatch (PID có thể bị tái dùng sau khi daemon chết)."""
    try:
        pid = int(pid)
        os.kill(pid, 0)
    except PermissionError:
        pass  # tiến trình root (watchdog): vẫn đọc được cmdline
    except (OSError, ValueError, TypeError):
        return False
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return (needle or DAEMON_CMDLINE) in f.read()
    except OSError:
        return False


def _boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return None


def _fresh(ts, limit, now=None):
    """Cả hai chiều: file có ts ở TƯƠNG LAI (đồng hồ bị lùi) cũng không được coi là mới mãi."""
    try:
        return abs((now or time.time()) - float(ts)) <= limit
    except (TypeError, ValueError):
        return False


def read_status(path=STATUS, now=None):
    """Trạng thái daemon nếu còn sống và mới (≤ STALE giây), không thì None."""
    data = _read_json(path)
    if not data or not _alive(data.get("pid")):
        return None
    if data.get("boot_id") and data["boot_id"] != _boot_id():
        return None
    if not _fresh((data.get("snapshot") or {}).get("ts"), STALE, now):
        return None
    return data


def read_watchdog(path=WATCHDOG, now=None):
    data = _read_json(path)
    if not data or not _fresh(data.get("ts"), 30, now):
        return None
    if data.get("pid") and not _alive(data["pid"]):
        return None
    return data


def installed():
    return bool(_which("healthwatch"))


def _which(cmd):
    for d in os.environ.get("PATH", "").split(":") + [os.path.expanduser("~/.local/bin")]:
        p = os.path.join(d, cmd)
        if d and os.access(p, os.X_OK):
            return p
    return None


def level_of(active):
    worst = "ok"
    for alert in active or []:
        sev = str((alert or {}).get("severity") or "warning")
        if SEVERITY_RANK.get(sev, 1) > SEVERITY_RANK[worst]:
            worst = "critical" if sev == "critical" else "warning"
    return worst


def hottest(snapshot):
    best = None
    for t in (snapshot or {}).get("thermal") or []:
        v = t.get("temp_c")
        if isinstance(v, (int, float)) and (best is None or v > best[0]):
            best = (v, " ".join(x for x in (t.get("chip"), t.get("label")) if x))
    return best


def _num(value):
    """Số thật hoặc None: mẫu đo đầu tiên của daemon có "percent": None (chưa đủ 2 lần đọc /proc/stat)."""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def metrics(snapshot):
    """Các số đo chính dạng (nhãn, %, chữ) cho tooltip và popup; số nào chưa có thì bỏ dòng đó."""
    s = snapshot or {}
    cpu, mem = s.get("cpu") or {}, s.get("memory") or {}
    psi = (s.get("pressure") or {}).get("memory") or {}
    io = (s.get("pressure") or {}).get("io") or {}
    rows = []
    cpu_pct, iowait = _num(cpu.get("percent")), _num(cpu.get("iowait_percent"))
    if cpu_pct is not None:
        rows.append(("CPU", cpu_pct, "%.0f%%  iowait %.0f%%" % (cpu_pct, iowait or 0)))
    ram, avail = _num(mem.get("used_percent")), _num(mem.get("available_mb"))
    if ram is not None:
        rows.append(("RAM", ram, "%.0f%%  trống %.1f GB" % (ram, (avail or 0) / 1024)))
    swap = _num(mem.get("swap_used_percent"))
    if _num(mem.get("swap_total_mb")) and swap is not None:
        rows.append(("Swap", swap, "%.0f%%" % swap))
    hot = hottest(s)
    if hot:
        rows.append(("Nhiệt", min(100, hot[0]), "%.0f°C  %s" % hot))
    mem_full, io_full = _num(psi.get("full_avg10")), _num(io.get("full_avg10"))
    if mem_full is not None or io_full is not None:
        worst = max(mem_full or 0, io_full or 0)
        rows.append(("Nghẽn", worst, "RAM %.0f%%  I/O %.0f%%" % (mem_full or 0, io_full or 0)))
    for d in s.get("disks") or []:
        used, free = _num(d.get("used_percent")), _num(d.get("free_gb"))
        if d.get("mount") == "/" and used is not None:
            rows.append(("Đĩa /", used, "%.0f%%  trống %.0f GB" % (used, free or 0)))
    return rows


def summarize(status, watchdog=None, has_cli=True):
    """JSON cho Waybar: text/class/tooltip. Chưa cài = text rỗng (ô ẩn)."""
    if status is None:
        if not has_cli:
            return {"text": "", "class": ["absent"], "tooltip": ""}
        return {
            "text": ICON_OFF,
            "class": ["off"],
            "tooltip": "Sức khỏe máy: daemon pc-health-watch không chạy\n"
            "systemctl --user start pc-health-watch · bấm để mở bảng",
        }
    active = status.get("active") or []
    level = level_of(active)
    frozen = bool(watchdog and watchdog.get("frozen"))
    if frozen:
        level = "critical"
    lines = []
    if frozen:
        lines.append(
            "⚠ Watchdog: NGHI MÁY ĐƠ %.0f s (%s)"
            % (watchdog.get("elapsed") or 0, html.escape(", ".join(watchdog.get("reasons") or []), quote=False))
        )
    if active:
        for a in sorted(active, key=lambda a: -SEVERITY_RANK.get(a.get("severity"), 1)):
            mark = "‼" if a.get("severity") == "critical" else "!"
            lines.append("%s %s" % (mark, html.escape(str(a.get("title") or a.get("rule") or "?"), quote=False)))
    else:
        lines.append("✔ Không có cảnh báo")
    lines.append("")
    lines += ["%-6s %s" % (name, text) for name, _pct, text in metrics(status.get("snapshot"))]
    if watchdog and not frozen:
        lines.append("Watchdog mode=%s → %s" % (watchdog.get("mode"), watchdog.get("action")))
    lines.append("\nTrái: bảng sức khỏe · Phải: trang khởi động (GRUB)")
    icon = ICON_OK if level == "ok" else ICON_WARN
    return {"text": icon, "class": [level] + (["frozen"] if frozen else []), "tooltip": "\n".join(lines)}


def waybar_loop(interval=5):
    wake = threading.Event()
    signal.signal(signal.SIGUSR1, lambda *_: wake.set())
    last = None
    while True:
        try:
            out = json.dumps(summarize(read_status(), read_watchdog(), installed()), ensure_ascii=False)
        except Exception as error:  # dữ liệu lạ không được giết module Waybar: giữ ô, báo trong tooltip
            out = json.dumps({"text": ICON_OFF, "class": ["off"], "tooltip": "sys-health lỗi: %s" % error})
        if out != last:
            try:
                print(out, flush=True)
            except BrokenPipeError:
                return
            last = out
        wake.wait(interval)
        wake.clear()


# ---------------------------------------------------------------- grub-theme-3os


def find_repo(name, env):
    """Cùng thứ tự với `extra_repo` trong install.sh: biến môi trường, cạnh repo này, ~/Desktop, ~, ~/.local/src."""
    home = Path.home()
    for d in (
        os.environ.get(env),
        REPO.parent / name,
        home / "Desktop" / name,
        home / name,
        home / ".local/src" / name,
    ):
        if d and os.access(os.path.join(str(d), "install.sh"), os.X_OK):
            return Path(d)
    return None


def boot_mode(repo):
    """BOOT_MODE trong lib/config.sh: refind | uefi | grub. KHÔNG đọc biến TRIBOOT_MODE của phiên: lệnh chạy qua
    sudo (xoá môi trường) nên install.sh luôn dùng giá trị mặc định ghi trong file."""
    try:
        for line in (repo / "lib" / "config.sh").read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:export\s+)?BOOT_MODE=(.*)", line.rstrip("\r"))
            if m:
                value = m.group(1).split("#", 1)[0].strip().strip("'\"")
                if value.startswith("${TRIBOOT_MODE:-"):
                    return value[len("${TRIBOOT_MODE:-") :].rstrip("}")
                return value
    except OSError:
        pass
    return "?"


BOOT_MODES = {"refind": "rEFInd (menu ngang)", "uefi": "triboot.efi (menu ngang tự viết)", "grub": "GRUB (menu dọc)"}

# (nhãn, mô tả đúng phạm vi thật, đối số install.sh, cần sudo, đối số hoàn tác hoặc None)
# Hoàn tác phải đúng chế độ: `--undo` trần = gỡ fast-boot rEFInd + hiệu ứng + phục hồi GRUB (lib/*.sh), KHÔNG phải
# "hoàn tác lần cài gần nhất"; gỡ menu tuyến tàu là `--kafka-line --undo`, gỡ theme là `--kafka --undo`.
BOOT_ACTIONS = (
    ("Xem trước KAFKA.SYS", "GRUB thật trong QEMU, chụp preview — không cần sudo", ["--kafka-preview"], False, None),
    (
        "Cập nhật lời chào / Plymouth",
        "Ảnh chào + tạm biệt, Plymouth; bật fast-boot (sửa refind.conf) và đồng bộ Ubuntu",
        [],
        True,
        ["--undo"],
    ),
    (
        "Cài theme GRUB KAFKA.SYS",
        "Chép theme pixel vào /boot/grub/themes; chỉ đổi luồng khởi động khi BOOT_MODE=grub",
        ["--kafka"],
        True,
        ["--kafka", "--undo"],
    ),
    (
        "Đổi sang menu tuyến tàu KAFKA.SYS",
        "THAY menu đang dùng: GRUB nạp kafka.efi (menu ngang) và ẩn mục thừa — không phải mục thêm vào rEFInd",
        ["--kafka-line"],
        True,
        ["--kafka-line", "--undo"],
    ),
)


def _config_values(repo, names):
    """Đọc NAME="giá trị" (dòng đơn, không mở rộng biến) trong lib/config.sh."""
    out = {}
    try:
        for line in (repo / "lib" / "config.sh").read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in names:
                out[key.strip()] = value.split("#", 1)[0].strip().strip('"')
    except OSError:
        pass
    return out


def uuid_mismatches(repo, runner=None):
    """UUID ghi cứng trong config.sh (máy của tác giả) so với máy đang chạy: [] = khớp, có phần tử = KHÔNG được chạy
    lệnh sudo (sẽ sửa sai phân vùng khởi động)."""
    cfg = _config_values(repo, ("ARCH_ESP_MNT", "ARCH_ESP_UUID", "ARCH_ROOT_UUID"))
    runner = runner or (
        lambda mnt: subprocess.run(
            ["findmnt", "-no", "UUID", mnt], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    )
    bad = []
    for mnt, key in ((cfg.get("ARCH_ESP_MNT") or "/boot", "ARCH_ESP_UUID"), ("/", "ARCH_ROOT_UUID")):
        want = cfg.get(key)
        if not want:
            continue
        try:
            got = runner(mnt)
        except (OSError, subprocess.SubprocessError):
            got = ""
        if got.lower() != want.lower():
            bad.append("%s: config.sh %s=%s, máy này %s" % (mnt, key, want, got or "?"))
    return bad


def confirm_script(title, desc, command):
    """Lệnh sudo: in đúng phạm vi rồi hỏi y/N trong terminal trước khi sudo hỏi mật khẩu."""
    return "printf '%%s\\n\\n' %s; read -r -p 'Tiếp tục? [y/N] ' a; [[ $a == [yY]* ]] || exit 0; %s" % (
        shlex.quote("%s — %s" % (title, desc)),
        command,
    )


def in_terminal(title, command, cwd=None, hold=True):
    """Chạy lệnh trong kitty (lệnh sudo cần chỗ gõ mật khẩu); giữ cửa sổ tới khi bấm Enter."""
    script = command + ("; echo; read -r -p '— Enter để đóng —' _" if hold else "")
    for term in ("kitty", "foot", "alacritty"):
        if not _which(term):
            continue
        argv = [term, "--class", "kafka-sys-health", "--title", title] if term == "kitty" else [term, "-T", title, "-e"]
        if term == "alacritty":
            argv = [term, "--class", "kafka-sys-health", "-T", title, "-e"]
        try:
            subprocess.Popen(
                argv + ["bash", "-lc", script],
                cwd=str(cwd) if cwd else None,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError:
            continue
    open_or_warn(
        [
            "notify-send",
            "-u",
            "critical",
            "Kafka · SYSTEM",
            "Không có terminal (kitty/foot/alacritty) để chạy: " + title,
        ]
    )
    return False


def open_or_warn(argv):
    """Mở app phụ (thunar, imv…); thiếu thì báo dunst thay vì bấm mà không có gì xảy ra."""
    try:
        if not _which(argv[0]):
            raise OSError(argv[0])
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        if argv[0] != "notify-send" and _which("notify-send"):
            subprocess.Popen(["notify-send", "Kafka · SYSTEM", "Thiếu chương trình: " + argv[0]])
        return False


# ---------------------------------------------------------------- hook cảnh báo


def alert(severity, title, body, tag=""):
    """notify.command của pc-health-watch → bảng giữa màn hình kiểu game (alert-popup.py --kind health).

    Hook đặt kèm `notify.desktop = false` nên chính hàm này gửi dunst với category kafka.alert.popup
    (rule trong dunstrc: chỉ vào lịch sử, không hiện hộp trùng), như alert-watch.py.
    """
    level = {"critical": "critical", "warning": "warn", "info": "ok", "ok": "ok"}.get(severity, "warn")
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}
    cmd = [sys.executable, str(HERE / "alert-popup.py"), "--kind", "health", "--level", level, "--title", title]
    cmd += ["--body", body] + (["--sound"] if level == "critical" else [])
    cmd += ["--tag", tag or ""]
    shown = False
    try:
        proc = subprocess.Popen(cmd, **quiet)
        try:  # bảng sống ≥ 1.5s (hoặc thoát 0 = đã giao cho bản đang mở) mới coi là đã hiện
            shown = proc.wait(1.5) == 0
        except subprocess.TimeoutExpired:
            shown = True
    except OSError:
        pass
    urgency = {"critical": "critical", "warn": "normal"}.get(level, "low")
    stack = "string:x-dunst-stack-tag:kafka-health-" + (tag or "alert")
    note = ["notify-send", "-a", "PC Health Watch", "-u", urgency, "-i", "dialog-warning", "-h", stack]
    try:  # có bảng: dunst chỉ ghi lịch sử (rule kafka-alert-popup); không có bảng: dunst hiện hộp như thường
        subprocess.Popen(note + (["-c", "kafka.alert.popup"] if shown else []) + [title, body], **quiet)
    except OSError:
        pass
    return shown


# ---------------------------------------------------------------- popup


_LOCK = None


def acquire_singleton():
    """Một bản bằng flock; đang có bản mở thì đóng nó (bấm lại = đóng) và trả False."""
    global _LOCK
    import fcntl

    _LOCK = open(RUNTIME / "kafka-sys-health.lock", "w")
    try:
        fcntl.flock(_LOCK.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            old = int(PIDFILE.read_text().strip())
            with open("/proc/%d/cmdline" % old, "rb") as f:
                if b"sys-health" in f.read():
                    os.kill(old, signal.SIGTERM)
        except (OSError, ValueError):
            pass
        return False
    PIDFILE.write_text(str(os.getpid()), encoding="ascii")
    return True


def release_singleton():
    try:
        if PIDFILE.read_text().strip() == str(os.getpid()):
            PIDFILE.unlink()
    except OSError:
        pass


def popup(page):
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, GtkLayerShell

    sys.path.insert(0, str(HERE))
    import kafka_theme as kt

    CSS = """
    * { font-family: 'FiraCode Nerd Font'; color: #fbf7fd; font-size: 11.5pt; }
    window { background: transparent; }
    .panel { margin: 48px 56px 0 0; padding: 12px; background: rgba(30,24,38,.97);
             border: 1px solid #382b47; border-radius: 14px; }
    .title { font-size: 13pt; font-weight: 800; padding: 2px 4px 6px; }
    .tab { padding: 4px 12px; border-radius: 8px; background: rgba(255,255,255,.06); border: none; font-weight: 700; }
    .tab:hover { background: rgba(255,255,255,.17); }
    .tab.on { background: #c94785; }
    .section { font-size: 10pt; font-weight: 800; color: #e0559a; padding: 10px 4px 4px; }
    .row { padding: 6px 8px; border-radius: 10px; background: rgba(255,255,255,.06); }
    .muted { color: #a091b1; font-size: 10pt; }
    .warning { color: #f2c46d; } .critical { color: #ff5c7a; } .ok { color: #7be0a0; }
    .big { font-size: 20pt; }
    .act { padding: 6px 10px; border-radius: 10px; background: rgba(255,255,255,.06); border: none; }
    .act:hover { background: rgba(255,255,255,.17); box-shadow: inset 0 0 0 1px rgba(255,255,255,.22); }
    levelbar trough { min-height: 8px; border-radius: 4px; background: rgba(255,255,255,.08); border: none; }
    levelbar block.filled { border-radius: 4px; background: #c94785; border: none; }
    levelbar block.filled.high { background: #f2c46d; } levelbar block.filled.full { background: #ff5c7a; }
    levelbar block.empty { background: transparent; border: none; }
    """

    class Popup(Gtk.Window):
        def __init__(self):
            super().__init__(title="kafka-sys-health")
            prov = Gtk.CssProvider()
            prov.load_from_data(CSS.encode())
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
            )
            self.pixel = kt.apply(
                kt.panel(".panel", "8px", titled=True)
                + f".row, .act, .tab {{ {kt.CARD} }} .act:hover, .tab:hover {{ {kt.CARD_HOVER} }} .tab.on {{ {kt.CARD_ON} }}"
                f" levelbar trough {{ {kt.CARD_FLAT} }} levelbar block.filled {{ border-radius: 0; }}"
            )
            self.set_decorated(False)
            self.set_app_paintable(True)
            visual = self.get_screen().get_rgba_visual()
            if visual:
                self.set_visual(visual)
            GtkLayerShell.init_for_window(self)
            GtkLayerShell.set_namespace(self, "kafka-sys-health")
            GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
            for edge in (
                GtkLayerShell.Edge.TOP,
                GtkLayerShell.Edge.BOTTOM,
                GtkLayerShell.Edge.LEFT,
                GtkLayerShell.Edge.RIGHT,
            ):
                GtkLayerShell.set_anchor(self, edge, True)
            GtkLayerShell.set_exclusive_zone(self, -1)
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.EXCLUSIVE)
            self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            self.connect("button-press-event", self.outside_click)
            self.connect("key-press-event", lambda _w, e: e.keyval == Gdk.KEY_Escape and Gtk.main_quit())
            self.grub = find_repo("grub-theme-3os", "KAFKA_GRUB_REPO")
            self.health_repo = find_repo("pc-health-watch", "KAFKA_HEALTH_REPO")
            self.report = None  # healthwatch report --json (luồng phụ)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            outer.get_style_context().add_class("panel")
            outer.set_halign(Gtk.Align.END)
            outer.set_valign(Gtk.Align.START)
            outer.set_size_request(440, -1)
            self.outer = outer
            self.add(outer)
            title = kt.title_label("SYSTEM") if self.pixel else None
            if title is None:
                title = self.label("Hệ thống", "title")
            outer.pack_start(title, False, False, 0)
            tabs = Gtk.Box(spacing=6)
            self.tabs = {}
            for key, text in (("health", "\U000f05f6  Sức khỏe"), ("boot", "\U000f0425  Khởi động")):
                b = Gtk.Button(label=text)
                b.get_style_context().add_class("tab")
                b.connect("clicked", lambda _b, k=key: self.show_page(k))
                tabs.pack_start(b, False, False, 0)
                self.tabs[key] = b
            outer.pack_start(tabs, False, False, 4)
            self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            outer.pack_start(self.content, False, False, 0)
            self.page = None
            self.show_page(page)
            GLib.timeout_add_seconds(5, self.tick)
            threading.Thread(target=self.load_report, daemon=True).start()

        # -- tiện ích widget
        def label(self, text, *classes, wrap=False, xalign=0.0):
            lb = Gtk.Label(label=text, xalign=xalign)
            lb.set_line_wrap(wrap)
            if wrap:
                lb.set_max_width_chars(46)
            for c in classes:
                lb.get_style_context().add_class(c)
            return lb

        def section(self, text):
            self.content.pack_start(self.label(text, "section"), False, False, 0)

        def action(self, text, sub, fn, box=None):
            b = Gtk.Button()
            b.get_style_context().add_class("act")
            v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            v.pack_start(self.label(text), False, False, 0)
            if sub:
                v.pack_start(self.label(sub, "muted", wrap=True), False, False, 0)
            b.add(v)
            b.connect("clicked", lambda _b: (fn(), Gtk.main_quit()))
            (box or self.content).pack_start(b, False, False, 0)
            return b

        def outside_click(self, _w, event):
            a = self.outer.get_allocation()
            if not (a.x <= event.x <= a.x + a.width and a.y <= event.y <= a.y + a.height):
                Gtk.main_quit()
            return False

        def clear(self):
            for child in self.content.get_children():
                self.content.remove(child)

        def show_page(self, key):
            self.page = key
            for k, b in self.tabs.items():
                ctx = b.get_style_context()
                (ctx.add_class if k == key else ctx.remove_class)("on")
            self.render()

        def render(self):
            self.clear()
            (self.page_health if self.page == "health" else self.page_boot)()
            self.content.show_all()

        def signature(self):
            status, wd = read_status(), read_watchdog()
            active = [(a.get("severity"), a.get("title"), a.get("body")) for a in (status or {}).get("active") or []]
            names = [m[0] for m in metrics((status or {}).get("snapshot"))]
            frozen = bool(wd and wd.get("frozen"))
            return (status is None, tuple(active), tuple(names), bool(wd), frozen, self.report is not None), status, wd

        def tick(self):
            if self.page != "health":
                return True
            sig, status, wd = self.signature()
            if sig != self.last_sig:
                self.render()
                return True
            for name, pct, txt in metrics((status or {}).get("snapshot")):
                if name in self.meters:
                    bar, label = self.meters[name]
                    bar.set_value(max(0.0, min(100.0, float(pct or 0))))
                    label.set_text(txt)
            if wd and self.wd_label is not None:
                self.wd_label.set_text(self.wd_text(wd))
            return True

        @staticmethod
        def wd_text(wd):
            state = "NGHI ĐƠ %.0f s" % (wd.get("elapsed") or 0) if wd.get("frozen") else "bình thường"
            return "Watchdog: mode=%s → %s · %s" % (wd.get("mode"), wd.get("action"), state)

        def load_report(self):
            hw = _which("healthwatch")
            if not hw:
                return
            try:
                p = subprocess.run([hw, "report", "--json"], capture_output=True, text=True, timeout=20)
                self.report = json.loads(p.stdout) if p.returncode == 0 else None
            except (OSError, subprocess.SubprocessError, ValueError):
                self.report = None
            GLib.idle_add(lambda: self.page == "health" and self.render())

        # -- trang Sức khỏe
        def page_health(self):
            self.meters, self.wd_label = {}, None
            self.last_sig = self.signature()[0]
            if not installed():
                self.content.pack_start(self.label("Chưa cài pc-health-watch.", "warning"), False, False, 0)
                self.content.pack_start(
                    self.label("Cài bằng: ./install.sh --health (trong repo custom_desktop)", "muted", wrap=True),
                    False,
                    False,
                    0,
                )
                return
            status, wd = read_status(), read_watchdog()
            if status is None:
                row = Gtk.Box(spacing=8)
                row.get_style_context().add_class("row")
                row.pack_start(self.label(ICON_OFF, "big", "warning"), False, False, 0)
                row.pack_start(
                    self.label("Daemon không chạy — số đo không cập nhật.", "warning", wrap=True), True, True, 0
                )
                self.content.pack_start(row, False, False, 0)
                self.action(
                    "Bật lại daemon",
                    "systemctl --user restart pc-health-watch",
                    lambda: subprocess.Popen(["systemctl", "--user", "restart", "pc-health-watch"]),
                )
            else:
                active = status.get("active") or []
                level = level_of(active)
                head = Gtk.Box(spacing=10)
                head.get_style_context().add_class("row")
                head.pack_start(self.label(ICON_OK if level == "ok" else ICON_WARN, "big", level), False, False, 0)
                text = "Máy khỏe — không có cảnh báo" if not active else "%d cảnh báo đang bật" % len(active)
                head.pack_start(self.label(text, level), True, True, 0)
                self.content.pack_start(head, False, False, 0)
                for a in active:
                    sev = "critical" if a.get("severity") == "critical" else "warning"
                    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                    box.get_style_context().add_class("row")
                    box.pack_start(self.label(a.get("title") or "?", sev, wrap=True), False, False, 0)
                    if a.get("body"):
                        box.pack_start(self.label(a["body"], "muted", wrap=True), False, False, 0)
                    self.content.pack_start(box, False, False, 0)
                self.section("SỐ ĐO")
                grid = Gtk.Grid(column_spacing=10, row_spacing=4)
                for i, (name, pct, txt) in enumerate(metrics(status.get("snapshot"))):
                    grid.attach(self.label(name), 0, i, 1, 1)
                    bar = Gtk.LevelBar(min_value=0, max_value=100)
                    bar.set_value(max(0.0, min(100.0, float(pct or 0))))
                    bar.add_offset_value("high", 80)
                    bar.add_offset_value("full", 95)
                    bar.set_size_request(120, -1)
                    bar.set_valign(Gtk.Align.CENTER)
                    grid.attach(bar, 1, i, 1, 1)
                    value = self.label(txt, "muted")
                    grid.attach(value, 2, i, 1, 1)
                    self.meters[name] = (bar, value)
                self.content.pack_start(grid, False, False, 2)
            if wd:
                cls = "critical" if wd.get("frozen") else "muted"
                self.wd_label = self.label(self.wd_text(wd), cls)
                self.content.pack_start(
                    self.wd_label,
                    False,
                    False,
                    4,
                )
            self.section("LẦN KHỞI ĐỘNG TRƯỚC")
            rep = self.report
            if rep is None:
                self.content.pack_start(self.label("Đang phân tích…", "muted"), False, False, 0)
            else:
                clean = rep.get("clean")
                verdict = {True: ("Tắt máy sạch", "ok"), False: ("TẮT ĐỘT NGỘT / đơ", "critical")}.get(
                    clean, ("Không rõ", "muted")
                )
                self.content.pack_start(self.label(verdict[0], verdict[1]), False, False, 0)
                for f in (rep.get("findings") or [])[:3]:
                    sev = {"critical": "critical", "warning": "warning"}.get(f.get("severity"), "muted")
                    self.content.pack_start(self.label("• " + (f.get("text") or ""), sev, wrap=True), False, False, 0)
            self.section("CÔNG CỤ")
            grid = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
            acts = (
                ("Báo cáo đầy đủ", "healthwatch report | less -R"),
                ("Kiểm tra cài đặt", "healthwatch check"),
                ("Lịch sử 30 phút", "healthwatch history -m 30 | less -R"),
                ("Log trực tiếp", "journalctl --user -u pc-health-watch -f"),
            )
            for i, (text, cmd) in enumerate(acts):
                b = Gtk.Button(label=text)
                b.get_style_context().add_class("act")
                b.connect("clicked", lambda _b, t=text, c=cmd: (in_terminal(t, c), Gtk.main_quit()))
                grid.attach(b, i % 2, i // 2, 1, 1)
            self.content.pack_start(grid, False, False, 0)
            if self.health_repo:
                self.action(
                    "Cập nhật pc-health-watch",
                    "Chạy lại install.sh từ repo (%s)" % self.health_repo.name,
                    lambda: in_terminal("pc-health-watch", "./install.sh && healthwatch check", cwd=self.health_repo),
                )

        # -- trang Khởi động
        def page_boot(self):
            repo = self.grub
            if repo is None:
                self.content.pack_start(self.label("Không tìm thấy repo grub-theme-3os.", "warning"), False, False, 0)
                self.content.pack_start(
                    self.label(
                        "Clone cạnh repo custom_desktop, vào ~/Desktop, hoặc đặt KAFKA_GRUB_REPO.", "muted", wrap=True
                    ),
                    False,
                    False,
                    0,
                )
                return
            mode = boot_mode(repo)
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            row.get_style_context().add_class("row")
            row.pack_start(self.label("Menu khởi động: " + BOOT_MODES.get(mode, mode)), False, False, 0)
            row.pack_start(self.label(str(repo).replace(str(Path.home()), "~"), "muted"), False, False, 0)
            self.content.pack_start(row, False, False, 0)
            for name in ("preview-kafka.png", "preview.png"):
                path = repo / name
                if path.exists():
                    try:
                        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 416, 234, True)
                        img = Gtk.EventBox()
                        img.add(Gtk.Image.new_from_pixbuf(pb))
                        img.set_tooltip_text("Bấm để xem ảnh to (%s)" % name)
                        img.connect(
                            "button-press-event",
                            lambda *_a, p=path: (open_or_warn(["imv", str(p)]), Gtk.main_quit()),
                        )
                        self.content.pack_start(img, False, False, 4)
                    except GLib.Error:
                        pass
                    break
            self.section("LỆNH (install.sh)")
            self.content.pack_start(
                self.label(
                    "Lệnh có ổ khoá cần sudo: mở trong kitty, bạn tự gõ mật khẩu để xác nhận.", "muted", wrap=True
                ),
                False,
                False,
                0,
            )
            bad = uuid_mismatches(repo)
            if bad:
                warn = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                warn.get_style_context().add_class("row")
                warn.pack_start(
                    self.label("UUID phân vùng không khớp — đã khoá lệnh sudo", "critical"), False, False, 0
                )
                for line in bad:
                    warn.pack_start(self.label(line, "muted", wrap=True), False, False, 0)
                warn.pack_start(self.label("Sửa lib/config.sh cho đúng máy này rồi mở lại.", "muted"), False, False, 0)
                self.content.pack_start(warn, False, False, 0)
            for text, sub, args, sudo, undo in BOOT_ACTIONS:
                cmd = ("./install.sh " + " ".join(shlex.quote(a) for a in args)).strip()
                if sudo:
                    cmd = confirm_script(text, sub, "sudo " + cmd)
                row = Gtk.Box(spacing=6)
                btn = self.action(
                    ("\U000f033e  " if sudo else "") + text,
                    sub,
                    lambda c=cmd, t=text: in_terminal(t, c, cwd=repo),
                    box=row,
                )
                row.set_child_packing(btn, True, True, 0, Gtk.PackType.START)
                btn.set_sensitive(not (sudo and bad))
                if undo:
                    ucmd = confirm_script(
                        "Hoàn tác: " + text,
                        "chạy sudo ./install.sh " + " ".join(undo),
                        "sudo ./install.sh " + " ".join(undo),
                    )
                    ub = Gtk.Button(label="\U000f054c")  # undo
                    ub.get_style_context().add_class("act")
                    ub.set_tooltip_text("Hoàn tác: sudo ./install.sh " + " ".join(undo))
                    ub.connect(
                        "clicked",
                        lambda _b, c=ucmd, t=text: (in_terminal("Hoàn tác: " + t, c, cwd=repo), Gtk.main_quit()),
                    )
                    ub.set_sensitive(not bad)
                    row.pack_start(ub, False, False, 0)
                self.content.pack_start(row, False, False, 0)
            self.action("Mở thư mục repo", "", lambda: open_or_warn(["thunar", str(repo)]))

    win = Popup()
    win.show_all()
    Gtk.main()


# ---------------------------------------------------------------- selftest


def selftest():
    now = time.time()
    snap = {
        "ts": now,
        "cpu": {"percent": 12.0, "iowait_percent": 1.0},
        "memory": {"used_percent": 40.0, "available_mb": 9000, "swap_total_mb": 8000, "swap_used_percent": 0.0},
        "pressure": {"memory": {"full_avg10": 0.0}, "io": {"full_avg10": 5.0}},
        "thermal": [
            {"chip": "coretemp", "label": "Core 1", "temp_c": 55.0},
            {"chip": "acer", "label": "t3", "temp_c": 71.0},
        ],
        "disks": [{"mount": "/", "used_percent": 26.0, "free_gb": 300.0}],
    }
    ok = summarize({"pid": os.getpid(), "snapshot": snap, "active": []})
    assert ok["class"] == ["ok"] and ok["text"] == ICON_OK and "Không có cảnh báo" in ok["tooltip"], ok
    assert hottest(snap) == (71.0, "acer t3")
    warn = summarize({"snapshot": snap, "active": [{"severity": "warning", "title": "RAM 91%"}]})
    assert warn["class"] == ["warning"] and "RAM 91%" in warn["tooltip"]
    crit = summarize({"snapshot": snap, "active": [{"severity": "warning"}, {"severity": "critical", "title": "x"}]})
    assert crit["class"] == ["critical"]
    frozen = summarize({"snapshot": snap, "active": []}, {"frozen": True, "elapsed": 40, "reasons": ["memory"]})
    assert frozen["class"] == ["critical", "frozen"] and "NGHI MÁY ĐƠ" in frozen["tooltip"]
    first = dict(snap, cpu={"percent": None, "iowait_percent": None}, memory={"used_percent": None})
    assert [m[0] for m in metrics(first)] == ["Nhiệt", "Nghẽn", "Đĩa /"]
    assert summarize({"snapshot": first, "active": []})["class"] == ["ok"]
    assert summarize(None, has_cli=False)["text"] == ""
    esc = summarize({"snapshot": snap, "active": [{"severity": "warning", "title": "Đã đóng <a&b>"}]})
    assert "&lt;a&amp;b&gt;" in esc["tooltip"]
    assert summarize(None, has_cli=True)["class"] == ["off"]
    assert level_of([{"severity": "info"}]) == "ok"
    import tempfile

    global DAEMON_CMDLINE
    DAEMON_CMDLINE = b"sys-health"

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "s.json"
        p.write_text(json.dumps({"pid": os.getpid(), "snapshot": snap, "active": []}))
        assert read_status(p) is not None
        assert read_status(p, now=now + STALE + 5) is None  # cũ
        assert read_status(p, now=now - STALE - 5) is None  # ts ở tương lai (đồng hồ lùi)
        p.write_text(json.dumps({"pid": os.getpid(), "boot_id": "khác", "snapshot": snap}))
        assert read_status(p) is None  # boot khác
        DAEMON_CMDLINE = b"healthwatch-khong-co"
        p.write_text(json.dumps({"pid": os.getpid(), "snapshot": snap}))
        assert read_status(p) is None  # PID sống nhưng không phải healthwatch (PID tái dùng)
        DAEMON_CMDLINE = b"sys-health"
        p.write_text(json.dumps({"pid": 2**22 + 12345, "snapshot": snap}))
        assert read_status(p) is None  # pid chết
        p.write_text("{hỏng")
        assert read_status(p) is None
        cfg = Path(d) / "lib"
        cfg.mkdir()
        (cfg / "config.sh").write_text('BOOT_MODE="${TRIBOOT_MODE:-refind}"   # x\n')
        os.environ.pop("TRIBOOT_MODE", None)
        assert boot_mode(Path(d)) == "refind"
        (cfg / "config.sh").write_text('  export BOOT_MODE="grub"\r\n')
        assert boot_mode(Path(d)) == "grub"
    assert uuid_mismatches(Path(d), runner=lambda m: "x") == []  # config.sh không có UUID -> không khoá
    c = confirm_script("A", "b 'c'", "echo OK")
    out = subprocess.run(["bash", "-c", c], input="n\n", capture_output=True, text=True).stdout
    assert "OK" not in out and "b 'c'" in out
    out = subprocess.run(["bash", "-c", c], input="y\n", capture_output=True, text=True).stdout
    assert out.rstrip().endswith("OK")
    print("sys-health.py selftest OK")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "waybar"
    if cmd == "--selftest":
        selftest()
    elif cmd == "waybar":
        waybar_loop()
    elif cmd == "alert" and len(argv) >= 4:
        alert(argv[2], argv[3], argv[4] if len(argv) > 4 else "", argv[5] if len(argv) > 5 else "")
    elif cmd == "popup":
        page = "boot" if "--page" in argv and argv[argv.index("--page") + 1 :][:1] == ["boot"] else "health"
        if not acquire_singleton():
            return
        try:
            popup(page)
        finally:
            release_singleton()
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
