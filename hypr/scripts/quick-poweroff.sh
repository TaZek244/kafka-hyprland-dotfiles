#!/usr/bin/env bash
# Tắt máy nhanh (Super + Shift + M): bấm 1 lần chỉ báo, bấm lại trong 3 giây mới tắt
# — không qua menu nhưng vẫn chống lỡ tay. Menu nguồn đầy đủ: Super + M (powermenu.sh).
WINDOW=3
stamp="${XDG_RUNTIME_DIR:-/tmp}/kafka-quick-poweroff"
now=$(date +%s)

if [[ -f "$stamp" ]] && ((now - $(cat "$stamp" 2>/dev/null || echo 0) <= WINDOW)); then
    rm -f "$stamp"
    notify-send -u critical -a "Kafka · Nguồn" -h string:x-dunst-stack-tag:quick-poweroff \
        "󰐥  Đang tắt máy…"
    systemctl poweroff
    exit 0
fi

echo "$now" >"$stamp"
notify-send -u critical -t $((WINDOW * 1000)) -a "Kafka · Nguồn" -h string:x-dunst-stack-tag:quick-poweroff \
    "󰐥  Tắt máy?" "Bấm Super + Shift + M lần nữa trong ${WINDOW} giây để tắt máy."
