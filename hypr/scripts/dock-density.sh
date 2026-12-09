#!/usr/bin/env bash
# Co giãn thẻ app trên dock theo số cửa sổ đang mở, để dock KHÔNG BAO GIỜ dài quá
# màn hình (Waybar không cuộn được: quá nhiều app thì đáy dock chìm xuống dưới).
# Hyprland gọi script này mỗi khi mở/đóng cửa sổ (hl.on trong hyprland.lua).
# Nó ghi waybar/dock-density.css; Waybar tự nạp lại nhờ reload_style_on_change.
#
# DOCK 4 NGĂN (2026-11-22): mọi ngăn có SỐ Ô CỐ ĐỊNH → không cần co nữa.

css="$HOME/.config/waybar/dock-density.css"
new='/* Tự sinh bởi hypr/scripts/dock-density.sh — dock 4 ngăn số ô cố định: không co. */'
[[ -f "$css" && "$(<"$css")" == "$new" ]] && exit 0 # $(<) bỏ dấu xuống dòng cuối
printf '%s\n' "$new" >"$css"
