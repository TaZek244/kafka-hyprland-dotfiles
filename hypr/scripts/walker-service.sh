#!/usr/bin/env bash
# walker-service.sh — chạy dịch vụ walker (trình mở app / túi đồ) KHÔNG qua bộ gõ.
#
# Lỗi 2026-12-08 ("tìm không ra app, chữ gõ lệch ô tìm"): fcitx5 + Unikey giữ chữ đang gõ ở dạng preedit
# (chưa commit) → GtkEntry của walker không đổi nội dung → elephant luôn nhận chuỗi rỗng (log: results=49 mỗi
# phím), chữ preedit vẽ lệch. Walker chỉ cần tìm tên app (không dấu) nên dùng bộ nhập đơn giản của GTK:
# app khác vẫn gõ tiếng Việt bình thường. Mọi chỗ khởi động walker phải gọi script này (hyprland.lua,
# ui-theme.sh, Kafka Studio).
export GTK_IM_MODULE=gtk-im-context-simple
exec walker --gapplication-service "$@"
