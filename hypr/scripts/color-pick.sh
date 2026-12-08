#!/usr/bin/env bash
# Cách dùng:
#   color-pick.sh [pick|--selftest]  (không đối số = pick)
#     Lấy màu một điểm trên màn hình Wayland, chép vào clipboard và lưu lịch sử.
#
#   Lệnh:
#     color-pick.sh              chọn màu (mặc định)
#     color-pick.sh pick         chọn màu
#     color-pick.sh --selftest   tự kiểm tra (không cần màn hình)
#
#   Có hyprpicker thì dùng `hyprpicker -f hex`. Không có thì chọn điểm bằng
#   slurp rồi lấy màu bằng grim. Màu được chép bằng wl-copy, hiện thông báo
#   và ghi vào ${XDG_STATE_HOME:-$HOME/.local/state}/kafka/colors.txt
#   (giữ 20 dòng cuối, không ghi nếu trùng dòng cuối).

set -u

usage() {
    sed -n '2,14p' "$0"
}

# Đọc PPM từ stdin, lấy 3 byte cuối (RGB) và in ra #rrggbb chữ thường.
ppm_to_hex() {
    local bytes r g b
    bytes=$(tail -c 3 | od -An -tu1)
    # od in ra dạng " 201  71 133"
    read -r r g b <<<"$bytes"
    printf '#%02x%02x%02x\n' "$r" "$g" "$b"
}

# Đổi "#rrggbb" thành "rgb(r, g, b)".
hex_to_rgb() {
    local hex=${1#\#} r g b
    r=$((16#${hex:0:2}))
    g=$((16#${hex:2:2}))
    b=$((16#${hex:4:2}))
    printf 'rgb(%d, %d, %d)\n' "$r" "$g" "$b"
}

# Ghi màu vào lịch sử (giữ 20 dòng cuối, bỏ qua nếu trùng dòng cuối).
append_history() {
    local color=$1 history last tmp
    history="${XDG_STATE_HOME:-$HOME/.local/state}/kafka/colors.txt"
    mkdir -p "$(dirname "$history")"
    last=""
    if [[ -r "$history" ]]; then
        last=$(tail -n 1 "$history")
    fi
    if [[ "$last" != "$color" ]]; then
        printf '%s\n' "$color" >>"$history"
        tmp=$(tail -n 20 "$history")
        printf '%s\n' "$tmp" >"$history"
    fi
}

# Chọn màu trên màn hình rồi chép, thông báo, lưu lịch sử.
do_pick() {
    local color rgb
    if command -v hyprpicker >/dev/null 2>&1; then
        color=$(hyprpicker -f hex 2>/dev/null | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]') || true
        # Rỗng = người dùng huỷ.
        [[ -z "$color" ]] && exit 0
        [[ "$color" != \#* ]] && color="#$color"
    else
        local pt
        # Esc → slurp thoát khác 0 → thoát im lặng.
        pt=$(slurp -p 2>/dev/null) || exit 0
        color=$(grim -g "$pt" -t ppm - | ppm_to_hex)
    fi

    rgb=$(hex_to_rgb "$color")
    printf '%s\n' "$color" | wl-copy
    notify-send -a Kafka -h string:x-dunst-stack-tag:kafka-colorpick \
        "Đã chép màu" "$color  ·  $rgb"

    append_history "$color"
    printf '%s\n' "$color"
}

selftest() {
    local pass=0 fail=0 tmpdir out i

    check() {
        local desc=$1 expect=$2 got=$3
        if [[ "$got" == "$expect" ]]; then
            echo "OK: $desc"
            pass=$((pass + 1))
        else
            echo "FAIL: $desc (mong '$expect', được '$got')"
            fail=$((fail + 1))
        fi
    }

    # ppm_to_hex: PPM 1x1 màu #c94785.
    out=$(printf 'P6\n1 1\n255\n\xc9\x47\x85' | ppm_to_hex)
    check "ppm_to_hex ra #c94785" "#c94785" "$out"

    # hex_to_rgb: đổi ngược lại.
    out=$(hex_to_rgb "#c94785")
    check "hex_to_rgb ra rgb(201, 71, 133)" "rgb(201, 71, 133)" "$out"

    # Lịch sử: cắt còn 20 dòng, đặt XDG_STATE_HOME tạm.
    tmpdir=$(mktemp -d)
    XDG_STATE_HOME="$tmpdir/state"
    export XDG_STATE_HOME
    for ((i = 1; i <= 25; i++)); do
        append_history "$(printf '#%06x' "$i")"
    done
    out=$(wc -l <"$tmpdir/state/kafka/colors.txt" | tr -d '[:space:]')
    check "lịch sử cắt còn 20 dòng" "20" "$out"
    out=$(tail -n 1 "$tmpdir/state/kafka/colors.txt")
    check "lịch sử giữ dòng cuối cùng" "#000019" "$out"
    out=$(head -n 1 "$tmpdir/state/kafka/colors.txt")
    check "lịch sử bỏ dòng cũ nhất" "#000006" "$out"

    # Không ghi trùng dòng cuối.
    append_history "#000019"
    out=$(wc -l <"$tmpdir/state/kafka/colors.txt" | tr -d '[:space:]')
    check "không ghi trùng dòng cuối" "20" "$out"

    rm -rf "$tmpdir"

    if ((fail > 0)); then
        echo "FAIL: $fail mục lỗi, $pass mục đạt"
        exit 1
    fi
    echo "OK: tất cả $pass mục đạt"
}

case "${1:-pick}" in
    pick)
        do_pick
        ;;
    --selftest)
        selftest
        ;;
    -h | --help)
        usage
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
