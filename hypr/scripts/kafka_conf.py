#!/usr/bin/env python3
"""kafka_conf.py — file cấu hình MẶC ĐỊNH trong repo + bản GHI ĐÈ của người dùng.

Ý tưởng (tham khảo Noctalia: config.toml của người dùng ≠ settings.toml do GUI ghi): Kafka Studio và các
bảng chỉnh KHÔNG ghi thẳng vào file trong repo (làm bẩn `git diff`), mà ghi bản ghi đè ở
    ${XDG_STATE_HOME:-~/.local/state}/kafka/overrides/<tên file>
Script đọc cấu hình gọi `resolve(rel)`: có bản ghi đè thì dùng nó, không thì dùng file trong repo.
"Về mặc định" = xoá bản ghi đè (`reset(rel)`).

Dùng cho: hypr/alerts.json, waybar/dock-pins.json (thay CẢ file), hypr/palette.json (palette.py gộp TỪNG màu),
hypr/hooks.json (kafka-hook.py gộp theo sự kiện).

  kafka_conf.py path <rel>     in đường dẫn đang dùng (bash gọi được)
  kafka_conf.py --selftest
"""

import json
import os
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(SCRIPT_DIR))


def override_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "kafka", "overrides")


def repo_path(rel):
    """Đường dẫn file mặc định trong repo (rel = "hypr/alerts.json")."""
    return os.path.join(REPO, rel)


def override_path(rel):
    """Đường dẫn bản ghi đè (theo TÊN file: alerts.json, dock-pins.json…)."""
    return os.path.join(override_dir(), os.path.basename(rel))


def has_override(rel):
    return os.path.isfile(override_path(rel))


def resolve(rel):
    """File nên đọc: bản ghi đè nếu có, không thì bản trong repo."""
    p = override_path(rel)
    return p if os.path.isfile(p) else repo_path(rel)


def load_json(path, default=None):
    """Đọc JSON; thiếu/hỏng → default (không bao giờ ném lỗi)."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_override(rel, data, indent=2):
    """Ghi bản ghi đè nguyên tử (file tạm cùng thư mục + os.replace). Trả về đường dẫn."""
    path = override_path(rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def reset(rel):
    """Xoá bản ghi đè → về mặc định trong repo. Trả về True nếu đã có bản ghi đè."""
    try:
        os.unlink(override_path(rel))
        return True
    except FileNotFoundError:
        return False


def deep_merge(base, extra):
    """Gộp dict lồng nhau: khoá trong extra thắng; dict gộp tiếp, kiểu khác thay hẳn."""
    out = dict(base) if isinstance(base, dict) else {}
    if not isinstance(extra, dict):
        return out
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def selftest():
    ok = True

    def check(name, cond):
        nonlocal ok
        print(("OK   " if cond else "FAIL ") + name)
        ok = ok and bool(cond)

    with tempfile.TemporaryDirectory() as td:
        old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = td
        try:
            rel = "hypr/alerts.json"
            check("chưa ghi đè → file repo", resolve(rel) == repo_path(rel) and not has_override(rel))
            p = write_override(rel, {"a": 1})
            check("ghi đè nằm trong state", p.startswith(td) and p.endswith("/kafka/overrides/alerts.json"))
            check("có ghi đè → dùng nó", resolve(rel) == p and load_json(resolve(rel)) == {"a": 1})
            check("reset xoá", reset(rel) and not has_override(rel) and not reset(rel))
            with open(os.path.join(td, "x.json"), "w") as f:
                f.write("{hỏng")
            check("JSON hỏng → default", load_json(os.path.join(td, "x.json"), {}) == {})
            check(
                "deep_merge",
                deep_merge({"a": {"x": 1, "y": 2}, "b": 1}, {"a": {"y": 3}, "c": 4})
                == {"a": {"x": 1, "y": 3}, "b": 1, "c": 4},
            )
        finally:
            if old is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = old
    return 0 if ok else 1


def main(argv):
    if argv[:1] == ["--selftest"]:
        return selftest()
    if len(argv) == 2 and argv[0] == "path":
        print(resolve(argv[1]))
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
