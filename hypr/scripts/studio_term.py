#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Khung VTE nhỏ dùng chung cho các thao tác cài đặt dài của Kafka Studio."""

import os
import shlex
import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Vte", "2.91")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GObject, GLib, Gtk, Pango, Vte  # noqa: E402
import palette


TERM_CSS = (
    palette.gtk_defines()
    + """
.term-panel { background: @px_well; border: 1px solid @px_edge; border-radius: 10px; }
.term-title { color: @text; font-weight: bold; }
.term-state { color: #b9a9c5; }
.term-state.running { color: @accent_fg; }
.term-state.ok { color: @kind_ok; }
.term-state.error { color: #f28b9d; }
button.term-button { padding: 3px 9px; border-radius: 7px; }
"""
)


def px_css():
    """CSS bản pixel: góc vuông, viền tối và dải tiêu đề hồng."""
    return """
.term-panel { background: @px_well; border: 2px solid @px_edge; border-radius: 0; }
.term-title { background: @accent; color: #fff4fb; padding: 4px 8px; }
.term-state { color: #d5bfd5; }
button.term-button { border-radius: 0; border: 1px solid @px_edge; padding: 2px 8px; }
"""


def _cls(widget, *names):
    for name in names:
        widget.get_style_context().add_class(name)
    return widget


class TermPanel(Gtk.Box):
    """Một terminal VTE, chỉ chạy một tiến trình con tại một thời điểm."""

    __gsignals__ = {"finished": (GObject.SignalFlags.RUN_FIRST, None, (int,))}

    def __init__(self, pixel=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        _cls(self, "term-panel")
        screen = Gdk.Screen.get_default()
        if screen:
            provider = Gtk.CssProvider()
            provider.load_from_data((px_css() if pixel else TERM_CSS).encode())
            Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._pid = None
        self._on_exit = None
        self._stopping = False
        self._expanded = True

        head = Gtk.Box(spacing=7)
        self.title = _cls(Gtk.Label(label="Terminal"), "term-title")
        self.title.set_xalign(0)
        self.state = _cls(Gtk.Label(label="Sẵn sàng"), "term-state")
        self.state.set_xalign(0)
        head.pack_start(self.title, True, True, 5)
        head.pack_start(self.state, False, False, 0)
        for text, callback in (
            ("Dừng", self.stop),
            ("Sao chép", self.copy),
            ("Xoá", self.clear),
            ("Thu gọn", self.toggle),
        ):
            button = _cls(Gtk.Button(label=text), "term-button")
            button.connect("clicked", lambda _b, fn=callback: fn())
            head.pack_start(button, False, False, 0)
            if text == "Thu gọn":
                self.toggle_button = button
        self.pack_start(head, False, False, 0)

        self.terminal = Vte.Terminal()
        self.terminal.set_scrollback_lines(5000)
        self.terminal.set_font(Pango.FontDescription.from_string("Adwaita Mono, FiraCode Nerd Font Mono 10"))
        self.terminal.set_size_request(-1, 220)
        self.terminal.set_colors(
            self._color("#fbf7fd"),
            self._color("#1d1626"),
            [
                self._color(c)
                for c in (
                    "#33283d",
                    "#e06c75",
                    "#7be0a0",
                    "#f2c46d",
                    "#6fd3ff",
                    "#b99cff",
                    "#e0559a",
                    "#fbf7fd",
                    "#73647d",
                    "#f28b9d",
                    "#91e6ad",
                    "#f6d58b",
                    "#91ddff",
                    "#c9b4ff",
                    "#f27db3",
                    "#ffffff",
                )
            ],
        )
        self.terminal.set_color_cursor(self._color("#e0559a"))
        self.terminal.connect("child-exited", self._child_exited)
        self.pack_start(self.terminal, True, True, 0)
        self.show_all()

    @staticmethod
    def _color(value):
        color = Gdk.RGBA()
        color.parse(value)
        return color

    def busy(self):
        return self._pid is not None

    def run(self, argv, title, cwd=None, env=None, on_exit=None):
        if self.busy() or not argv:
            return False
        argv = [str(item) for item in argv]
        self.title.set_text(title)
        self.state.set_text("Đang chạy…")
        for cls in ("running", "ok", "error"):
            self.state.get_style_context().remove_class(cls)
        _cls(self.state, "running")
        self._on_exit = on_exit
        self._stopping = False
        self._expanded = True
        self.terminal.show()
        self.toggle_button.set_label("Thu gọn")
        self.terminal.feed(("\x1b[2m$ " + shlex.join(argv) + "\x1b[0m\r\n").encode())
        child_env = os.environ.copy()
        child_env["TERM"] = "xterm-256color"
        if env:
            child_env.update({str(k): str(v) for k, v in env.items()})
        envv = [f"{key}={value}" for key, value in child_env.items()]
        self._pid = -1  # đang khởi chạy: busy() đã True; pid thật đến ở _spawned
        try:
            self.terminal.spawn_async(
                Vte.PtyFlags.DEFAULT,
                cwd or os.getcwd(),
                argv,
                envv,
                GLib.SpawnFlags.SEARCH_PATH,  # "bash", "git", "tail"… tìm trong PATH; "./install.sh" theo cwd
                None,
                None,
                -1,
                None,
                self._spawned,
                None,
            )
        except (GLib.Error, TypeError, OSError) as e:
            self._spawn_failed(str(e))
            return False
        return True

    def _spawned(self, _terminal, pid, error, *_user):
        """Callback của spawn_async (Vte 2.91: terminal, pid, error, user_data)."""
        if error is not None or pid is None or pid < 0:
            self._spawn_failed(getattr(error, "message", "không chạy được lệnh"))
            return
        self._pid = pid

    def _spawn_failed(self, msg):
        self._pid = None
        self.state.get_style_context().remove_class("running")
        self.state.get_style_context().remove_class("ok")
        self.state.get_style_context().add_class("error")
        self.state.set_text("Lỗi khi khởi chạy")
        self.terminal.feed(("\x1b[31m" + msg + "\x1b[0m\r\n").encode())

    def _child_exited(self, _terminal, status):
        pid = self._pid
        self._pid = None
        try:
            code = os.waitstatus_to_exitcode(status)
        except (ValueError, OSError):
            code = status if status >= 0 else 1
        self.state.set_text("Đã dừng" if self._stopping else ("Xong ✓" if code == 0 else f"Lỗi (mã {code})"))
        self.state.get_style_context().remove_class("running")
        self.state.get_style_context().add_class("ok" if code == 0 and not self._stopping else "error")
        if self._on_exit:
            self._on_exit(code)
        self.emit("finished", code)
        return pid

    def stop(self):
        if not self.busy() or self._pid is None or self._pid < 0:
            return
        pid = self._pid
        self._stopping = True
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        GLib.timeout_add(3000, self._kill_if_alive, pid)

    def _kill_if_alive(self, pid):
        if self._pid == pid:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        return GLib.SOURCE_REMOVE

    def copy(self):
        self.terminal.copy_clipboard()

    def clear(self):
        if not self.busy():
            self.terminal.reset(True, True)

    def toggle(self):
        self._expanded = not self._expanded
        self.terminal.set_visible(self._expanded)
        self.toggle_button.set_label("Thu gọn" if self._expanded else "Mở rộng")


def selftest():
    Gtk.init([])
    panel = TermPanel()
    window = Gtk.OffscreenWindow()
    window.add(panel)
    window.show_all()
    result = []
    assert panel.run(["sh", "-c", "echo ok-123; exit 3"], "Tự kiểm tra", on_exit=result.append)
    assert not panel.run(["true"], "Không được chạy đồng thời")
    deadline = GLib.get_monotonic_time() + 5_000_000
    while not result and GLib.get_monotonic_time() < deadline:
        while Gtk.events_pending():
            Gtk.main_iteration()
        GLib.usleep(10_000)
    try:
        text = panel.terminal.get_text_format(Vte.Format.TEXT)
        if isinstance(text, tuple):
            text = text[0]
    except (AttributeError, TypeError):
        text = panel.terminal.get_text(lambda *_args: True)[0]
    assert result == [3] and "ok-123" in text
    print("studio_term.py selftest OK")


def demo():
    Gtk.init([])
    win = Gtk.Window(title="TermPanel demo")
    panel = TermPanel()
    win.add(panel)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    panel.run(["bash", "-c", "for i in 1 2 3; do echo dòng $i; sleep 0.3; done"], "Demo")
    Gtk.main()


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--demo" in sys.argv:
        demo()
    else:
        print("Dùng --demo hoặc --selftest")
