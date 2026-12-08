#!/usr/bin/env python3
"""Đổi sắc bảng màu Kafka theo hình nền, không tạo lại bảng màu từ đầu.

Màu gốc được đọc từ hypr/palette.json; module này chỉ xoay sắc độ và điều
chỉnh độ bão hòa theo các màu lấy được từ ảnh.  Không cần cài thêm thư viện
Python: ImageMagick 7 được dùng để lấy histogram và dựng ảnh xem trước.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


DEFAULT_SEEDS = {"accent": "#c94785", "neutral": "#2c2434"}
HEX_RE = re.compile(r"^#(?P<h>[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
RGBA_RE = re.compile(
    r"^rgba\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*"
    r"([0-9]*\.?[0-9]+)\s*\)$",
    re.IGNORECASE,
)
HIST_RE = re.compile(r"^\s*([0-9]+)\s*:\s*\(([-+0-9.]+)\s*,\s*([-+0-9.]+)\s*,\s*([-+0-9.]+)")


def _rgb(value: str) -> tuple[int, int, int] | None:
    match = HEX_RE.fullmatch(value.strip())
    if match:
        value = match.group("h")
        if len(value) == 3:
            value = "".join(c * 2 for c in value)
        return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    match = RGBA_RE.fullmatch(value.strip())
    if match and all(int(match.group(i)) <= 255 for i in (1, 2, 3)):
        return tuple(int(match.group(i)) for i in (1, 2, 3))  # type: ignore[return-value]
    return None


def _hls(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*(channel / 255 for channel in rgb))


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % rgb


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def histogram(path: str | os.PathLike[str]) -> list[tuple[int, tuple[int, int, int]]]:
    """Lấy histogram 16 màu từ ảnh bằng ImageMagick."""
    result = subprocess.run(
        [
            "magick",
            str(path),
            "-resize",
            "200x200",
            "-colors",
            "16",
            "-format",
            "%c",
            "histogram:info:-",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    colors = []
    for line in result.stdout.splitlines():
        match = HIST_RE.match(line)
        if match:
            count = int(match.group(1))
            raw = tuple(float(match.group(i)) for i in (2, 3, 4))
            scale = 1 if max(raw) <= 255 else 257
            rgb = tuple(round(channel / scale) for channel in raw)
            colors.append((count, rgb))  # type: ignore[arg-type]
    return colors


def pick_seeds(hist: list[tuple[int, tuple[int, int, int]]]) -> dict[str, str | None]:
    """Chọn màu nhấn bão hòa và màu nền tối/ít bão hòa từ histogram."""
    candidates = []
    for count, rgb in hist:
        h, lightness, saturation = _hls(rgb)
        if saturation >= 0.25:
            brightness_weight = _clamp(1 - abs(lightness - 0.55) / 0.40)
            score = math.sqrt(count) * saturation * brightness_weight
            if score > 0:
                candidates.append((score, _hex(rgb)))
    accent = max(candidates, default=(0, None))[1]

    neutral = [(_hls(rgb), count) for count, rgb in hist if _hls(rgb)[1] < 0.45 and _hls(rgb)[2] < 0.45]
    if neutral:
        total = sum(count for _, count in neutral)
        hue_x = sum(math.cos(h * 2 * math.pi) * count for (h, _, _), count in neutral) / total
        hue_y = sum(math.sin(h * 2 * math.pi) * count for (h, _, _), count in neutral) / total
        hue = (math.atan2(hue_y, hue_x) / (2 * math.pi)) % 1 if hue_x or hue_y else 0
        lightness = sum(hls[1] * count for hls, count in neutral) / total
        saturation = min(sum(hls[2] * count for hls, count in neutral) / total, 0.35)
        neutral_rgb = colorsys.hls_to_rgb(hue, lightness, saturation)
        neutral = _hex(tuple(round(_clamp(c) * 255) for c in neutral_rgb))
    else:
        neutral = None
    return {"accent": accent, "neutral": neutral}


def _parse(value: str) -> tuple[tuple[int, int, int], float, bool] | None:
    rgb = _rgb(value)
    if rgb is None:
        return None
    match = RGBA_RE.fullmatch(value.strip())
    alpha = float(match.group(4)) if match else 1.0
    return rgb, alpha, bool(match)


def _format(rgb: tuple[int, int, int], alpha: float, rgba: bool) -> str:
    if not rgba:
        return _hex(tuple(max(0, min(255, round(c))) for c in rgb))
    alpha_text = f"{alpha:g}"
    channels = ", ".join(str(max(0, min(255, round(c)))) for c in rgb)
    return f"rgba({channels}, {alpha_text})"


def recolor(
    value: str,
    family: str,
    seeds: dict[str, str | None],
    base: dict[str, str] = DEFAULT_SEEDS,
) -> str:
    """Đổi màu theo họ, giữ nguyên alpha và cú pháp rgba/#."""
    if value.strip().startswith("@") or family == "fixed":
        return value
    parsed = _parse(value)
    seed = seeds.get(family)
    base_seed = base.get(family)
    if parsed is None or not seed or not base_seed:
        return value
    seed_rgb, _, _ = _parse(seed) or (None, None, None)
    base_rgb, _, _ = _parse(base_seed) or (None, None, None)
    if seed_rgb is None or base_rgb is None:
        return value
    if seed.strip().lower() == base_seed.strip().lower():
        return value
    rgb, alpha, is_rgba = parsed
    hue, lightness, saturation = _hls(rgb)
    seed_hue, _, seed_sat = _hls(seed_rgb)
    base_hue, _, base_sat = _hls(base_rgb)
    hue = (hue + seed_hue - base_hue) % 1
    factor = _clamp(seed_sat / max(base_sat, 0.001), 0.6, 1.4)
    saturation = min(saturation * factor, 0.30) if family == "neutral" else _clamp(saturation * factor)
    changed = colorsys.hls_to_rgb(hue, lightness, saturation)
    changed_rgb = tuple(round(channel * 255) for channel in changed)
    if changed_rgb == rgb:
        return value
    return _format(changed_rgb, alpha, is_rgba)


def family_of(name: str, value: str, families: dict[str, list[str]]) -> str:
    for family, names in families.items():
        if name in names:
            return family
    rgb = _rgb(value)
    if rgb is None:
        return "fixed"
    hue, _, saturation = _hls(rgb)
    if saturation < 0.2:
        return "neutral"
    if saturation >= 0.35 and (hue >= 290 / 360 or hue < 15 / 360):
        return "accent"
    return "fixed"


def _luminance(rgb: tuple[int, int, int]) -> float:
    channels = []
    for channel in rgb:
        c = channel / 255
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _adjust_lightness(value: str, direction: int, minimum: float, background: tuple[int, int, int]) -> str:
    parsed = _parse(value)
    if parsed is None:
        return value
    rgb, alpha, is_rgba = parsed
    for delta in (-1, 0, 1):
        candidate = tuple(max(0, min(255, channel + direction * delta)) for channel in rgb)
        if _contrast(candidate, background) >= minimum:
            return _format(candidate, alpha, is_rgba)
    hue, lightness, saturation = _hls(rgb)
    for _ in range(30):
        candidate = tuple(round(c * 255) for c in colorsys.hls_to_rgb(hue, lightness, saturation))
        if _contrast(candidate, background) >= minimum:
            return _format(candidate, alpha, is_rgba)
        lightness = _clamp(lightness + direction * 0.02)
    return _format(
        tuple(round(c * 255) for c in colorsys.hls_to_rgb(hue, lightness, saturation)),
        alpha,
        is_rgba,
    )


def remap(table: dict[str, str], families: dict[str, list[str]], seeds: dict[str, str | None]) -> dict[str, str]:
    """Đổi bảng màu và sửa các vai trò chữ/nhấn nếu tương phản chưa đủ."""
    result = {name: recolor(value, family_of(name, value, families), seeds) for name, value in table.items()}

    def resolved(name: str) -> tuple[int, int, int] | None:
        value = result.get(name, "")
        seen = set()
        while value.startswith("@") and value not in seen:
            seen.add(value)
            value = result.get(value[1:], "")
        return _rgb(value)

    def base_rgb(name: str) -> tuple[int, int, int] | None:
        value, seen = table.get(name, ""), set()
        while value.startswith("@") and value not in seen:
            seen.add(value)
            value = table.get(value[1:], "")
        return _rgb(value)

    def need(first, second, cap):
        """Ngưỡng = độ tương phản của bảng màu GỐC (tối đa cap): màu mới không kém bản gốc, bản gốc không bị đổi."""
        a, b = base_rgb(first) if first != "#fff" else (255, 255, 255), base_rgb(second)
        return min(cap, _contrast(a, b) - 0.01) if a and b else cap

    accent = resolved("accent")
    need_acc = need("#fff", "accent", 4.5)
    if accent and _contrast((255, 255, 255), accent) < need_acc:
        result["accent"] = _adjust_lightness(result["accent"], -1, need_acc, (255, 255, 255))
    background = resolved("bg") or _rgb(DEFAULT_SEEDS["neutral"])
    if background:
        # accent_fg = chữ/icon màu nhấn TRÊN NỀN TỐI → so với nền (so với accent thì cùng tông, không bao giờ đạt 4.5
        # và bị đẩy lên trắng — lỗi bản đầu)
        fg = resolved("accent_fg")
        need_fg, need_text = need("accent_fg", "bg", 4.5), need("text", "bg", 7)
        if fg and "accent_fg" in result and _contrast(fg, background) < need_fg:
            result["accent_fg"] = _adjust_lightness(result["accent_fg"], 1, need_fg, background)
        text = resolved("text")
        if text and "text" in result and _contrast(text, background) < need_text:
            result["text"] = _adjust_lightness(result["text"], 1, need_text, background)
    return {name: value for name, value in result.items() if value != table.get(name)}


def _load_palette(
    path: str | os.PathLike[str],
) -> tuple[dict[str, str], dict[str, list[str]]]:
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    table = {name: value for section in ("flat", "pixel", "kind") for name, value in data.get(section, {}).items()}
    families = {name: values for name, values in data.get("families", {}).items() if isinstance(values, list)}
    return table, families


def from_image(
    path: str | os.PathLike[str], palette_json_path: str | os.PathLike[str]
) -> tuple[dict[str, str | None], dict[str, str]]:
    """Đọc palette, lấy seed từ ảnh và trả về seed cùng các thay đổi."""
    table, families = _load_palette(palette_json_path)
    seeds = pick_seeds(histogram(path))
    return seeds, remap(table, families, seeds)


def _preview(image: str, output: str, palette_path: str) -> None:
    table, families = _load_palette(palette_path)
    seeds = pick_seeds(histogram(image))
    changes = remap(table, families, seeds)
    main = [
        "bg",
        "surface",
        "text",
        "dim",
        "accent",
        "accent_fg",
        "warn",
        "crit",
        "gold",
        "lilac",
        "px_panel",
        "px_card",
        "kind_wifi",
        "kind_ok",
        "meter_mp",
        "meter_net",
    ]
    with tempfile.TemporaryDirectory(prefix="wallcolor-") as temp:
        rows = []
        for name in main:  # mỗi hàng: [cũ][mới], nhãn đen/trắng theo độ sáng ô cho dễ đọc
            pair = []
            for suffix, value in (
                ("old", table.get(name, "#000000")),
                ("new", changes.get(name, table.get(name, "#000000"))),
            ):
                rgb = _rgb(value) or (0, 0, 0)
                ink = "black" if _luminance(rgb) > 0.4 else "white"
                tile = Path(temp) / f"{name}-{len(pair)}.png"
                subprocess.run(
                    ["magick", "-size", "200x34", f"xc:{_hex(rgb)}", "-fill", ink, "-gravity", "center",
                     "-pointsize", "13", "-annotate", "+0+0", f"{name} · {suffix}", str(tile)],
                    check=True,
                )  # fmt: skip
                pair.append(str(tile))
            row = Path(temp) / f"row-{name}.png"
            subprocess.run(
                ["magick", *pair, "-background", "#1a1a1a", "-splice", "4x0", "+append", str(row)], check=True
            )
            rows.append(str(row))
        grid = Path(temp) / "grid.png"
        subprocess.run(["magick", *rows, "-background", "#1a1a1a", "-splice", "0x4", "-append", str(grid)], check=True)
        src = Path(temp) / "source.png"
        subprocess.run(["magick", image, "-resize", "x" + "680", str(src)], check=True)
        subprocess.run(
            ["magick", str(src), str(grid), "-background", "#1a1a1a", "-gravity", "north", "-splice", "8x0",
             "+append", output],
            check=True,
        )  # fmt: skip


def _selftest() -> None:
    magick = subprocess.run(["magick", "-version"], capture_output=True, text=True)
    if magick.returncode != 0:
        print("wallcolor.py selftest: bỏ qua phần ảnh vì không có magick; kiểm tra thuần sẽ chạy")
    assert recolor("#c94785", "fixed", DEFAULT_SEEDS) == "#c94785"
    assert recolor("@accent", "accent", DEFAULT_SEEDS) == "@accent"
    assert recolor("rgba(201, 71, 133, 0.24)", "accent", DEFAULT_SEEDS) == "rgba(201, 71, 133, 0.24)"
    assert _hls((255, 0, 0))[0] == 0
    assert _contrast((255, 255, 255), (0, 0, 0)) == 21
    if magick.returncode == 0:
        with tempfile.TemporaryDirectory(prefix="wallcolor-test-") as temp:
            blue = Path(temp) / "blue.png"
            gray = Path(temp) / "gray.png"
            pink = Path(temp) / "pink.png"
            for path, color in (
                (blue, "#2040d0"),
                (gray, "#888888"),
                (pink, "#d04080"),
            ):
                subprocess.run(["magick", "-size", "80x80", f"xc:{color}", str(path)], check=True)
            assert pick_seeds(histogram(gray))["accent"] is None
            seed = pick_seeds(histogram(blue))["accent"]
            assert seed is not None and 180 <= _hls(_rgb(seed) or (0, 0, 0))[0] * 360 <= 260
            table, families = (
                _load_palette(Path(__file__).parent / "missing-palette.json")
                if False
                else (
                    {
                        "bg": "#2c2434",
                        "accent": "#c94785",
                        "text": "#fbf7fd",
                        "on_accent": "#ffffff",
                    },
                    {
                        "neutral": ["bg", "text"],
                        "accent": ["accent"],
                        "fixed": ["on_accent"],
                    },
                )
            )
            default_changes = remap(table, families, DEFAULT_SEEDS)
            for name, value in default_changes.items():
                before = _rgb(table[name])
                after = _rgb(value)
                assert before and after and max(abs(a - b) for a, b in zip(before, after)) <= 1
    # bảng màu thật + seed đỏ (ảnh kafka_landscape_3): accent_fg phải còn là màu đỏ/hồng, không bị đẩy thành trắng
    real_path = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "palette.json")
    if os.path.isfile(real_path):
        table, families = _load_palette(real_path)
        assert not remap(table, families, DEFAULT_SEEDS), "seed mặc định phải không đổi gì"
        red = remap(table, families, {"accent": "#c5525c", "neutral": "#312220"})
        fg = _rgb(red.get("accent_fg", table["accent_fg"])) or (255, 255, 255)
        _h, light, sat = _hls(fg)
        assert sat > 0.3 and light < 0.85, f"accent_fg bị bạc màu: {_hex(fg)}"
        bg = _rgb(red.get("bg", table["bg"])) or (0, 0, 0)
        assert _contrast(fg, bg) >= 4.2 and _contrast((255, 255, 255), _rgb(red.get("accent", table["accent"]))) >= 4.4
    print("wallcolor.py selftest OK")


def main() -> int:
    parser = argparse.ArgumentParser(description="Màu Kafka theo hình nền")
    sub = parser.add_subparsers(dest="command")
    extract = sub.add_parser("extract")
    extract.add_argument("image")
    preview = sub.add_parser("preview")
    preview.add_argument("image")
    preview.add_argument("output")
    preview.add_argument(
        "--palette",
        default="/home/tuananh/Desktop/repo_4Fun/custom_desktop/hypr/palette.json",
    )
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        _selftest()
        return 0
    palette = "/home/tuananh/Desktop/repo_4Fun/custom_desktop/hypr/palette.json"
    if args.command == "extract":
        seeds, changes = from_image(args.image, palette)
        print(json.dumps({"seeds": seeds, "changes": changes}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "preview":
        _preview(args.image, args.output, args.palette)
        return 0
    parser.error("cần extract, preview hoặc --selftest")
    return 2


if __name__ == "__main__":
    sys.exit(main())
