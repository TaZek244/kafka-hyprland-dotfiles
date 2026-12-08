#!/usr/bin/env python3
"""privacy.py — ô Waybar `custom/privacy` báo app đang dùng MICRO hoặc CAMERA (ý tưởng widget privacy của Noctalia).

Chạy liên tục (exec, không interval): micro theo sự kiện `pactl subscribe` (dự phòng 30s), camera quét
/proc/*/fd tìm /dev/video* mỗi 3s. Chỉ in khi đổi; không có gì → text rỗng = Waybar ẩn ô. SIGUSR1 = kiểm lại.
Bỏ qua: luồng ghi từ source monitor (cava, ghi âm loa), peak meter của pavucontrol.

  privacy.py            chạy cho Waybar          privacy.py --once | --json | --selftest
"""

import ctypes
import glob
import json
import os
import signal
import subprocess
import sys
import threading
import time

MIC_GLYPH = "\U000f036c"
CAM_GLYPH = "\U000f0567"


def _die_with_parent():
    """Cho tiến trình con nhận SIGTERM khi tiến trình cha chết."""
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)
    except Exception:
        pass


def _pactl_json(args):
    try:
        result = subprocess.run(
            ["pactl", "-f", "json", "list", *args],
            capture_output=True,
            text=True,
            timeout=4,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def _properties(item):
    props = item.get("properties", {})
    return props if isinstance(props, dict) else {}


def parse_micro_apps(source_outputs, sources):
    """Lọc source-output thật và trả về tên ứng dụng dùng micro."""
    source_map = {}
    for source in sources if isinstance(sources, list) else []:
        index = source.get("index")
        source_map[index] = source

    names = []
    for output in source_outputs if isinstance(source_outputs, list) else []:
        source = source_map.get(output.get("source"), {})
        source_name = str(source.get("name", output.get("name", "")))
        monitor_of_sink = source.get("monitor_of_sink", "n/a")
        if source_name.endswith(".monitor") or monitor_of_sink not in (None, "", "n/a", -1):
            continue
        props = _properties(output)
        binary = props.get("application.process.binary", "")
        app_id = props.get("application.id", "")
        media_name = props.get("media.name", "")
        if binary == "cava" or app_id == "org.PulseAudio.pavucontrol" or "Peak detect" in media_name:
            continue
        name = props.get("application.name") or binary or "?"
        if name not in names:
            names.append(name)
    return names


def scan_camera(proc_root="/proc"):
    """Tìm các PID đang giữ descriptor tới thiết bị video."""
    names = []
    for fd_dir in glob.glob(os.path.join(proc_root, "[0-9]*", "fd")):
        pid = os.path.basename(os.path.dirname(fd_dir))
        try:
            links = os.listdir(fd_dir)
        except OSError:
            continue
        if not any(_is_video_link(fd_dir, fd) for fd in links):
            continue
        try:
            with open(os.path.join(proc_root, pid, "comm"), encoding="utf-8") as file:
                name = file.read().strip() or "?"
        except OSError:
            name = "?"
        if name not in names:
            names.append(name)
    return names


def _is_video_link(fd_dir, fd):
    try:
        return os.readlink(os.path.join(fd_dir, fd)).startswith("/dev/video")
    except OSError:
        return False


def state_output(micro, camera):
    """Tạo dict JSON cho Waybar từ hai danh sách ứng dụng."""
    micro = list(micro)
    camera = list(camera)
    icons = [glyph for glyph, present in ((MIC_GLYPH, micro), (CAM_GLYPH, camera)) if present]
    lines = []
    if micro:
        lines.append("Micro: " + ", ".join(micro))
    if camera:
        lines.append("Camera: " + ", ".join(camera))
    classes = (["mic"] if micro else []) + (["cam"] if camera else [])
    return {"text": " ".join(icons), "tooltip": "\n".join(lines), "class": classes}


def read_state():
    return state_output(parse_micro_apps(_pactl_json(["source-outputs"]), _pactl_json(["sources"])), scan_camera())


class Privacy:
    def __init__(self):
        self.wake = threading.Event()
        self.last = None
        self.micro = []
        signal.signal(signal.SIGUSR1, lambda *_: self.wake.set())

    def refresh_micro(self):
        self.micro = parse_micro_apps(_pactl_json(["source-outputs"]), _pactl_json(["sources"]))

    def emit(self):
        current = state_output(self.micro, scan_camera())
        encoded = json.dumps(current, ensure_ascii=False, separators=(",", ":"))
        if encoded != self.last:
            self.last = encoded
            try:
                print(encoded, flush=True)
            except BrokenPipeError:
                os._exit(0)

    def watch_pactl(self):
        while True:
            try:
                process = subprocess.Popen(
                    ["pactl", "subscribe"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    preexec_fn=_die_with_parent,
                )
                for line in process.stdout or []:
                    if "source-output" in line:
                        self.wake.set()
            except OSError:
                pass
            time.sleep(5)

    def loop(self):
        threading.Thread(target=self.watch_pactl, daemon=True).start()
        self.refresh_micro()
        self.emit()
        micro_due = time.monotonic() + 30
        while True:
            # camera: quét mỗi 3s; micro: chỉ hỏi pactl khi có sự kiện source-output/SIGUSR1 hoặc quá 30s
            woke = self.wake.wait(3)
            self.wake.clear()
            now = time.monotonic()
            if woke or now >= micro_due:
                self.refresh_micro()
                micro_due = now + 30
            self.emit()


def selftest():
    outputs = [
        {"source": 1, "properties": {"application.name": "Zoom"}},
        {"source": 2, "properties": {"application.name": "Monitor"}},
        {"source": 3, "properties": {"application.process.binary": "cava"}},
        {"source": 4, "properties": {"application.id": "org.PulseAudio.pavucontrol"}},
        {"source": 1, "properties": {"media.name": "Peak detect"}},
        {"source": 1, "properties": {"application.process.binary": "mystery"}},
    ]
    sources = [
        {"index": 1, "name": "alsa_input.pci"},
        {"index": 2, "name": "alsa_output.monitor", "monitor_of_sink": 8},
        {"index": 3, "name": "input"},
        {"index": 4, "name": "input"},
    ]
    assert parse_micro_apps(outputs, sources) == ["Zoom", "mystery"]
    result = state_output(["Zoom"], ["pipewire"])
    assert result["text"] == f"{MIC_GLYPH} {CAM_GLYPH}"
    assert result["class"] == ["mic", "cam"] and result["tooltip"] == "Micro: Zoom\nCamera: pipewire"
    assert state_output([], []) == {"text": "", "tooltip": "", "class": []}
    print("privacy.py selftest OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--once" in sys.argv:
        print(json.dumps(read_state(), ensure_ascii=False))
        sys.exit(0)
    if "--json" in sys.argv:
        print(json.dumps(read_state(), ensure_ascii=False, indent=2))
        sys.exit(0)
    Privacy().loop()
