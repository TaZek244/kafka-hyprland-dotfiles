#!/usr/bin/env python3
"""palette.py — bảng màu Kafka theo VAI TRÒ (hypr/palette.json): MỘT nguồn màu cho mọi app.

Ba lớp (kiểu Luciole: mặc định → sinh tự động → người dùng chỉnh), gộp TỪNG màu:
  1. hypr/palette.json                                   mặc định trong repo
  2. ~/.local/state/kafka/overrides/palette-wall.json    sinh từ hình nền khi bật "Màu theo hình nền" (wallcolor.py)
  3. ~/.local/state/kafka/overrides/palette.json         người dùng chỉnh (Kafka Studio › Màu sắc) — luôn thắng

`build` sinh mọi file màu (chỉ ghi file có nội dung đổi):
  waybar/palette.css, walker/themes/<theme>/palette.css, gtk/gtk-{3,4}.0/palette.css   @define-color cho CSS GTK
  rofi/palette.rasi                     biến rofi (@accent, bản alpha @accent-a05 … @accent-a95)
  hypr/palette.lua                      bảng Lua cho hyprland.lua (viền cửa sổ)
  templates/<đường dẫn>  →  <đường dẫn>  mẫu kitty/dunst/btop/hyprlock/hyprshell: {{vai_trò|bộ lọc}}
`apply` = build + nạp lại đúng app có file đổi (Waybar, kitty, dunst, walker, hyprshell, Hyprland, khung pixel,
popup chạy nền). App GTK3/GTK4 đang mở (Thunar…) phải mở lại; rofi/btop/hyprlock đọc lúc mở.

  palette.py build | apply             sinh file màu / sinh + nạp lại app
  palette.py show [--json] | get ROLE [--rgb]
  palette.py set ROLE VALUE | reset [ROLE]          lớp 3 (người dùng)
  palette.py mode [fixed|wallpaper]                 xem / đặt nguồn màu (~/.local/state/kafka/palette-source)
  palette.py from-wallpaper [ẢNH]                   sinh lớp 2 từ ảnh (mặc định: hình nền đang dùng) rồi apply
  palette.py on-wallpaper ẢNH                       wallpaper-cycle.sh gọi: chỉ chạy khi mode = wallpaper
  palette.py clear-wallpaper                        bỏ lớp 2 (về màu Kafka) rồi apply
  palette.py --selftest

Python:  import palette; palette.rgb("accent", (0xC9, 0x47, 0x85)); palette.rgba01(...); palette.gtk_defines()
Mọi hàm đọc có giá trị dự phòng: bảng màu hỏng thì script vẫn chạy với màu cũ.
"""

import os
import re
import shlex
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import kafka_conf  # noqa: E402

REL = "hypr/palette.json"
WALL_REL = "hypr/palette-wall.json"  # chỉ dùng tên file: overrides/palette-wall.json
CSS_REL = "waybar/palette.css"
SECTIONS = ("flat", "pixel", "kind")
HEADER = "/* Tự sinh bởi hypr/scripts/palette.py từ hypr/palette.json (+ lớp hình nền / ghi đè) — đừng sửa tay. */"
GTK_OUTPUTS = (
    "waybar/palette.css",
    "walker/themes/kafka/palette.css",
    "walker/themes/kafka-pixel/palette.css",
    "gtk/gtk-3.0/palette.css",
    "gtk/gtk-4.0/palette.css",
)
RASI_OUTPUT = "rofi/palette.rasi"
LUA_OUTPUT = "hypr/palette.lua"
TEMPLATE_DIR = "templates"

HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
RGBA_RE = re.compile(r"^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,\s*([0-9]*\.?[0-9]+)\s*)?\)$")
REF_RE = re.compile(r"^@([a-z][a-z0-9_]*)$")
TPL_RE = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)((?:\s*\|\s*[a-z]+(?::[0-9.]+)?)*)\s*\}\}")

_cache = None


def _sections(data):
    return {s: v for s, v in (data or {}).items() if s in SECTIONS and isinstance(v, dict)}


def _repo():
    return os.environ.get("KAFKA_PALETTE_REPO") or kafka_conf.REPO


def _layers(repo_file=None, override_file=None, wall_file=None):
    base = kafka_conf.load_json(repo_file or os.path.join(_repo(), REL), {}) or {}
    wall = kafka_conf.load_json(wall_file or kafka_conf.override_path(WALL_REL), {}) or {}
    over = kafka_conf.load_json(override_file or kafka_conf.override_path(REL), {}) or {}
    return base, wall, over


def load(repo_file=None, override_file=None, wall_file=None):
    """{vai_trò: giá trị thô} sau khi gộp 3 lớp (chưa giải tham chiếu). Giữ thứ tự theo SECTIONS."""
    base, wall, over = _layers(repo_file, override_file, wall_file)
    merged = kafka_conf.deep_merge(kafka_conf.deep_merge(_sections(base), _sections(wall)), _sections(over))
    out = {}
    for s in SECTIONS:
        for k, v in merged.get(s, {}).items():
            if isinstance(v, str):
                out[k] = v.strip()
    return out


def families():
    """{"fixed": [...], "accent": [...], "neutral": [...]} từ palette.json (wallcolor.py đoán phần còn lại)."""
    base = kafka_conf.load_json(os.path.join(_repo(), REL), {}) or {}
    fam = base.get("families") or {}
    return {k: list(v) for k, v in fam.items() if isinstance(v, list)}


def roles():
    global _cache
    if _cache is None:
        _cache = load()
    return _cache


def valid(value):
    v = value.strip()
    if HEX_RE.match(v) or REF_RE.match(v):
        return True
    m = RGBA_RE.match(v)
    return bool(m) and all(int(m.group(i)) <= 255 for i in (1, 2, 3)) and (m.group(4) is None or float(m.group(4)) <= 1)


def resolve(role, table=None, _seen=None):
    """Giá trị cuối (#hex / rgba()) của một vai trò; None nếu thiếu, vòng lặp hoặc sai cú pháp."""
    table = roles() if table is None else table
    seen = _seen or set()
    v = table.get(role)
    if v is None or role in seen:
        return None
    m = REF_RE.match(v)
    if m:
        return resolve(m.group(1), table, seen | {role})
    return v if valid(v) else None


def parse(value):
    """'#c94785' / '#fff' / 'rgba(44, 36, 52, 0.93)' → (r, g, b, a) với a 0..1; None nếu sai."""
    if not value:
        return None
    v = value.strip()
    m = HEX_RE.match(v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0
    m = RGBA_RE.match(v)
    if m:
        a = float(m.group(4)) if m.group(4) is not None else 1.0
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), a
    return None


def get(role, fallback=None):
    return resolve(role) or fallback


def rgb(role, fallback):
    """(r, g, b) số nguyên 0..255."""
    p = parse(resolve(role))
    return p[:3] if p else tuple(fallback)


def rgba01(role, fallback):
    """(r, g, b, a) số thực 0..1 (cairo)."""
    p = parse(resolve(role))
    return (p[0] / 255, p[1] / 255, p[2] / 255, p[3]) if p else tuple(fallback)


def hexstr(role, fallback):
    """'#rrggbb' (bỏ alpha) — cho chỗ cần chuỗi hex như Pango markup."""
    p = parse(resolve(role))
    return "#%02x%02x%02x" % p[:3] if p else fallback


# ------------------------------------------------------------------ định dạng + template
def fmt_color(p, form="hex"):
    """(r, g, b, a) → chuỗi theo định dạng: hex #rrggbb · hexa #rrggbbaa · bare rrggbb · barea rrggbbaa ·
    rgba rgba(r, g, b, a) · rgb "r, g, b"."""
    r, g, b, a = p
    aa = max(0, min(255, round(a * 255)))
    if form == "hex":
        return "#%02x%02x%02x" % (r, g, b)
    if form == "hexa":
        return "#%02x%02x%02x%02x" % (r, g, b, aa)
    if form == "bare":
        return "%02x%02x%02x" % (r, g, b)
    if form == "barea":
        return "%02x%02x%02x%02x" % (r, g, b, aa)
    if form == "rgba":
        return f"rgba({r}, {g}, {b}, {round(a, 3):g})"
    if form == "rgb":
        return f"{r}, {g}, {b}"
    raise ValueError(f"định dạng lạ: {form}")


def render_template(text, table):
    """Thay {{vai_trò|alpha:0.5|hexa}} trong chuỗi. Trả (chuỗi mới, [chỗ lỗi])."""
    errors = []

    def rep(m):
        role, filters = m.group(1), [f.strip() for f in m.group(2).split("|") if f.strip()]
        p = parse(resolve(role, table))
        if p is None:
            errors.append(m.group(0))
            return m.group(0)
        form = "hex"
        for f in filters:
            if f.startswith("alpha:"):
                p = (*p[:3], max(0.0, min(1.0, float(f[6:]))))
            elif f in ("hex", "hexa", "bare", "barea", "rgba", "rgb"):
                form = f
            else:
                errors.append(m.group(0))
                return m.group(0)
        return fmt_color(p, form)

    return TPL_RE.sub(rep, text), errors


def render_css(table):
    lines = [HEADER]
    for name in table:
        v = resolve(name, table)
        if v:
            lines.append(f"@define-color {name} {v};")
    return "\n".join(lines) + "\n"


def gtk_defines(table=None):
    """Các dòng @define-color cho mọi vai trò — đặt ở ĐẦU chuỗi CSS của popup Python."""
    t = roles() if table is None else table
    return "".join(f"@define-color {k} {resolve(k, t)};\n" for k in t if resolve(k, t))


def render_rasi(table):
    lines = ["/* " + HEADER[3:-3].strip() + " */", "* {"]
    for name in table:
        p = parse(resolve(name, table))
        if p is None:
            continue
        key = name.replace("_", "-")  # rofi không nhận "_" trong tên biến: bg_solid → @bg-solid
        lines.append(f"    {key}: {fmt_color(p, 'hexa')};")
        for n in range(5, 100, 5):
            lines.append(f"    {key}-a{n:02d}: {fmt_color((*p[:3], n / 100), 'hexa')};")
    return "\n".join(lines) + "\n}\n"


def render_lua(table):
    lines = [
        "-- " + HEADER[3:-3].strip(),
        '-- Giá trị dạng rrggbbaa: dùng "rgba(" .. P.accent .. ")" trong hyprland.lua.',
        "return {",
    ]
    for name in table:
        p = parse(resolve(name, table))
        if p is not None:
            lines.append(f'    {name} = "{fmt_color(p, "barea")}",')
    return "\n".join(lines) + "\n}\n"


def templates(repo=None):
    """[(đường dẫn mẫu, đường dẫn đích tương đối)] trong templates/ (bỏ README)."""
    root = os.path.join(repo or _repo(), TEMPLATE_DIR)
    out = []
    for d, _dirs, files in os.walk(root):
        for f in sorted(files):
            if f.lower() == "readme.md":
                continue
            src = os.path.join(d, f)
            out.append((src, os.path.relpath(src, root)))
    return sorted(out, key=lambda x: x[1])


def _write_if_changed(path, text):
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def outputs(table, repo=None):
    """{đường dẫn tương đối: nội dung} của mọi file màu sinh ra."""
    repo = repo or _repo()
    out = {}
    css = render_css(table)
    for rel in GTK_OUTPUTS:
        if os.path.isdir(os.path.join(repo, os.path.dirname(rel))):
            out[rel] = css
    out[RASI_OUTPUT] = render_rasi(table)
    out[LUA_OUTPUT] = render_lua(table)
    for src, rel in templates(repo):
        with open(src, encoding="utf-8") as f:
            text, errors = render_template(f.read(), table)
        if errors:
            print(f"palette: {TEMPLATE_DIR}/{rel}: không hiểu {', '.join(sorted(set(errors)))}", file=sys.stderr)
        out[rel] = text
    return out


def build(if_missing=False, css_path=None, table=None, repo=None):
    """Sinh mọi file màu; chỉ ghi file đổi. Trả list đường dẫn tương đối đã ghi (rỗng = không đổi).
    css_path (cũ, cho selftest): chỉ ghi một file CSS ở đó."""
    table = load() if table is None else table
    if css_path:
        if if_missing and os.path.isfile(css_path):
            return []
        return [css_path] if _write_if_changed(css_path, render_css(table)) else []
    repo = repo or _repo()
    changed = []
    for rel, text in outputs(table, repo).items():
        path = os.path.join(repo, rel)
        if if_missing and os.path.isfile(path):
            continue
        if _write_if_changed(path, text):
            changed.append(rel)
    _link_gtk(repo)
    return changed


def _link_gtk(repo):
    """~/.config/gtk-{3,4}.0/kafka-palette.css → repo (gtk.css @import nó ở dòng đầu)."""
    if os.environ.get("KAFKA_PALETTE_NO_LINK"):
        return
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    for v in ("gtk-3.0", "gtk-4.0"):
        d = os.path.join(cfg, v)
        src = os.path.join(repo, "gtk", v, "palette.css")
        link = os.path.join(d, "kafka-palette.css")
        if os.path.isdir(d) and os.path.isfile(src) and os.path.realpath(link) != src:
            try:
                if os.path.islink(link) or not os.path.exists(link):
                    if os.path.islink(link):
                        os.unlink(link)
                    os.symlink(src, link)
            except OSError:
                pass


# ------------------------------------------------------------------ nạp lại app
def _sh(cmd):
    subprocess.Popen(
        ["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )  # fmt: skip


def _ui_theme():
    p = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kafka", "ui-theme")
    try:
        return open(p).read().strip() or "flat"
    except OSError:
        return "flat"


# Popup/daemon đọc màu lúc khởi động: (pidfile trong XDG_RUNTIME_DIR, script) — đang chạy thì khởi động lại
RESTART = (
    ("kafka-tools-popup.pid", "tools-popup.py"),
    ("kafka-ws-popup.pid", "ws-popup.py"),
    ("kafka-media-pill.pid", "media-pill.py"),
    ("kafka-corner-fillet.pid", "corner-fillet.py"),
)


def reload_apps(changed):
    """Nạp lại app có file màu vừa đổi. Lệnh chạy tách rời (không chờ)."""
    if not changed or os.environ.get("KAFKA_PALETTE_NO_RELOAD"):
        return []
    repo, S = _repo(), SCRIPT_DIR
    repo_q, s_q = shlex.quote(repo), shlex.quote(S)
    done, cmds = [], []

    def touched(prefix):
        return any(c.startswith(prefix) for c in changed)

    if touched("waybar/"):
        cmds.append(
            f"python3 {shlex.quote(os.path.join(repo, 'waybar/pixel/make-frames.py'))} >/dev/null 2>&1; pkill -USR2 -x waybar"
        )
        done.append("waybar")
    if touched("kitty/"):
        cmds.append("for p in $(pgrep -x kitty); do kill -USR1 $p; done")
        done.append("kitty")
    if touched("dunst/"):
        if _ui_theme() == "pixel":
            cmds.append(f"cp -f {repo_q}/dunst/theme-pixel.conf {repo_q}/dunst/dunstrc.d/50-ui-theme.conf")
        cmds.append("dunstctl reload")
        done.append("dunst")
    if touched("walker/"):
        cmds.append(f"pkill -x walker; sleep 0.4; hyprctl dispatch \"hl.dsp.exec_cmd('{s_q}/walker-service.sh')\"")
        done.append("walker")
    if touched("hyprshell/"):
        cmds.append("hyprshell socat '\"Reload\"'")
        done.append("hyprshell")
    if LUA_OUTPUT in changed:
        cmds.append(f"hyprctl eval 'kafka_palette_reload(\"{_ui_theme()}\")'")
        done.append("viền cửa sổ")
    run = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
    for pidfile, script in RESTART:
        try:
            pid = int(open(os.path.join(run, pidfile)).read().strip())
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if script.encode() not in f.read():
                    continue
        except (OSError, ValueError):
            continue
        cmds.append(f"kill {pid}; sleep 0.4; hyprctl dispatch \"hl.dsp.exec_cmd('{s_q}/{script}')\"")
        done.append(script)
    cmds.append(
        f"{s_q}/dock-apps.py render; {s_q}/dock-pins.py render; pkill -USR1 -f '^python3 .*sni-tray[.]py daemon'"
    )
    if _ui_theme() == "pixel":
        cmds.append(f"python3 {s_q}/hud.py once")
    for c in cmds:
        _sh(c)
    return done


def apply():
    """build + nạp lại app + hook palette_changed. Trả (file đổi, app đã nạp lại)."""
    global _cache
    _cache = None
    changed = build()
    done = reload_apps(changed)
    if changed:
        fire_hook()
    return changed, done


def fire_hook():
    hook = os.path.join(SCRIPT_DIR, "kafka-hook.py")
    if os.path.isfile(hook) and not os.environ.get("KAFKA_PALETTE_NO_HOOK"):
        subprocess.Popen(
            [sys.executable, hook, "fire", "palette_changed"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


# ------------------------------------------------------------------ nguồn màu: cố định / theo hình nền
def _mode_file():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "kafka", "palette-source")


def get_mode():
    try:
        v = open(_mode_file()).read().strip()
        return v if v in ("fixed", "wallpaper") else "fixed"
    except OSError:
        return "fixed"


def set_mode(mode):
    if mode not in ("fixed", "wallpaper"):
        raise ValueError("mode phải là fixed hoặc wallpaper")
    os.makedirs(os.path.dirname(_mode_file()), exist_ok=True)
    with open(_mode_file(), "w") as f:
        f.write(mode + "\n")


def current_wallpaper():
    p = os.path.realpath(os.path.expanduser("~/.cache/kafka_current_wallpaper"))
    return p if os.path.isfile(p) else None


def wall_from_image(image):
    """Sinh lớp 2 (overrides/palette-wall.json) từ ảnh. Trả (seeds, số màu đổi)."""
    global _cache
    import wallcolor

    seeds, changes = wallcolor.from_image(image, os.path.join(_repo(), REL))
    base = kafka_conf.load_json(os.path.join(_repo(), REL), {}) or {}
    layer = {"_": f"Sinh từ {image} bởi wallcolor.py — xoá file / 'palette.py clear-wallpaper' để về màu Kafka.",
             "seeds": seeds}  # fmt: skip
    for sec in SECTIONS:
        part = {k: v for k, v in changes.items() if k in (base.get(sec) or {})}
        if part:
            layer[sec] = part
    kafka_conf.write_override(WALL_REL, layer)
    _cache = None
    return seeds, len(changes)


def clear_wallpaper():
    global _cache
    _cache = None
    return kafka_conf.reset(WALL_REL)


def wall_seeds():
    data = kafka_conf.load_json(kafka_conf.override_path(WALL_REL), {}) or {}
    return data.get("seeds") if isinstance(data, dict) else None


# ------------------------------------------------------------------ lớp 3: người dùng chỉnh
def section_of(role):
    base = _sections(kafka_conf.load_json(os.path.join(_repo(), REL), {}))
    for s in SECTIONS:
        if role in base.get(s, {}):
            return s
    return None


def set_role(role, value):
    """Ghi đè một màu (giữ các màu ghi đè khác). Ném ValueError nếu vai trò lạ / giá trị sai."""
    global _cache
    sec = section_of(role)
    if sec is None:
        raise ValueError(f"không có vai trò '{role}' trong {REL}")
    value = value.strip()
    if not valid(value):
        raise ValueError(f"màu không hợp lệ: {value!r} (dùng #rrggbb, rgba(r, g, b, a) hoặc @vai_trò)")
    over = kafka_conf.load_json(kafka_conf.override_path(REL), {}) or {}
    if not isinstance(over, dict):
        over = {}
    over.setdefault(sec, {})[role] = value
    flat = load(override_file=os.devnull)
    flat.update({k: v for s in SECTIONS for k, v in (over.get(s) or {}).items()})
    if resolve(role, flat) is None:
        raise ValueError(f"'{value}' tham chiếu vòng hoặc tới vai trò không có")
    kafka_conf.write_override(REL, over)
    _cache = None


def reset_role(role=None):
    """Bỏ ghi đè một màu (role) hoặc tất cả (None). Khoá lạ trong file ghi đè được giữ (cho bản khác dùng)."""
    global _cache
    _cache = None
    over = kafka_conf.load_json(kafka_conf.override_path(REL), {}) or {}
    if not isinstance(over, dict):
        return kafka_conf.reset(REL)
    hit = False
    known = set(load(override_file=os.devnull))
    for s in SECTIONS:
        part = over.get(s)
        if not isinstance(part, dict):
            continue
        for k in list(part):
            if (role is None and k in known) or k == role:
                del part[k]
                hit = True
        if not part:
            del over[s]
    if hit:
        if any(k for k in over if not k.startswith("_")):
            kafka_conf.write_override(REL, over)
        else:
            kafka_conf.reset(REL)
    return hit


def overridden():
    over = _sections(kafka_conf.load_json(kafka_conf.override_path(REL), {}))
    return {k for v in over.values() for k in v}


def from_wall():
    wall = _sections(kafka_conf.load_json(kafka_conf.override_path(WALL_REL), {}))
    return {k for v in wall.values() for k in v}


# ------------------------------------------------------------------ selftest
def selftest():
    ok = True

    def check(name, cond):
        nonlocal ok
        print(("OK   " if cond else "FAIL ") + name)
        ok = ok and bool(cond)

    global _cache
    check("parse hex", parse("#c94785") == (201, 71, 133, 1.0) and parse("#fff") == (255, 255, 255, 1.0))
    check("parse rgba", parse("rgba(44, 36, 52, 0.93)") == (44, 36, 52, 0.93) and parse("rgb(1,2,3)")[3] == 1.0)
    check("parse sai", parse("red") is None and parse("") is None and not valid("rgba(300, 0, 0, 1)"))
    rasi = render_rasi({"bg_solid": "#112233"})
    check("rasi không có '_' trong tên (rofi bỏ cả theme)", "bg-solid:" in rasi and "bg_solid" not in rasi)
    t = {"a": "#112233", "b": "@a", "c": "@d", "d": "@c", "e": "@zz", "s": "rgba(1, 2, 3, 0.5)"}
    check("tham chiếu", resolve("b", t) == "#112233")
    check("vòng/thiếu → None", resolve("c", t) is None and resolve("e", t) is None)
    css = render_css(t)
    check("css bỏ màu hỏng", "@define-color b #112233;" in css and "@define-color c" not in css)
    out, err = render_template(
        "{{a}} {{a|hexa}} {{a|bare}} {{a|alpha:0.5|barea}} {{s|rgba}} {{b|rgb}} {{x}} {{a|lạ}}".replace("lạ", "zz"), t
    )
    check(
        "template",
        out.startswith("#112233 #112233ff 112233 11223380 rgba(1, 2, 3, 0.5) 17, 34, 51 {{x}}") and len(err) == 2,
    )
    check("rasi alpha", "a-a50: #11223380;" in render_rasi(t) and "    a: #112233ff;" in render_rasi(t))
    check("lua", 'a = "112233ff",' in render_lua(t))
    check("gtk_defines", gtk_defines(t).startswith("@define-color a #112233;\n"))

    real = load(override_file=os.devnull, wall_file=os.devnull)
    must = ("bg", "line", "accent", "accent_fg", "text", "marker", "px_pink", "kind_device", "kind_ok", "px_win")
    check("palette.json đủ vai trò", all(resolve(k, real) for k in must))
    check("mọi màu trong repo hợp lệ", all(resolve(k, real) for k in real))
    check("giữ màu cũ", resolve("accent", real) == "#c94785" and resolve("px_pink", real) == "#c94785")
    fam = families()
    check(
        "families đủ 3 họ",
        set(fam) >= {"fixed", "accent", "neutral"} and all(k in real for v in fam.values() for k in v),
    )
    for src, rel in templates():
        with open(src, encoding="utf-8") as f:
            _o, err = render_template(f.read(), real)
        check(f"mẫu {rel} không có vai trò lạ", not err)

    with tempfile.TemporaryDirectory() as td:
        old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = td
        os.environ["KAFKA_PALETTE_NO_HOOK"] = "1"
        _cache = None
        try:
            set_role("accent", "#ff0000")
            check("ghi đè 1 màu", get("accent") == "#ff0000" and get("px_pink") == "#ff0000" and get("text"))
            check("overridden()", overridden() == {"accent"})
            for bad, label in (("đỏ", "màu sai"), ("@khong_co", "tham chiếu lạ")):
                try:
                    set_role("accent", bad)
                    check(f"từ chối {label}", False)
                except ValueError:
                    check(f"từ chối {label}", True)
            try:
                set_role("khong_co", "#000000")
                check("từ chối vai trò lạ", False)
            except ValueError:
                check("từ chối vai trò lạ", True)
            # lớp hình nền nằm DƯỚI lớp người dùng
            kafka_conf.write_override(WALL_REL, {"flat": {"accent": "#00ff00", "accent_fg": "#00aa00"}})
            _cache = None
            check("lớp người dùng thắng lớp hình nền", get("accent") == "#ff0000" and get("accent_fg") == "#00aa00")
            css_path = os.path.join(td, "palette.css")
            check("build ghi", build(css_path=css_path) and not build(css_path=css_path))
            with open(css_path) as f:
                check("css có màu ghi đè", "@define-color accent #ff0000;" in f.read())
            # khoá lạ trong file ghi đè được giữ khi reset
            over = kafka_conf.load_json(kafka_conf.override_path(REL), {})
            over["flat"]["vai_tro_ban_moi"] = "#123456"
            kafka_conf.write_override(REL, over)
            check("reset 1 màu", reset_role("accent") and get("accent") == "#00ff00")
            check("giữ khoá lạ", "vai_tro_ban_moi" in kafka_conf.load_json(kafka_conf.override_path(REL), {})["flat"])
            check("bỏ lớp hình nền", clear_wallpaper() and get("accent") == "#c94785")
            check("mode mặc định fixed", get_mode() == "fixed")
            set_mode("wallpaper")
            check("đặt mode", get_mode() == "wallpaper")
            # build đầy đủ vào repo giả (chỉ đọc templates thật)
            fake = os.path.join(td, "repo")
            for rel in GTK_OUTPUTS:
                os.makedirs(os.path.join(fake, os.path.dirname(rel)), exist_ok=True)
            os.environ["KAFKA_PALETTE_NO_LINK"] = "1"
            first = build(repo=fake, table=real)
            check("build đầy đủ ghi mọi file", RASI_OUTPUT in first and LUA_OUTPUT in first and CSS_REL in first)
            check("build lần 2 không đổi", build(repo=fake, table=real) == [])
        finally:
            _cache = None
            for k in ("KAFKA_PALETTE_NO_HOOK", "KAFKA_PALETTE_NO_LINK"):
                os.environ.pop(k, None)
            if old is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = old
    return 0 if ok else 1


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "--selftest":
        return selftest()
    if cmd == "build":
        changed = build(if_missing="--if-missing" in rest)
        if changed:
            fire_hook()
        return 0
    if cmd == "apply":
        changed, done = apply()
        print(f"{len(changed)} file màu đổi" + (f" · nạp lại: {', '.join(done)}" if done else ""))
        return 0
    if cmd == "show":
        table = roles()
        if "--json" in rest:
            import json

            print(json.dumps({k: resolve(k, table) for k in table}, ensure_ascii=False, indent=2))
            return 0
        over, wall = overridden(), from_wall()
        print(f"nguồn: {get_mode()}  (* = bạn chỉnh, ~ = theo hình nền)")
        for k, raw in table.items():
            val = resolve(k, table) or "(lỗi)"
            ref = f"  ← {raw}" if raw.startswith("@") else ""
            print(f"{'*' if k in over else '~' if k in wall else ' '} {k:<16} {val}{ref}")
        return 0
    if cmd == "get" and rest:
        v = resolve(rest[0])
        if v is None:
            print(f"không có vai trò '{rest[0]}'", file=sys.stderr)
            return 1
        print(" ".join(map(str, parse(v)[:3])) if "--rgb" in rest else v)
        return 0
    if cmd == "set" and len(rest) == 2:
        try:
            set_role(rest[0], rest[1])
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        apply()
        return 0
    if cmd == "reset":
        reset_role(rest[0] if rest else None)
        apply()
        return 0
    if cmd == "mode":
        if not rest:
            print(get_mode())
            return 0
        try:
            set_mode(rest[0])
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        if rest[0] == "wallpaper":
            img = current_wallpaper()
            if img:
                print("seeds:", wall_from_image(img)[0])
        else:
            clear_wallpaper()
        apply()
        return 0
    if cmd in ("from-wallpaper", "on-wallpaper"):
        img = rest[0] if rest else current_wallpaper()
        if cmd == "on-wallpaper" and get_mode() != "wallpaper":
            return 0
        if not img or not os.path.isfile(img):
            print("không có ảnh", file=sys.stderr)
            return 1
        seeds, n = wall_from_image(img)
        changed, done = apply()
        print(f"seeds {seeds} · {n} màu đổi · {len(changed)} file · nạp lại: {', '.join(done) or '—'}")
        return 0
    if cmd == "clear-wallpaper":
        clear_wallpaper()
        apply()
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
