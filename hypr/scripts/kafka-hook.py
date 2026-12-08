#!/usr/bin/env python3
"""Chạy các hook Kafka theo sự kiện Hyprland.

Thiết kế cố ý chịu lỗi: hook chỉ là tác vụ phụ, vì vậy lỗi cấu hình hay lỗi
khởi động một lệnh không được làm hỏng tiến trình gọi nó.
"""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAX_LOG = 200 * 1024
KNOWN_EVENTS = {
    "started": ("đăng nhập, Hyprland vừa chạy", ()),
    "theme_changed": ("đổi theme", ("MODE=flat|pixel",)),
    "palette_changed": ("đổi bảng màu", ()),
    "wallpaper_changed": ("đổi hình nền", ("PATH",)),
    "session_locked": ("khóa phiên", ()),
    "session_unlocked": ("mở khóa phiên", ()),
    "ac_changed": ("đổi trạng thái nguồn điện", ("ONLINE=0|1", "PERCENT")),
}


def repo_root():
    scripts = Path(__file__).resolve().parent
    return scripts.parent.parent


def state_home():
    return Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser()


def log_path():
    return state_home() / "kafka" / "hooks.log"


def write_log(message):
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > MAX_LOG:
            rotated = path.with_name("hooks.log.1")
            try:
                rotated.unlink()
            except FileNotFoundError:
                pass
            path.replace(rotated)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {message}\n")
    except OSError:
        pass


def command_text(command):
    if isinstance(command, str):
        return command
    if isinstance(command, list):
        return shlex.join(str(item) for item in command)
    return repr(command)


def read_json(path, label):
    try:
        with path.open(encoding="utf-8") as stream:
            value = json.load(stream)
        hooks = value.get("hooks", {}) if isinstance(value, dict) else {}
        return hooks if isinstance(hooks, dict) else {}
    except (OSError, json.JSONDecodeError, AttributeError) as error:
        write_log(f"lỗi JSON {label}: {error}")
        return {}


def load_hooks():
    default = Path(os.environ.get("KAFKA_HOOKS_DEFAULT", repo_root() / "hypr" / "hooks.json"))
    merged = dict(read_json(default, str(default)))
    override = state_home() / "kafka" / "overrides" / "hooks.json"
    if override.exists():
        merged.update(read_json(override, str(override)))
    return merged, override


def valid_commands(value):
    return value if isinstance(value, list) else []


def fire(event, pairs):
    hooks, _ = load_hooks()
    commands = valid_commands(hooks.get(event, []))
    if not commands:
        return 0
    if event not in KNOWN_EVENTS:
        write_log(f"cảnh báo sự kiện lạ {event}")
    env = os.environ.copy()
    env["KAFKA_EVENT"] = event
    for key, value in pairs.items():
        env[f"KAFKA_{key.upper()}"] = value
    for command in commands:
        text = command_text(command)
        try:
            if isinstance(command, str):
                argv = ["sh", "-c", command]
            elif isinstance(command, list) and command and all(isinstance(item, str) for item in command):
                argv = command
            else:
                raise ValueError("lệnh phải là chuỗi hoặc mảng chuỗi không rỗng")
            log_path().parent.mkdir(parents=True, exist_ok=True)
            with log_path().open("a", encoding="utf-8") as stderr:
                process = subprocess.Popen(
                    argv,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr,
                    start_new_session=True,
                )
            write_log(f"{event} {text} {process.pid}")
        except (OSError, ValueError) as error:
            write_log(f"{event} {text} lỗi: {error}")
    return 0


def list_hooks():
    hooks, override = load_hooks()
    for event, commands in hooks.items():
        marker = " [ghi đè]" if override.exists() and event in read_json(override, str(override)) else ""
        print(f"{event}{marker}:")
        for command in valid_commands(commands):
            print(f"  {command_text(command)}")


def print_events():
    for event, (description, variables) in KNOWN_EVENTS.items():
        extra = ", ".join(f"KAFKA_{item}" for item in variables) or "không có biến thêm"
        print(f"{event}: {description} ({extra})")


def selftest():
    with tempfile.TemporaryDirectory(prefix="kafka-hook-") as temp:
        root = Path(temp)
        state = root / "state"
        default = root / "hooks.json"
        output = root / "env.txt"
        command = [
            sys.executable,
            "-c",
            "import os, pathlib; pathlib.Path(os.environ['KAFKA_TEST_OUT']).write_text(os.environ['KAFKA_EVENT'] + ' ' + os.environ['KAFKA_MODE'])",
        ]
        default.write_text(json.dumps({"hooks": {"started": [["bad"]], "theme_changed": [command]}}), encoding="utf-8")
        override_dir = state / "kafka" / "overrides"
        override_dir.mkdir(parents=True)
        (override_dir / "hooks.json").write_text(json.dumps({"hooks": {"theme_changed": [command]}}), encoding="utf-8")
        old_state = os.environ.get("XDG_STATE_HOME")
        old_default = os.environ.get("KAFKA_HOOKS_DEFAULT")
        os.environ["XDG_STATE_HOME"] = str(state)
        os.environ["KAFKA_HOOKS_DEFAULT"] = str(default)
        os.environ["KAFKA_TEST_OUT"] = str(output)
        try:
            fire("theme_changed", {"mode": "pixel"})
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not output.exists():
                time.sleep(0.02)
            assert output.read_text(encoding="utf-8") == "theme_changed pixel"
            default.write_text("{ hỏng", encoding="utf-8")
            fire("started", {})
            log = log_path()
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_bytes(b"x" * (MAX_LOG + 1))
            fire("theme_changed", {"mode": "flat"})
            assert (log.parent / "hooks.log.1").exists()
        finally:
            if old_state is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = old_state
            if old_default is None:
                os.environ.pop("KAFKA_HOOKS_DEFAULT", None)
            else:
                os.environ["KAFKA_HOOKS_DEFAULT"] = old_default
            os.environ.pop("KAFKA_TEST_OUT", None)
    print("selftest: PASS")
    return 0


def main(argv):
    if argv == ["--selftest"]:
        return selftest()
    if not argv:
        print("Dùng: fire EVENT [KEY=VAL ...] | list | events", file=sys.stderr)
        return 2
    if argv[0] == "fire" and len(argv) >= 2:
        pairs = {}
        for item in argv[2:]:
            if "=" not in item:
                write_log(f"fire {argv[1]} lỗi: tham số không phải KEY=VAL: {item}")
                continue
            key, value = item.split("=", 1)
            pairs[key] = value
        return fire(argv[1], pairs)
    if argv == ["list"]:
        list_hooks()
        return 0
    if argv == ["events"]:
        print_events()
        return 0
    print("Dùng: fire EVENT [KEY=VAL ...] | list | events", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
