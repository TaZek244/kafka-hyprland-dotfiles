#!/usr/bin/env bash
# audio-mute.sh — tắt/bật tiếng loa, và khi BẬT thì áp lại cổng đang dùng.
#
# Lỗi gặp 2026-12-12 (codec Realtek ALC295): PipeWire báo loa không tắt tiếng
# nhưng công tắc phần cứng của chân loa vẫn tắt (Amp-Out 0x80 trong
# /proc/asound/card0/codec#0) → bấm "bật tiếng" không có tác dụng. Đặt lại
# cổng (set-sink-port) buộc PipeWire ghi lại bộ trộn ALSA, loa có tiếng lại.
#
# Dùng: audio-mute.sh [toggle|on|off|fix] [sink]
#   toggle (mặc định) đảo trạng thái · off = tắt tiếng · on = bật tiếng
#   fix = chỉ áp lại cổng (không đổi trạng thái)   · --selftest
# sink mặc định = loa mặc định.

set -u

active_port() { # $1 = tên sink → in cổng đang dùng
    pactl list sinks 2>/dev/null | parse_active_port "$1"
}

parse_active_port() { # stdin = `pactl list sinks`, $1 = tên sink
    awk -v want="$1" '
        /^[[:space:]]*Name:/ { cur = $2 }
        /^[[:space:]]*Active Port:/ && cur == want { print $3; exit }
    '
}

is_muted() { # $1 = sink
    pactl get-sink-mute "$1" 2>/dev/null | grep -q 'yes'
}

reapply() { # $1 = sink: áp lại cổng để PipeWire ghi lại công tắc ALSA
    local port
    port=$(active_port "$1")
    [ -n "$port" ] && pactl set-sink-port "$1" "$port" 2>/dev/null
    return 0
}

selftest() {
    local sample got
    sample=$'Sink #54\n\tName: a.hdmi\n\tActive Port: hdmi-output-0\nSink #55\n\tName: a.analog\n\tActive Port: analog-output-speaker\n'
    got=$(printf '%s' "$sample" | parse_active_port a.analog)
    [ "$got" = analog-output-speaker ] || {
        echo "FAIL: parse_active_port ra '$got'"
        return 1
    }
    got=$(printf '%s' "$sample" | parse_active_port none)
    [ -z "$got" ] || {
        echo "FAIL: sink không có mà vẫn ra '$got'"
        return 1
    }
    echo "audio-mute selftest OK"
}

cmd=${1:-toggle}
[ "$cmd" = --selftest ] && {
    selftest
    exit
}

sink=${2:-}
[ -z "$sink" ] || [ "$sink" = @DEFAULT_SINK@ ] && sink=$(pactl get-default-sink 2>/dev/null)
[ -n "$sink" ] || exit 1

case "$cmd" in
    off) pactl set-sink-mute "$sink" 1 ;;
    on)
        pactl set-sink-mute "$sink" 0
        reapply "$sink"
        ;;
    fix) reapply "$sink" ;;
    toggle)
        if is_muted "$sink"; then
            pactl set-sink-mute "$sink" 0
            reapply "$sink"
        else
            pactl set-sink-mute "$sink" 1
        fi
        ;;
    *)
        echo "Dùng: $0 [toggle|on|off|fix] [sink] | --selftest" >&2
        exit 2
        ;;
esac
