#!/usr/bin/env bash
# lock.sh — khoá màn hình bằng hyprlock theo giao diện đang dùng (hypr/scripts/ui-theme.sh):
#   pixel → hypr/hyprlock-pixel.conf ; còn lại (hoặc thiếu file) → hyprlock.conf mặc định.
# Đã có hyprlock chạy thì thôi. Mọi chỗ khoá (Super + Escape, hypridle, menu nguồn, hộp chức năng) gọi script này.
# `lock.sh config` in đường dẫn file cấu hình sẽ dùng (để thử).
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/kafka/ui-theme"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIXEL_CONF="$HERE/hyprlock-pixel.conf"

conf=""
if [ "$(cat "$STATE" 2>/dev/null)" = "pixel" ] && [ -r "$PIXEL_CONF" ]; then
    conf="$PIXEL_CONF"
fi

if [ "${1:-}" = "config" ]; then
    echo "${conf:-$HERE/hyprlock.conf}"
    exit 0
fi

pidof hyprlock >/dev/null && exit 0

# Hook người dùng (hypr/hooks.json): session_locked trước khi khoá, session_unlocked khi hyprlock thoát (= mở khoá).
# Vì cần chạy SAU hyprlock nên không `exec` nữa; hook chạy tách rời, lỗi bỏ qua.
fire_hook() {
    [ -f "$HERE/scripts/kafka-hook.py" ] && python3 "$HERE/scripts/kafka-hook.py" fire "$1" >/dev/null 2>&1
    return 0
}
fire_hook session_locked
if [ -n "$conf" ]; then
    hyprlock -c "$conf"
else
    hyprlock
fi
rc=$?
fire_hook session_unlocked
exit "$rc"
