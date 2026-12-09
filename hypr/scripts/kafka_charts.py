#!/usr/bin/env python3
# Màu giao diện lấy từ hypr/palette.json qua hypr/scripts/palette.py.
"""Biểu đồ Cairo cho popup Thống kê của Kafka/Hyprland.

Module này chỉ nhận một ``cairo.Context`` đã có sẵn và vẽ trực tiếp lên đó;
không khởi tạo GTK hay đụng tới màn hình. Chữ được vẽ qua PangoCairo để giữ
đúng kiểu chữ FiraCode Nerd Font ở cả hai phong cách giao diện.
"""

from __future__ import annotations
import palette

import argparse
import math
import statistics
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo


def rgb(hex_color: str) -> tuple[float, float, float]:
    """Đổi ``#rrggbb`` thành bộ ba màu Cairo trong khoảng 0..1."""
    value = hex_color.lstrip("#")
    if len(value) != 6:
        raise ValueError("màu phải có dạng #rrggbb")
    return tuple(int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))


def role_rgb(role, fallback):
    return palette.rgba01(role, (*fallback, 1.0))[:3]


FONT = "FiraCode Nerd Font"
TEXT = role_rgb("text", (251 / 255, 247 / 255, 253 / 255))
DIM = role_rgb("dim", (212 / 255, 202 / 255, 222 / 255))
FAINT = rgb("#c9bdd6")
EDGE = role_rgb("px_edge", (20 / 255, 14 / 255, 26 / 255))
PIXEL_LINE = rgb("#3a2f46")
ACCENT = role_rgb("accent", (201 / 255, 71 / 255, 133 / 255))
PINK_HI = role_rgb("px_pinkfg", (240 / 255, 140 / 255, 187 / 255))
GRID = (1.0, 1.0, 1.0)


def nice_max(value: float) -> float:
    """Làm tròn số dương lên dạng 1, 2 hoặc 5 nhân 10^n."""
    if not math.isfinite(value) or value <= 0:
        return 1.0
    power = 10 ** math.floor(math.log10(value))
    scaled = value / power
    step = 1 if scaled <= 1 else 2 if scaled <= 2 else 5 if scaled <= 5 else 10
    return float(step * power)


def fmt_rate(bytes_per_s: float) -> str:
    """Định dạng tốc độ mạng ngắn gọn, dùng đơn vị thập phân."""
    value = max(0.0, float(bytes_per_s))
    for suffix, divisor in (("G", 1e9), ("M", 1e6), ("K", 1e3)):
        if value >= divisor:
            amount = value / divisor
            return f"{amount:.1f}{suffix}" if amount < 10 else f"{amount:.0f}{suffix}"
    return f"{int(value)}B"


def fmt_time(timestamp: float) -> str:
    """Định dạng timestamp Unix theo giờ địa phương ``HH:MM``."""
    try:
        return time.strftime("%H:%M", time.localtime(float(timestamp)))
    except (OverflowError, OSError, TypeError, ValueError):
        return "--:--"


def value_at(points: Iterable[tuple[float, float | None]], t: float) -> float | None:
    """Lấy điểm gần ``t`` nhất; bỏ qua nếu cách quá hai bước dữ liệu."""
    values = [(float(point_t), value) for point_t, value in points if value is not None]
    if not values:
        return None
    values.sort()
    nearest_t, nearest = min(values, key=lambda item: abs(item[0] - float(t)))
    if len(values) > 1:
        step = statistics.median(values[i][0] - values[i - 1][0] for i in range(1, len(values)))
    else:
        step = 0.0
    if (step == 0 and nearest_t != float(t)) or (step and abs(nearest_t - float(t)) > step * 2):
        return None
    return float(nearest)


def fmt_dur_short(seconds: float) -> str:
    """Định dạng thời lượng gọn theo giờ/phút tiếng Việt."""
    minutes = max(0, int(float(seconds) // 60))
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}" if minutes else f"{hours}h"
    return f"{minutes}p"


def _color(ctx: cairo.Context, color: tuple[float, float, float], alpha: float = 1.0) -> None:
    ctx.set_source_rgba(*color, alpha)


def _text(
    ctx: cairo.Context,
    value: object,
    x: float,
    y: float,
    size: float = 8,
    color: tuple[float, float, float] = TEXT,
    bold: bool = False,
    draw: bool = True,
) -> tuple[int, int]:
    """Vẽ chữ bằng PangoCairo (draw=False = chỉ đo), trả về kích thước layout theo pixel."""
    layout = PangoCairo.create_layout(ctx)
    desc = Pango.FontDescription.from_string(FONT)
    desc.set_size(max(1, int(size * Pango.SCALE)))
    desc.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
    layout.set_font_description(desc)
    layout.set_text(str(value), -1)
    width, height = layout.get_pixel_size()
    if not draw:
        return width, height
    _color(ctx, color)
    ctx.move_to(x, y)
    PangoCairo.show_layout(ctx, layout)
    return width, height


def _rect(ctx: cairo.Context, x: float, y: float, w: float, h: float, color, alpha: float = 1.0) -> None:
    if w <= 0 or h <= 0:
        return
    _color(ctx, color, alpha)
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def _frame(ctx: cairo.Context, w: float, h: float, style: str) -> None:
    if w <= 0 or h <= 0:
        return
    ctx.save()
    if style == "pixel":
        _rect(ctx, 0, 0, w, h, EDGE)
        _rect(ctx, 2, 2, max(0, w - 4), max(0, h - 4), PIXEL_LINE)
        _rect(ctx, 2, 2, max(0, w - 4), 1, PINK_HI)
        _rect(ctx, 2, 2, 1, max(0, h - 4), PINK_HI)
    else:
        ctx.set_line_width(1)
        _color(ctx, (1, 1, 1), 0.12)
        ctx.rectangle(0.5, 0.5, max(0, w - 1), max(0, h - 1))
        ctx.stroke()
    ctx.restore()


def _segments(points: Iterable[tuple[float, float | None]]) -> list[list[tuple[float, float]]]:
    result: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for t, value in points:
        if value is None or not math.isfinite(float(value)):
            if current:
                result.append(current)
                current = []
            continue
        current.append((float(t), float(value)))
    if current:
        result.append(current)
    return result


def _plot_box(w: float, h: float) -> tuple[float, float, float, float]:
    return 40, 22, max(1.0, w - 48), max(1.0, h - 44)


def _legend(ctx: cairo.Context, series: list[dict], w: float, y: float, fmt=None) -> None:
    x = max(4.0, w - 5)
    for item in reversed(series):
        label = str(item.get("label", ""))
        value = next((v for _, v in reversed(item.get("points", [])) if v is not None), None)
        suffix = "" if value is None else " " + (fmt(value) if fmt else f"{value:.0f}")
        tw, _ = _text(ctx, label + suffix, 0, 0, 7, DIM, draw=False)
        x -= tw + 13
        _rect(ctx, x, y + 3, 7, 7, tuple(item.get("color", ACCENT)))
        _text(ctx, label + suffix, x + 10, y, 7, DIM)


def line_chart(
    ctx: cairo.Context,
    w: float,
    h: float,
    series: list[dict],
    *,
    t0: float,
    t1: float,
    y_min: float = 0,
    y_max: float | None = None,
    unit: str = "",
    style: str = "flat",
    title: str | None = None,
    fmt: Callable[[float], str] | None = None,
    grid_rows: int = 4,
    now_label: bool = True,
) -> None:
    """Vẽ nhiều series có thể bị ngắt đoạn bởi các giá trị ``None``."""
    w, h = max(0.0, float(w)), max(0.0, float(h))
    style = "pixel" if style == "pixel" else "flat"
    _frame(ctx, w, h, style)
    all_values = [
        float(v) for item in series for _, v in item.get("points", []) if v is not None and math.isfinite(float(v))
    ]
    if not all_values:
        _text(ctx, "Chưa có dữ liệu", max(2, (w - 92) / 2), max(2, (h - 10) / 2), 8, FAINT)
        return
    if y_max is None:
        y_max = nice_max(max(all_values) * 1.15)
    y_max = max(float(y_max), float(y_min) + 1e-9)
    if fmt is None:
        fmt = lambda value: f"{value:g}{unit}"
    left, top, plot_w, plot_h = _plot_box(w, h)
    bottom = top + plot_h
    title_text = title or ""
    if title_text:
        _text(ctx, title_text, 6, 3, 10, TEXT, bold=True)
    _legend(ctx, series, w, 3, fmt)
    rows = max(1, int(grid_rows))
    ctx.save()
    ctx.rectangle(left, top, plot_w, plot_h)
    ctx.clip()
    if style == "pixel":
        ctx.set_antialias(cairo.ANTIALIAS_NONE)
        for gx in range(int(left // 4) * 4, int(left + plot_w) + 1, 4):
            ctx.set_line_width(1)
            _color(ctx, PIXEL_LINE, 0.72)
            ctx.move_to(gx + 0.5, top)
            ctx.line_to(gx + 0.5, bottom)
            ctx.stroke()
        for gy in range(int(top // 4) * 4, int(bottom) + 1, 4):
            _color(ctx, PIXEL_LINE, 0.72)
            ctx.move_to(left, gy + 0.5)
            ctx.line_to(left + plot_w, gy + 0.5)
            ctx.stroke()
    else:
        ctx.set_antialias(cairo.ANTIALIAS_DEFAULT)
        for row in range(rows + 1):
            gy = top + plot_h * row / rows
            ctx.set_line_width(1)
            _color(ctx, GRID, 0.08)
            ctx.move_to(left, gy + 0.5)
            ctx.line_to(left + plot_w, gy + 0.5)
            ctx.stroke()
    x_span = float(t1) - float(t0)
    x_span = x_span if abs(x_span) > 1e-12 else 1.0

    def xy(point: tuple[float, float]) -> tuple[float, float]:
        px = left + (point[0] - t0) / x_span * plot_w
        py = bottom - (point[1] - y_min) / (y_max - y_min) * plot_h
        return px, py

    for item in series:
        color = tuple(item.get("color", ACCENT))
        segments = _segments(item.get("points", []))
        if style == "pixel":
            ctx.set_antialias(cairo.ANTIALIAS_NONE)
            for segment in segments:
                mapped = [xy(point) for point in segment]
                if item.get("fill") and mapped:
                    ctx.move_to(mapped[0][0], bottom)
                    ctx.line_to(*mapped[0])
                    for px, py in mapped[1:]:
                        ctx.line_to(px, py)
                    ctx.line_to(mapped[-1][0], bottom)
                    ctx.close_path()
                    _color(ctx, color, 0.18)
                    ctx.fill()
                for (x1, y1), (x2, y2) in zip(mapped, mapped[1:]):
                    ctx.set_line_width(2)
                    _color(ctx, color)
                    ctx.move_to(x1, y1)
                    ctx.line_to(x2, y1)
                    ctx.line_to(x2, y2)
                    ctx.stroke()
                if mapped:
                    _rect(ctx, mapped[-1][0] - 2, mapped[-1][1] - 2, 4, 4, color)
        else:
            ctx.set_antialias(cairo.ANTIALIAS_DEFAULT)
            for segment in segments:
                mapped = [xy(point) for point in segment]
                if item.get("fill") and mapped:
                    ctx.move_to(mapped[0][0], bottom)
                    ctx.line_to(*mapped[0])
                    for px, py in mapped[1:]:
                        ctx.line_to(px, py)
                    ctx.line_to(mapped[-1][0], bottom)
                    ctx.close_path()
                    pattern = cairo.LinearGradient(0, top, 0, bottom)
                    pattern.add_color_stop_rgba(0, *color, 0.35)
                    pattern.add_color_stop_rgba(1, *color, 0)
                    ctx.set_source(pattern)
                    ctx.fill()
                if len(mapped) == 1:
                    ctx.set_line_width(2)
                    _color(ctx, color)
                    ctx.arc(mapped[0][0], mapped[0][1], 2, 0, math.tau)
                    ctx.fill()
                elif mapped:
                    ctx.set_line_width(2)
                    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
                    _color(ctx, color)
                    ctx.move_to(*mapped[0])
                    for px, py in mapped[1:]:
                        ctx.line_to(px, py)
                    ctx.stroke()
                    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
                    ctx.arc(mapped[-1][0], mapped[-1][1], 2.5, 0, math.tau)
                    ctx.fill()
    ctx.restore()
    for row in range(rows + 1):
        value = y_max - (y_max - y_min) * row / rows
        _text(ctx, fmt(value), 3, top + plot_h * row / rows - 5, 8.5, FAINT)
    for tick, label in ((t0, fmt_time(t0)), ((t0 + t1) / 2, fmt_time((t0 + t1) / 2)), (t1, fmt_time(t1))):
        x = left + (tick - t0) / x_span * plot_w
        _text(ctx, label, max(2, min(w - 42, x - 12)), bottom + 4, 8.5, FAINT)
    if now_label and series:
        last = next((v for _, v in reversed(series[0].get("points", [])) if v is not None), None)
        if last is not None and title_text:
            suffix = fmt(last)
            title_width, _ = _text(ctx, title_text, 0, 0, 10, TEXT, bold=True, draw=False)
            _text(ctx, suffix, min(w - 4, 6 + title_width + 5), 3, 8.5, PINK_HI, bold=True)


def metric_card(
    ctx: cairo.Context,
    w: float,
    h: float,
    series: list[dict],
    *,
    t0: float,
    t1: float,
    y_min: float = 0,
    y_max: float | None = None,
    unit: str = "",
    style: str = "flat",
    title: str = "",
    fmt: Callable[[float], str] | None = None,
    cursor_x: float | None = None,
) -> dict:
    """Vẽ thẻ số đo gồm thông tin tóm tắt, biểu đồ và tooltip theo con trỏ."""
    w, h = max(0.0, float(w)), max(0.0, float(h))
    style = "pixel" if style == "pixel" else "flat"
    _frame(ctx, w, h, style)
    if fmt is None:
        fmt = lambda value: f"{value:g}{unit}"
    left = min(120.0, max(76.0, w * 0.34))
    axis_w = 54.0 if w >= 260 else 30.0  # chỗ cho nhãn trục y ở mép phải ("449K/s", "100%", "90°C")
    plot = (left + 10, 30, max(1.0, w - left - 14 - axis_w), max(1.0, h - 54))
    px, py, pw, ph = plot
    if title:
        _text(ctx, title, 10, 8, 10, DIM, bold=True)
    valid_by_item = []
    for item in series:
        vals = [
            float(v) for t, v in item.get("points", []) if t0 <= t <= t1 and v is not None and math.isfinite(float(v))
        ]
        valid_by_item.append(vals)
    first = valid_by_item[0] if valid_by_item else []
    current = value_at(series[0].get("points", []), t1) if series else None
    if current is None and first:
        current = first[-1]
    first_color = tuple(series[0].get("color", ACCENT)) if series else ACCENT
    _text(ctx, "—" if current is None else fmt(current), 10, 25, 22, first_color, bold=True)
    if first:
        _text(ctx, f"TB {fmt(sum(first) / len(first))}", 10, 53, 8.5, DIM)
        _text(ctx, f"Cao {fmt(max(first))}", 10, 66, 8.5, DIM)
    if len(series) > 1:
        second = value_at(series[1].get("points", []), t1)
        if second is not None:
            _text(ctx, fmt(second), 10, 80, 10, tuple(series[1].get("color", PINK_HI)), bold=True)
    if y_max is None:
        values = [v for vals in valid_by_item for v in vals]
        y_max = nice_max(max(values) * 1.15) if values else max(y_min + 1, 1)
    y_max = max(float(y_max), float(y_min) + 1e-9)
    if not first:
        _text(ctx, "Đang thu thập dữ liệu…", px + max(2, (pw - 150) / 2), py + ph / 2, 8.5, FAINT)
        return {"plot": plot}
    span = max(1e-9, float(t1) - float(t0))

    def xy(t, value):
        return px + (t - t0) / span * pw, py + ph - (value - y_min) / (y_max - y_min) * ph

    for row in range(3):
        gy = py + ph * row / 2
        _color(ctx, GRID, 0.11)
        ctx.set_line_width(1)
        ctx.move_to(px, gy + 0.5)
        ctx.line_to(px + pw, gy + 0.5)
        ctx.stroke()
        _text(ctx, fmt(y_max - (y_max - y_min) * row / 2), px + pw + 4, gy - 5, 8.5, FAINT)
    for tick, label in ((t0, fmt_time(t0)), ((t0 + t1) / 2, fmt_time((t0 + t1) / 2)), (t1, "bây giờ")):
        tx = px + (tick - t0) / span * pw
        tw, _ = _text(ctx, label, 0, 0, 8.5, FAINT, draw=False)
        _text(ctx, label, max(px, min(px + pw - tw, tx - tw / 2)), py + ph + 7, 8.5, FAINT)
    for index, item in enumerate(series):
        color = tuple(item.get("color", ACCENT))
        segments = _segments(
            (float(t), None if v is None else float(v)) for t, v in item.get("points", []) if t0 <= t <= t1
        )
        for segment in segments:
            mapped = [xy(t, value) for t, value in segment]
            if index == 0 and mapped:
                ctx.move_to(mapped[0][0], py + ph)
                ctx.line_to(*mapped[0])
                for point in mapped[1:]:
                    ctx.line_to(*point)
                ctx.line_to(mapped[-1][0], py + ph)
                ctx.close_path()
                _color(ctx, color, 0.2)
                ctx.fill()
            if not mapped:
                continue
            _color(ctx, color)
            ctx.set_line_width(3 if style == "pixel" else 2.5)
            ctx.set_line_cap(cairo.LINE_CAP_SQUARE if style == "pixel" else cairo.LINE_CAP_ROUND)
            ctx.move_to(*mapped[0])
            last_y = mapped[0][1]
            for x1, y1 in mapped[1:]:
                if style == "pixel":
                    ctx.line_to(x1, last_y)
                ctx.line_to(x1, y1)
                last_y = y1
            ctx.stroke()
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            _rect(ctx, mapped[-1][0] - 3, mapped[-1][1] - 3, 6, 6, color)
            _rect(ctx, mapped[-1][0] - 1, mapped[-1][1] - 1, 2, 2, TEXT)
    if cursor_x is not None and px <= cursor_x <= px + pw:
        cx = cursor_x
        ctx.save()
        ctx.set_dash((3, 3))
        _color(ctx, DIM, 0.75)
        ctx.set_line_width(1)
        ctx.move_to(cx, py)
        ctx.line_to(cx, py + ph)
        ctx.stroke()
        ctx.restore()
        cursor_t = t0 + (cx - px) / pw * span
        lines = [fmt_time(cursor_t)]
        for item in series:
            value = value_at(item.get("points", []), cursor_t)
            if value is not None:
                x_dot, y_dot = xy(cursor_t, value)
                _rect(ctx, x_dot - 3, y_dot - 3, 6, 6, tuple(item.get("color", ACCENT)))
                lines.append(fmt(value))
        label = "  ".join(lines)
        tw, th = _text(ctx, label, 0, 0, 8.5, TEXT, draw=False)
        bx = max(px, min(px + pw - tw - 10, cx + 7))
        by = max(py, min(py + ph - th - 8, py + 5))
        _rect(ctx, bx, by, tw + 10, th + 8, EDGE, 0.88)
        _text(ctx, label, bx + 5, by + 4, 8.5, TEXT)
    return {"plot": plot}


def bar_chart(
    ctx: cairo.Context,
    w: float,
    h: float,
    bars: list[tuple[str, float]],
    *,
    color: tuple[float, float, float],
    style: str = "flat",
    unit: str = "",
    fmt: Callable[[float], str] | None = None,
    value_fmt: Callable[[float], str] | None = None,
    title: str | None = None,
    subtitle: str = "",
    highlight_last: bool = True,
) -> None:
    """Vẽ các cột dọc, có nhãn và giá trị trên đầu mỗi cột."""
    w, h = max(0.0, float(w)), max(0.0, float(h))
    style = "pixel" if style == "pixel" else "flat"
    _frame(ctx, w, h, style)
    if not bars:
        _text(ctx, "Chưa có dữ liệu", max(2, (w - 92) / 2), max(2, (h - 10) / 2), 8, FAINT)
        return
    if fmt is None:
        fmt = lambda value: f"{value:g}{unit}"
    if value_fmt is None:
        value_fmt = fmt
    if title:
        _text(ctx, title, 6, 3, 10, TEXT, bold=True)
        if subtitle:
            tw, _ = _text(ctx, title, 0, 0, 10, TEXT, bold=True, draw=False)
            _text(ctx, subtitle, 12 + tw, 5, 8.5, FAINT)
    left, top, plot_w, plot_h = 28, 22, max(1.0, w - 34), max(1.0, h - 46)
    max_value = max(0.0, max(float(value) for _, value in bars))
    scale = nice_max(max_value * 1.1) if max_value else 1.0
    slot = plot_w / max(1, len(bars))
    bar_w = max(1.0, slot * 0.58)
    for index, (label, raw_value) in enumerate(bars):
        value = max(0.0, float(raw_value))
        bh = plot_h * value / scale
        x = left + index * slot + (slot - bar_w) / 2
        y = top + plot_h - bh
        fill_color = tuple(color)
        if style == "pixel":
            ctx.set_antialias(cairo.ANTIALIAS_NONE)
            fill_color = tuple(min(1.0, c * (1.2 if index == len(bars) - 1 and highlight_last else 1.0)) for c in color)
            _rect(ctx, x, top + plot_h - 1, bar_w, 1, EDGE)
            block = 4
            for yy in range(int(top + plot_h - block), int(y) - 1, -block):
                _rect(ctx, x, yy, bar_w, min(block - 1, top + plot_h - yy), fill_color)
        else:
            ctx.set_antialias(cairo.ANTIALIAS_DEFAULT)
            radius = min(4.0, bar_w / 2, bh)
            _color(ctx, fill_color)
            ctx.new_path()
            ctx.move_to(x, top + plot_h)
            ctx.line_to(x, y + radius)
            ctx.arc(x + radius, y + radius, radius, math.pi, 1.5 * math.pi)
            ctx.arc(x + bar_w - radius, y + radius, radius, 1.5 * math.pi, 2 * math.pi)
            ctx.line_to(x + bar_w, top + plot_h)
            ctx.close_path()
            ctx.fill()
        value_text = value_fmt(value)
        tw, _ = _text(ctx, value_text, 0, 0, 9, DIM, bold=True, draw=False)
        _text(ctx, value_text, x + (bar_w - tw) / 2, max(top, y - 12), 9, DIM, bold=True)
        if index == len(bars) - 1 and highlight_last:
            ctx.set_line_width(1.5)
            _color(ctx, PINK_HI)
            ctx.rectangle(x - 1, y - 1, bar_w + 2, max(2, bh) + 2)
            ctx.stroke()
        tw, _ = _text(ctx, label, 0, 0, 8.5, FAINT, draw=False)
        _text(ctx, label, x + (bar_w - tw) / 2, top + plot_h + 4, 8.5, FAINT)


def sparkline(
    ctx: cairo.Context,
    w: float,
    h: float,
    values: list[float | None],
    color: tuple[float, float, float],
    style: str = "flat",
) -> None:
    """Vẽ đường xu hướng nhỏ, không trục và chịu được dữ liệu rỗng."""
    values = list(values)
    valid = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not valid or w <= 0 or h <= 0:
        return
    lo, hi = min(valid), max(valid)
    if hi == lo:
        lo -= 0.5
        hi += 0.5
    denom = max(1, len(values) - 1)
    style = "pixel" if style == "pixel" else "flat"
    ctx.save()
    ctx.rectangle(0, 0, w, h)
    ctx.clip()
    ctx.set_antialias(cairo.ANTIALIAS_NONE if style == "pixel" else cairo.ANTIALIAS_DEFAULT)
    segment: list[tuple[float, float]] = []

    def draw_segment(points: list[tuple[float, float]]) -> None:
        if not points:
            return
        mapped = [(x * w, h - (value - lo) / (hi - lo) * h) for x, value in points]
        if len(mapped) == 1:
            _rect(ctx, mapped[0][0] - 1, mapped[0][1] - 1, 2, 2, color)
            return
        ctx.set_line_width(2)
        ctx.set_line_cap(cairo.LINE_CAP_SQUARE if style == "pixel" else cairo.LINE_CAP_ROUND)
        _color(ctx, color)
        ctx.move_to(*mapped[0])
        for px, py in mapped[1:]:
            ctx.line_to(px, py)
        ctx.stroke()

    for i, value in enumerate(values):
        if value is None:
            draw_segment(segment)
            segment = []
        elif not math.isfinite(float(value)):
            draw_segment(segment)
            segment = []
        elif not segment:
            segment = [(i / denom, float(value))]
        else:
            segment.append((i / denom, float(value)))
    draw_segment(segment)
    ctx.restore()


def _sample_data() -> tuple[list[dict], list[tuple[str, float]]]:
    now = time.time()
    times = [now - (11 - i) * 300 for i in range(12)]
    cpu = [28, 35, 42, None, 48, 58, 46, 51, 63, 55, 69, 61]
    temp = [44, 45, 46, None, 48, 50, 49, 52, 54, 53, 55, 56]
    ram = [38, 40, 41, None, 43, 44, 46, 45, 47, 49, 48, 50]
    down = [12000, 18000, 22000, None, 40000, 32000, 28000, 50000, 64000, 52000, 76000, 88000]
    up = [3000, 5000, 4500, None, 7000, 9000, 8000, 12000, 11000, 15000, 13000, 18000]
    return [
        {
            "label": "CPU",
            "color": role_rgb("meter_exp", (242 / 255, 193 / 255, 78 / 255)),
            "points": list(zip(times, cpu)),
            "fill": True,
        },
        {
            "label": "TMP",
            "color": role_rgb("meter_tmp", (240 / 255, 136 / 255, 79 / 255)),
            "points": list(zip(times, temp)),
            "fill": True,
        },
        {
            "label": "RAM",
            "color": role_rgb("meter_mp", (125 / 255, 108 / 255, 240 / 255)),
            "points": list(zip(times, ram)),
            "fill": True,
        },
        {
            "label": "NET ↓",
            "color": role_rgb("meter_net", (127 / 255, 214 / 255, 194 / 255)),
            "points": list(zip(times, down)),
            "fill": False,
        },
        {
            "label": "NET ↑",
            "color": role_rgb("px_pinkfg", (240 / 255, 140 / 255, 187 / 255)),
            "points": list(zip(times, up)),
            "fill": False,
        },
    ], [("T2", 35), ("T3", 52), ("T4", 42), ("T5", 68), ("T6", 58), ("T7", 76), ("CN", 64)]


def _draw_preview(path: Path) -> None:
    width, height = 560, 980
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    _rect(ctx, 0, 0, width, height, rgb("#2c2434"))
    series, bars = _sample_data()
    now = time.time()
    for offset, style in ((0, "flat"), (280, "pixel")):
        _text(ctx, style.upper(), offset + 8, 8, 9, PINK_HI, bold=True)
        ctx.save()
        ctx.translate(offset, 30)
        metric_card(
            ctx,
            268,
            170,
            [series[0]],
            t0=now - 3300,
            t1=now,
            y_max=100,
            unit="%",
            style=style,
            title="CPU",
            cursor_x=225 if style == "flat" else None,
        )
        ctx.restore()
        ctx.save()
        ctx.translate(offset, 215)
        metric_card(ctx, 268, 170, [series[2]], t0=now - 3300, t1=now, y_max=100, unit="%", style=style, title="RAM")
        ctx.restore()
        ctx.save()
        ctx.translate(offset, 400)
        metric_card(ctx, 268, 170, series[3:], t0=now - 3300, t1=now, style=style, title="NET ↓↑", fmt=fmt_rate)
        ctx.restore()
        ctx.save()
        ctx.translate(offset, 585)
        metric_card(ctx, 268, 170, [], t0=now - 3300, t1=now, style=style, title="NHIỆT ĐỘ")
        ctx.restore()
        ctx.save()
        ctx.translate(offset, 770)
        bar_chart(
            ctx, 268, 190, bars, color=ACCENT, style=style, title="7 ngày", subtitle="tổng 7 ngày 12h30", unit="%"
        )
        ctx.restore()
    surface.write_to_png(str(path))


def _selftest() -> None:
    assert nice_max(0) == 1
    assert nice_max(1.1) == 2
    assert nice_max(4.1) == 5
    assert fmt_rate(1_200_000) == "1.2M"
    assert fmt_rate(340_000) == "340K"
    assert fmt_rate(12) == "12B"
    assert fmt_dur_short(0) == "0p"
    assert fmt_dur_short(45 * 60) == "45p"
    assert fmt_dur_short(2 * 3600 + 15 * 60) == "2h15"
    points = [(0, 1), (10, None), (20, 3), (30, 5)]
    assert value_at(points, 20) == 3
    assert value_at([(30, 5), (0, 1), (20, 3)], 100) is None
    assert value_at(points, 100) is None
    assert len(fmt_time(time.time())) == 5
    for width, height in ((1, 1), (8, 5), (40, 20), (180, 100)):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        ctx = cairo.Context(surface)
        empty = [{"label": "x", "color": ACCENT, "points": [(0, None)]}]
        line_chart(ctx, width, height, empty, t0=0, t1=1)
        line_chart(ctx, width, height, [{"label": "x", "color": ACCENT, "points": [(0, 0)]}], t0=0, t1=1)
        line_chart(
            ctx, width, height, [{"label": "x", "color": ACCENT, "points": [(0, -2), (1, 0)]}], t0=0, t1=1, y_min=-3
        )
        bar_chart(ctx, width, height, [], color=ACCENT)
        bar_chart(ctx, width, height, [("x", 0), ("y", -1)], color=ACCENT, style="pixel")
        sparkline(ctx, width, height, [], ACCENT)
        sparkline(ctx, width, height, [None, 1, None, 1], ACCENT, "pixel")
        assert metric_card(ctx, width, height, [], t0=0, t1=1)["plot"]
        assert metric_card(ctx, width, height, [{"points": [(0, None), (1, None)]}], t0=0, t1=1)["plot"]
        assert metric_card(ctx, width, height, [{"points": [(0, 1)]}], t0=0, t1=1, cursor_x=-1)["plot"]
        assert metric_card(ctx, width, height, [{"points": [(0, 1), (1, 2)]}], t0=0, t1=1, cursor_x=45)["plot"]
        surface.flush()
        assert any(byte != 0 for byte in bytes(surface.get_data())), (width, height)
    print("kafka_charts.py selftest OK")


def main() -> None:
    parser = argparse.ArgumentParser(description="Xem trước và tự kiểm tra biểu đồ Kafka")
    parser.add_argument("--preview", type=Path, metavar="PNG")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        _selftest()
    if args.preview:
        _draw_preview(args.preview)


if __name__ == "__main__":
    main()
