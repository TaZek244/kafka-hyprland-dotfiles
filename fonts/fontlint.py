#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fontlint: kiểm tra khai báo font trong repo dotfiles theo quy ước font ở CLAUDE.md (mục Font).

Cách dùng:
  fontlint.py                  in ERROR, WARN-VN, INFO
  fontlint.py --all            in thêm cả OK
  fontlint.py --summary        đếm theo mức và theo họ font
  fontlint.py --json           xuất mọi khai báo dạng JSON
  fontlint.py --hints          tên họ font trong dấu nháy mà bộ quét chưa bắt được
  fontlint.py --repo DIR       đổi thư mục repo
  fontlint.py --render "<font>" out.png   xem thử bằng pango-view (không quét)

Mã thoát: 0 không lỗi; 1 có ERROR hoặc WARN-VN chưa đánh dấu ascii; 2 lỗi dùng.
Không ghi gì vào repo.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata

REPO_DEFAULT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SKIP_COMPONENTS = {"example", "niri", "plans"}
BINARY_EXT = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".bmp",
    ".ttf",
    ".otf",
    ".woff",
    ".woff2",
    ".ttc",
    ".pdf",
    ".zip",
    ".gz",
    ".tar",
    ".xz",
    ".bz2",
    ".7z",
    ".wav",
    ".mp3",
    ".ogg",
    ".flac",
    ".mp4",
    ".webm",
    ".mkv",
    ".so",
    ".bin",
    ".jar",
    ".db",
    ".sqlite",
    ".xcur",
    ".ani",
    ".cur",
    ".hyprcursor",
    ".pyc",
    ".dat",
}
MAX_BYTES = 2_000_000
MAX_LINE = 5000

# 4 họ cho phép (policy mục 'CHỈ ĐƯỢC DÙNG 4 họ font')
ALLOWED = [
    "Adwaita Sans",
    "Adwaita Mono",
    "FiraCode Nerd Font",
    "FiraCode Nerd Font Propo",
    "FiraCode Nerd Font Mono",
    "Kafka Pixel",
    "Kafka Pixel VN",
]
ALLOWED_L = {a.lower() for a in ALLOWED}
GENERIC = {
    "serif",
    "sans-serif",
    "monospace",
    "cursive",
    "fantasy",
    "system-ui",
    "emoji",
    "ui-monospace",
    "ui-sans-serif",
    "ui-serif",
    "math",
    "ui-rounded",
}
SKIP_WORDS = {"inherit", "initial", "unset", "revert", "none", "auto", "normal", "default"}
# Từ kiểu/độ đậm đứng cuối tên kiểu Pango ("Adwaita Sans Bold 11")
STYLE_WORDS = {
    "bold",
    "italic",
    "oblique",
    "light",
    "regular",
    "medium",
    "semibold",
    "semi-bold",
    "demibold",
    "demi",
    "heavy",
    "black",
    "thin",
    "extralight",
    "extra-light",
    "ultralight",
    "ultra-light",
    "book",
    "condensed",
    "narrow",
    "extrabold",
    "extra-bold",
    "ultrabold",
    "ultra-bold",
    "roman",
}
RANK = {"OK": 0, "INFO": 1, "WARN-VN": 2, "ERROR": 3}
ASCII_MARK = "fontlint: ascii"


def _vn_chars():
    """Toàn bộ chữ cái tiếng Việt có dấu (hoa + thường) dựng từ tổ hợp NFC."""
    out = set()
    marks = ["̀", "́", "̃", "̉", "̣"]
    for base in "aăâeêioôơuưy":
        for b in (base, base.upper()):
            out.add(b)
            for m in marks:
                c = unicodedata.normalize("NFC", b + m)
                if len(c) == 1:
                    out.add(c)
    out.update({"đ", "Đ"})
    return sorted(out)


VN_CHARS = _vn_chars()

# ---------- regex khai báo ----------
RE_CSS_FF = re.compile(r"(?<![\w-])font-family\s*:\s*((?:\{[^{}\n]*\}|[^;}{\n])+)")
RE_CSS_FONT = re.compile(r"(?<![\w-])font\s*:\s*((?:\{[^{}\n]*\}|[^;}{\n])+)")
RE_MARKUP = re.compile(r"""(?<![\w-])(font_family|font_desc|font|face)\s*=\s*(\\?["'])(.+?)\2""")
RE_FD = re.compile(r"""(?:FontDescription(?:\.from_string)?|select_font_face)\(\s*(["'])(.+?)\1""")
RE_PYCONST = re.compile(r"""^\s*(?:[A-Za-z_]\w*\.)?\w*(?:FONT|font)\w*\s*=\s*(["'])(.+?)\1\s*(?:#.*)?$""")
RE_UNRESOLVED = re.compile(r"""(?:FontDescription(?:\.from_string)?|select_font_face)\(\s*([^"'\s)][^)]*)\)""")
RE_GSET = re.compile(r"""\b(font-name|monospace-font-name|document-font-name)\s+(['"])(.+?)\2""")
RE_KITTY = re.compile(r"^\s*(font_family|bold_font|italic_font|bold_italic_font|symbol_map)\s+(.*?)\s*$")
RE_DUNST = re.compile(r"^\s*font\s*=\s*(.+?)\s*$")
RE_GENERIC = re.compile(
    r"""^\s*["']?(font|font_family|font-family|font_name|font-name|gtk-font-name|"""
    r"""gtk-monospace-font-name|monospace-font-name|document-font-name|overlay_font|osd-font|sub-font)["']?\s*[=:]\s*(.+?)\s*$"""
)
RE_HINT = re.compile(
    r"""(["'])([^"'\n]{0,80}(?:Adwaita (?:Sans|Mono)|FiraCode|Fira Code|Kafka Pixel|JetBrains|Nerd Font|Noto|"""
    r"""Cantarell|(?-i:Inter\b)|sans-serif|monospace|serif)[^"'\n]{0,60})\1""",
    re.I,
)
EXT_GENERIC = {".toml", ".ini", ".conf", ".json", ".jsonc", ".yaml", ".yml", ".cfg", ".lua"}
EXT_HINT = {".py", ".sh", ".lua", ".css", ".rasi", ".toml", ".conf", ".json", ".jsonc", ".xml", ".ini", ".qml", ".txt"}


def _run(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.stdout
    except (OSError, subprocess.SubprocessError):
        return None


class FontDB:
    """Hỏi fontconfig một lần cho mỗi họ, kết quả giữ trong bộ nhớ."""

    def __init__(self):
        self.fc_ok = shutil.which("fc-list") is not None
        self._names = None
        self._cache = {}

    def names(self):
        if self._names is None:
            self._names = set()
            for line in (_run(["fc-list", ":", "family"]) or "").splitlines():
                for n in line.split(","):
                    if n.strip():
                        self._names.add(n.strip().lower())
        return self._names

    def installed(self, fam):
        return fam.lower() in self.names()

    def _ranges(self, fam):
        key = ("r", fam.lower())
        if key not in self._cache:
            rs = []
            out = _run(["fc-list", "-f", "%{charset}\n", ":family=" + fam]) or ""
            for line in out.splitlines():
                for tok in line.split():
                    lo, _, hi = tok.partition("-")
                    try:
                        rs.append((int(lo, 16), int(hi or lo, 16)))
                    except ValueError:
                        pass
            self._cache[key] = rs
        return self._cache[key]

    def missing_vn(self, fam):
        """Danh sách chữ Việt mà họ (mọi kiểu gộp lại) không có. Cả danh sách = không cài."""
        key = ("m", fam.lower())
        if key not in self._cache:
            if not self.installed(fam):
                missing = list(VN_CHARS)
            else:
                rs = self._ranges(fam)
                missing = [c for c in VN_CHARS if not any(lo <= ord(c) <= hi for lo, hi in rs)]
            self._cache[key] = missing
        return self._cache[key]


# ---------- tách họ font ----------
def clean_value(v):
    v = v.strip()
    v = re.sub(r"!important\s*$", "", v).strip()
    v = v.rstrip(",").rstrip(";").strip()
    return v


def value_skipped(v):
    """Giá trị là biến/mẫu thay thế: không đọc được họ font."""
    if v.strip().lower() in SKIP_WORDS:
        return True
    return bool(re.search(r"var\(|\{\{|\$\{|\$[A-Za-z_]|^@|@[\w-]+|\{[A-Za-z_][\w.]*\}", v))


def css_families(value):
    out = []
    for part in value.split(","):
        n = part.strip().strip("\\\"'").strip()
        if n:
            out.append(n)
    return out


def css_shorthand(value):
    """font: [kiểu] [đậm] cỡ(có đơn vị)[/lh] họ1, họ2  -> họ."""
    m = re.search(r"(?<![\w.])\d+(?:\.\d+)?(?:px|pt|em|rem|%)(?:/\S+)?\s+(.+)$", value)
    if not m:
        return None
    return css_families(m.group(1))


def pango_items(value):
    """Chuỗi kiểu Pango/rasi/dunst/kitty: "Họ Kiểu Cỡ", có thể nhiều mục cách bằng dấu phẩy."""
    out = []
    for part in value.split(","):
        part = re.sub(r":\d+(\.\d+)?$", "", part.strip())
        toks = part.strip().strip("\\\"'").split()
        while toks and (re.fullmatch(r"\d+(\.\d+)?", toks[-1]) or toks[-1].lower() in STYLE_WORDS):
            toks.pop()
        name = " ".join(toks).strip().strip("\\\"'").strip()
        if name:
            out.append(name)
    return out


# ---------- quét một file ----------
def scan_text(rel, text):
    decls = []
    lines = text.split("\n")
    parts = rel.split("/")
    base = parts[-1]
    ext = os.path.splitext(base)[1].lower()
    in_dunst = "dunst" in parts[:-1]
    in_kitty = "kitty" in parts[:-1] or base == "kitty.conf"
    generic_ext = ext in EXT_GENERIC or ext == "" or "mpv" in parts[:-1] or "imv" in parts[:-1]

    def add(i, kind, raw, fams):
        raw = clean_value(raw)
        if value_skipped(raw):
            decls.append({"file": rel, "line": i, "kind": kind, "raw": raw, "families": [], "skipped": True})
            return
        fams = [f for f in fams if f]
        if not fams:
            return
        decls.append({"file": rel, "line": i, "kind": kind, "raw": raw, "families": fams, "skipped": False})

    for i, ln in enumerate(lines, 1):
        if len(ln) > MAX_LINE:
            continue
        if in_kitty:
            m = RE_KITTY.match(ln)
            if m:
                key, rest = m.group(1), m.group(2)
                if key == "symbol_map":
                    fam = " ".join(t for t in rest.split() if not t.upper().startswith("U+"))
                    if fam:
                        add(i, "kitty-symbol", rest, [fam])
                elif rest.strip().lower() not in SKIP_WORDS:
                    fm = re.search(r"family\s*=\s*(\"[^\"]+\"|\S+)", rest)
                    if fm:
                        fams = pango_items(fm.group(1))
                    else:
                        fams = pango_items(rest)
                    add(i, "kitty", rest, fams)
        elif in_dunst:
            m = RE_DUNST.match(ln)
            if m:
                add(i, "dunst", m.group(1), pango_items(m.group(1)))
        elif generic_ext:
            m = RE_GENERIC.match(ln)
            if m:
                add(i, "conf", m.group(2), pango_items(m.group(2)))

        if ext == ".rasi":
            for m in RE_CSS_FONT.finditer(ln):
                add(i, "rasi", m.group(1), pango_items(m.group(1)))
        else:
            for m in RE_CSS_FF.finditer(ln):
                add(i, "css-family", m.group(1), css_families(clean_value(m.group(1))))
            for m in RE_CSS_FONT.finditer(ln):
                v = clean_value(m.group(1))
                if value_skipped(v):
                    add(i, "css-font", v, [])
                    continue
                fams = css_shorthand(v)
                if fams is None:
                    continue  # không có cỡ có đơn vị: không phải shorthand font (vd "font: inherit")
                add(i, "css-font", v, fams)

        if ext == ".py":
            m = RE_PYCONST.match(ln)
            if m and "/" not in m.group(2) and not m.group(2).lower().endswith((".ttf", ".otf")):
                add(i, "py-const", m.group(2), css_families(m.group(2)))
        for m in RE_GSET.finditer(ln):
            add(i, "gsettings", m.group(3), pango_items(m.group(3)))
        for m in RE_FD.finditer(ln):
            add(i, "python", m.group(2), pango_items(m.group(2)))
        if "<" in ln:
            for m in RE_MARKUP.finditer(ln):
                add(i, "markup", m.group(3), pango_items(m.group(3)))
    return decls


def ascii_marked(lines, i):
    cur = lines[i - 1].lower()
    above = lines[i - 2].lower() if i >= 2 else ""
    return ASCII_MARK in cur or ASCII_MARK in above


def classify(d, db, lines):
    fams = d["families"]
    d["ascii"] = False
    if d["skipped"]:
        d["level"] = "SKIP"
        d["reasons"] = ["giá trị là biến/mẫu, không đọc được"]
        return d
    if d["kind"] == "kitty-symbol":
        d["level"] = "OK"
        d["reasons"] = ["ánh xạ ký hiệu (symbol_map)"]
        return d

    level = "OK"
    reasons = []

    def raise_(lv, why):
        nonlocal level
        reasons.append(why)
        if RANK[lv] > RANK[level]:
            level = lv

    first = fams[0]
    inst = db.installed(first)
    allowed = first.lower() in ALLOWED_L
    if not inst and not allowed:
        raise_("ERROR", f'họ đầu "{first}" không cài và không thuộc 4 họ cho phép')
    elif not inst:
        raise_("WARN-VN", f'họ đầu "{first}" chưa cài trên máy')
    else:
        missing = db.missing_vn(first)
        if missing:
            sample = " ".join(missing[:10])
            raise_("WARN-VN", f'họ đầu "{first}" thiếu {len(missing)}/{len(VN_CHARS)} chữ Việt (vd {sample})')
        elif not allowed:
            reasons.append(f'họ đầu "{first}" ngoài danh sách nhưng đủ chữ Việt')

    info_hit = []
    for idx, f in enumerate(fams[1:], 1):
        fl = f.lower()
        if fl in ALLOWED_L:
            continue
        if fl in GENERIC and idx == len(fams) - 1:
            continue  # họ chung đứng cuối = dự phòng cuối cùng, hợp lệ
        info_hit.append(f)
        reasons.append(f'họ dự phòng "{f}" ngoài danh sách cho phép')

    d["info"] = bool(info_hit)
    if level == "OK" and info_hit:
        level = "INFO"
    if ascii_marked(lines, d["line"]):
        d["ascii"] = True
    d["level"] = level
    d["reasons"] = reasons or ["đúng chính sách"]
    return d


def list_files(repo):
    out = _run(["git", "-C", repo, "ls-files", "-z"])
    if out is None:
        sys.exit("fontlint: không chạy được git ls-files trong " + repo)
    files = []
    for rel in out.split("\0"):
        if not rel:
            continue
        parts = rel.split("/")
        if any(p in SKIP_COMPONENTS for p in parts[:-1]):
            continue
        if rel.lower().endswith(".md") or os.path.splitext(rel)[1].lower() in BINARY_EXT:
            continue
        full = os.path.join(repo, rel)
        if not os.path.isfile(full) or os.path.getsize(full) > MAX_BYTES:
            continue
        files.append(rel)
    return files


def read_text(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def scan_repo(repo):
    db = FontDB()
    all_decls, hints = [], []
    scanned = 0
    for rel in list_files(repo):
        text = read_text(os.path.join(repo, rel))
        if text is None:
            continue
        scanned += 1
        lines = text.split("\n")
        decls = scan_text(rel, text)
        for d in decls:
            classify(d, db, lines)
        all_decls.extend(decls)
        hit_lines = {d["line"] for d in decls}
        ext = os.path.splitext(rel)[1].lower()
        if ext in (".py", ".sh"):
            for i, ln in enumerate(lines, 1):
                m = RE_UNRESOLVED.search(ln)
                if m:
                    hints.append({"file": rel, "line": i, "text": "UNRESOLVED: " + m.group(0)})
        if ext in EXT_HINT:
            for i, ln in enumerate(lines, 1):
                if i in hit_lines or len(ln) > MAX_LINE:
                    continue
                m = RE_HINT.search(ln)
                if m:
                    hints.append({"file": rel, "line": i, "text": m.group(2)})
    return all_decls, hints, scanned, db


def fmt_decl(d):
    fams = " | ".join(d["families"]) if d["families"] else "-"
    tag = " [ascii]" if d.get("ascii") else ""
    raw = d["raw"] if len(d["raw"]) <= 70 else d["raw"][:67] + "..."
    return (
        f"{d['level']:<8} {d['file']}:{d['line']}  <{d['kind']}>  {raw}{tag}\n"
        f"           họ: {fams}  —  {'; '.join(d['reasons'])}"
    )


def print_summary(decls, scanned, db):
    print(f"Đã quét {scanned} file theo dõi bởi git.")
    print(f"Khai báo font tìm được: {len(decls)}")
    levels = {"ERROR": 0, "WARN-VN": 0, "INFO": 0, "OK": 0, "SKIP": 0}
    asc = 0
    for d in decls:
        levels[d["level"]] = levels.get(d["level"], 0) + 1
        if d.get("ascii"):
            asc += 1
    print("\nTheo mức:")
    print(f"  ERROR              {levels['ERROR']}")
    print(f"  WARN-VN            {levels['WARN-VN']}   (trong đó đánh dấu ascii: {asc})")
    print(
        f"  INFO               {levels['INFO']}   (cộng thêm {sum(1 for d in decls if d.get('info') and d['level'] != 'INFO')} khai báo đã có mức cao hơn nhưng cũng có họ dự phòng ngoài danh sách)"
    )
    print(f"  OK                 {levels['OK']}")
    print(f"  SKIP (biến/mẫu)    {levels['SKIP']}")

    first = {}
    anyf = {}
    for d in decls:
        if d["level"] == "SKIP":
            continue
        f0 = d["families"][0]
        s = first.setdefault(f0, {"n": 0, "ERROR": 0, "WARN-VN": 0, "INFO": 0, "OK": 0})
        s["n"] += 1
        s[d["level"]] += 1
        for f in set(d["families"]):
            anyf[f] = anyf.get(f, 0) + 1

    def status(f):
        inst = "cài" if db.installed(f) else "KHÔNG cài"
        vn = "đủ VN" if db.installed(f) and not db.missing_vn(f) else "thiếu VN"
        return f"{inst}, {vn}"

    print("\nTheo họ ĐẦU tiên (n = số khai báo; E/W/I/O = ERROR/WARN-VN/INFO/OK):")
    for f, s in sorted(first.items(), key=lambda kv: -kv[1]["n"]):
        print(f"  {s['n']:>4}  E{s['ERROR']:<3} W{s['WARN-VN']:<4} I{s['INFO']:<3} O{s['OK']:<4}  {f}  [{status(f)}]")
    print("\nTheo mọi họ được nhắc tới (mọi vị trí):")
    for f, n in sorted(anyf.items(), key=lambda kv: -kv[1]):
        print(f"  {n:>4}  {f}  [{status(f)}]")


def do_render(font, out):
    exe = shutil.which("pango-view")
    if not exe:
        sys.exit("fontlint: không có pango-view")
    text = "Chế độ nguồn · Đồng hồ ếồấổặữỹ ơư 󰕾"
    try:
        p = subprocess.run(
            [exe, "--no-display", f"--font={font}", "--text", text, f"--output={out}"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        sys.exit("fontlint: pango-view treo quá 60 giây")
    if p.returncode != 0:
        sys.exit("fontlint: pango-view lỗi: " + p.stderr.strip())
    print(f"Đã render '{font}' -> {out}")
    print("Chữ mẫu:", text)


def main():
    ap = argparse.ArgumentParser(description="Kiểm tra khai báo font theo policy.md")
    ap.add_argument("--repo", default=REPO_DEFAULT)
    ap.add_argument("--all", action="store_true", help="in cả mức OK")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--hints", action="store_true", help="tên họ font chưa được bộ quét bắt")
    ap.add_argument("--render", nargs=2, metavar=("FONT", "OUT.png"))
    a = ap.parse_args()

    if a.render:
        do_render(a.render[0], a.render[1])
        return 0
    if not os.path.isdir(os.path.join(a.repo, ".git")) and not os.path.exists(os.path.join(a.repo, ".git")):
        print(f"fontlint: không thấy repo git: {a.repo}", file=sys.stderr)
        return 2

    decls, hints, scanned, db = scan_repo(a.repo)

    if a.json:
        out = [
            {k: d[k] for k in ("file", "line", "kind", "raw", "families", "level", "ascii", "reasons")} for d in decls
        ]
        json.dump({"scanned": scanned, "declarations": out, "hints": hints}, sys.stdout, ensure_ascii=False, indent=1)
        print()
    elif a.hints:
        print(
            f"{len(hints)} dòng cần xem tay: tên họ font trong dấu nháy chưa bắt được, hoặc gọi FontDescription/select_font_face với biến:"
        )
        for h in hints:
            print(f"  {h['file']}:{h['line']}  {h['text']}")
    elif a.summary:
        print_summary(decls, scanned, db)
    else:
        wanted = {"ERROR", "WARN-VN", "INFO"} | ({"OK"} if a.all else set())
        order = {"ERROR": 0, "WARN-VN": 1, "INFO": 2, "OK": 3}
        shown = sorted(
            (d for d in decls if d["level"] in wanted), key=lambda d: (order[d["level"]], d["file"], d["line"])
        )
        for d in shown:
            print(fmt_decl(d))
        counts = {k: sum(1 for d in decls if d["level"] == k) for k in order}
        print(
            f"\nTổng: ERROR {counts['ERROR']}, WARN-VN {counts['WARN-VN']}, "
            f"INFO {counts['INFO']}, OK {counts['OK']} (quét {scanned} file)"
        )

    bad = any(d["level"] == "ERROR" for d in decls) or any(
        d["level"] == "WARN-VN" and not d.get("ascii") for d in decls
    )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
