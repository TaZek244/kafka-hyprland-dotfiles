#!/usr/bin/env bash
# Cách dùng:
#   nightlight.sh on [K]|off|toggle|status [--text]|restore|--selftest
#     Bật/tắt lọc ánh sáng xanh (ban đêm) bằng hyprsunset.
#
#   Lệnh:
#     nightlight.sh on [K]         bật (nhiệt độ K, mặc định 4000, 1000..6500)
#     nightlight.sh off            tắt
#     nightlight.sh toggle         đảo trạng thái
#     nightlight.sh status         in JSON trạng thái
#     nightlight.sh status --text  in "on 4000K" hoặc "off"
#     nightlight.sh restore        khôi phục khi đăng nhập (im lặng nếu thiếu gói)
#     nightlight.sh --selftest     tự kiểm tra bằng lệnh giả
#
#   Trạng thái lưu ở ${XDG_STATE_HOME:-$HOME/.local/state}/kafka/nightlight
#   (2 dòng: on|off và nhiệt độ K).

set -u

SCRIPT="$0"
DEFAULT_TEMP=4000

usage() {
    sed -n '2,15p' "$0"
}

refresh_state_paths() {
    STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/kafka"
    STATE_FILE="$STATE_DIR/nightlight"
}

refresh_state_paths

# Đọc trạng thái hiện tại vào CUR_MODE và CUR_TEMP.
load_state() {
    CUR_MODE="off"
    CUR_TEMP="$DEFAULT_TEMP"
    if [[ -r "$STATE_FILE" ]]; then
        local m t
        m=$(sed -n '1p' "$STATE_FILE" | tr -d '[:space:]')
        t=$(sed -n '2p' "$STATE_FILE" | tr -d '[:space:]')
        case "$m" in
            on | off)
                CUR_MODE="$m"
                ;;
        esac
        if [[ "$t" =~ ^[0-9]+$ ]]; then
            CUR_TEMP="$t"
        fi
    fi
}

# Kiểm tra nhiệt độ: chỉ nhận số nguyên 1000..6500.
validate_temp() {
    local t=$1
    if [[ ! "$t" =~ ^[0-9]+$ ]] || ((t < 1000 || t > 6500)); then
        echo "nightlight: nhiệt độ không hợp lệ: $t (cần số nguyên 1000..6500)" >&2
        exit 2
    fi
}

# Ghi trạng thái (mode temp) vào file.
write_state() {
    local mode=$1 temp=$2
    mkdir -p "$STATE_DIR"
    printf '%s\n%s\n' "$mode" "$temp" >"$STATE_FILE"
}

is_installed() {
    [[ ${KAFKA_NIGHTLIGHT_MISSING:-0} != 1 ]] && command -v hyprsunset >/dev/null 2>&1 # biến = giả lập thiếu gói (selftest)
}

is_running() {
    pgrep -x hyprsunset >/dev/null 2>&1
}

# Bật nightlight. $2=true thì im lặng khi thiếu gói (dùng cho restore).
do_on() {
    local temp=$1 silent_missing=${2:-false}
    validate_temp "$temp"

    if ! is_installed; then
        if [[ "$silent_missing" == "true" ]]; then
            exit 0
        fi
        notify-send "Chưa cài hyprsunset" "Arch: sudo pacman -S hyprsunset"
        exit 1
    fi

    if is_running; then
        # Đang chạy: thử đổi nhiệt độ qua hyprctl, lỗi thì khởi động lại.
        if ! hyprctl hyprsunset temperature "$temp" >/dev/null 2>&1; then
            pkill -x hyprsunset >/dev/null 2>&1 || true
            for _ in {1..10}; do
                pgrep -x hyprsunset >/dev/null 2>&1 || break
                sleep 0.1
            done
            setsid -f hyprsunset -t "$temp" >/dev/null 2>&1
        fi
    else
        setsid -f hyprsunset -t "$temp" >/dev/null 2>&1
    fi

    write_state "on" "$temp"
}

# Tắt nightlight (giữ nhiệt độ).
do_off() {
    load_state
    pkill -x hyprsunset >/dev/null 2>&1 || true
    write_state "off" "$CUR_TEMP"
}

# Đảo trạng thái theo trạng thái đã lưu.
do_toggle() {
    load_state
    case "$CUR_MODE" in
        on)
            do_off
            ;;
        off)
            do_on "$CUR_TEMP" "false"
            ;;
    esac
}

# Khôi phục khi đăng nhập: chỉ bật lại nếu trạng thái đã lưu là on.
do_restore() {
    load_state
    if [[ "$CUR_MODE" == "on" ]]; then
        do_on "$CUR_TEMP" "true"
    fi
}

# In trạng thái (json hoặc --text).
do_status() {
    local mode=${1:-json}
    load_state
    local installed=false running=false enabled=false
    is_installed && installed=true
    is_running && running=true
    [[ "$CUR_MODE" == "on" ]] && enabled=true

    case "$mode" in
        --text)
            if [[ "$CUR_MODE" == "on" ]]; then
                printf 'on %sK\n' "$CUR_TEMP"
            else
                printf 'off\n'
            fi
            ;;
        json)
            printf '{"enabled": %s, "temp": %s, "installed": %s, "running": %s}\n' \
                "$enabled" "$CUR_TEMP" "$installed" "$running"
            ;;
        *)
            echo "nightlight: tham số status không hợp lệ: $mode" >&2
            exit 2
            ;;
    esac
}

selftest() {
    local pass=0 fail=0 tmpdir bindir fakelog path_orig rc out
    tmpdir=$(mktemp -d)
    bindir="$tmpdir/bin"
    fakelog="$tmpdir/log"
    path_orig="$PATH"
    mkdir -p "$bindir"

    # Tạo lệnh giả (ghi lệnh nhận được ra file).
    cat >"$bindir/hyprsunset" <<'FAKE'
#!/usr/bin/env bash
echo "hyprsunset $*" >>"${FAKE_LOG:?}"
exit 0
FAKE
    cat >"$bindir/hyprctl" <<'FAKE'
#!/usr/bin/env bash
echo "hyprctl $*" >>"${FAKE_LOG:?}"
exit "${FAKE_HYPRCTL_RC:-0}"
FAKE
    cat >"$bindir/pgrep" <<'FAKE'
#!/usr/bin/env bash
echo "pgrep $*" >>"${FAKE_LOG:?}"
exit "${FAKE_PGREP_RC:-1}"
FAKE
    cat >"$bindir/pkill" <<'FAKE'
#!/usr/bin/env bash
echo "pkill $*" >>"${FAKE_LOG:?}"
exit 0
FAKE
    cat >"$bindir/notify-send" <<'FAKE'
#!/usr/bin/env bash
echo "notify-send $*" >>"${FAKE_LOG:?}"
exit 0
FAKE
    cat >"$bindir/setsid" <<'FAKE'
#!/usr/bin/env bash
echo "setsid $*" >>"${FAKE_LOG:?}"
exit 0
FAKE
    chmod +x "$bindir"/*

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

    check_contains() {
        local desc=$1 needle=$2 haystack=$3
        if grep -Fq -- "$needle" <<<"$haystack"; then
            echo "OK: $desc"
            pass=$((pass + 1))
        else
            echo "FAIL: $desc (không thấy '$needle')"
            fail=$((fail + 1))
        fi
    }

    run_nl() {
        PATH="$bindir:$path_orig" \
            XDG_STATE_HOME="$tmpdir/state" \
            FAKE_LOG="$fakelog" \
            FAKE_PGREP_RC="${FAKE_PGREP_RC:-1}" \
            FAKE_HYPRCTL_RC="${FAKE_HYPRCTL_RC:-0}" \
            bash "$SCRIPT" "$@"
    }

    reset_state() {
        rm -rf "$tmpdir/state"
        : >"$fakelog"
    }

    # on: chưa chạy → setsid khởi động, ghi trạng thái on + 4000.
    reset_state
    run_nl on >/dev/null 2>&1
    rc=$?
    check "on thoát 0" "0" "$rc"
    out=$(cat "$tmpdir/state/kafka/nightlight")
    check "on ghi trạng thái on+4000" $'on\n4000' "$out"
    out=$(cat "$fakelog")
    check_contains "on gọi setsid hyprsunset" "setsid -f hyprsunset -t 4000" "$out"

    # on với nhiệt độ chỉ định.
    reset_state
    run_nl on 3500 >/dev/null 2>&1
    rc=$?
    check "on 3500 thoát 0" "0" "$rc"
    out=$(sed -n '2p' "$tmpdir/state/kafka/nightlight" | tr -d '[:space:]')
    check "on ghi nhiệt độ 3500" "3500" "$out"

    # status JSON khi bật.
    reset_state
    run_nl on 4000 >/dev/null 2>&1
    out=$(FAKE_PGREP_RC=0 run_nl status)
    check "status JSON khi bật" \
        '{"enabled": true, "temp": 4000, "installed": true, "running": true}' "$out"

    # status --text khi bật.
    out=$(FAKE_PGREP_RC=0 run_nl status --text)
    check "status --text khi bật" "on 4000K" "$out"

    # off: pkill và ghi off (giữ K).
    reset_state
    run_nl on 4500 >/dev/null 2>&1
    : >"$fakelog"
    run_nl off >/dev/null 2>&1
    rc=$?
    check "off thoát 0" "0" "$rc"
    out=$(cat "$tmpdir/state/kafka/nightlight")
    check "off ghi off và giữ nhiệt độ" $'off\n4500' "$out"
    out=$(cat "$fakelog")
    check_contains "off gọi pkill" "pkill -x hyprsunset" "$out"

    # status --text khi tắt.
    out=$(run_nl status --text)
    check "status --text khi tắt" "off" "$out"

    # toggle: off -> on.
    reset_state
    run_nl off >/dev/null 2>&1
    run_nl toggle >/dev/null 2>&1
    out=$(sed -n '1p' "$tmpdir/state/kafka/nightlight" | tr -d '[:space:]')
    check "toggle từ off thành on" "on" "$out"

    # toggle: on -> off.
    run_nl toggle >/dev/null 2>&1
    out=$(sed -n '1p' "$tmpdir/state/kafka/nightlight" | tr -d '[:space:]')
    check "toggle từ on thành off" "off" "$out"

    # restore: trạng thái on thì bật lại.
    reset_state
    mkdir -p "$tmpdir/state/kafka"
    printf 'on\n5000\n' >"$tmpdir/state/kafka/nightlight"
    : >"$fakelog"
    run_nl restore >/dev/null 2>&1
    rc=$?
    check "restore (on) thoát 0" "0" "$rc"
    out=$(cat "$fakelog")
    check_contains "restore bật lại hyprsunset" "setsid -f hyprsunset -t 5000" "$out"

    # restore: trạng thái off thì không làm gì.
    reset_state
    mkdir -p "$tmpdir/state/kafka"
    printf 'off\n5000\n' >"$tmpdir/state/kafka/nightlight"
    : >"$fakelog"
    run_nl restore >/dev/null 2>&1
    rc=$?
    out=$(cat "$fakelog")
    check "restore (off) không gọi lệnh" "0" "$rc"
    check "restore (off) log rỗng" "" "$out"

    # Nhiệt độ sai bị từ chối (thoát 2, không ghi trạng thái).
    reset_state
    run_nl on 999 >/dev/null 2>&1
    rc=$?
    check "nhiệt độ 999 bị từ chối (rc=2)" "2" "$rc"
    check "nhiệt độ sai không ghi trạng thái" "false" \
        "$([[ -e "$tmpdir/state/kafka/nightlight" ]] && echo true || echo false)"

    reset_state
    run_nl on abc >/dev/null 2>&1
    rc=$?
    check "nhiệt độ abc bị từ chối (rc=2)" "2" "$rc"

    reset_state
    run_nl on 7000 >/dev/null 2>&1
    rc=$?
    check "nhiệt độ 7000 bị từ chối (rc=2)" "2" "$rc"

    # Thiếu gói: on thoát 1 và không ghi trạng thái.
    reset_state
    local nopkg="$tmpdir/nopkg"
    mkdir -p "$nopkg"
    cp "$bindir"/* "$nopkg"/
    rm -f "$nopkg/hyprsunset"
    KAFKA_NIGHTLIGHT_MISSING=1 PATH="$nopkg:$path_orig" XDG_STATE_HOME="$tmpdir/state" FAKE_LOG="$fakelog" \
        bash "$SCRIPT" on 4000 >/dev/null 2>&1
    rc=$?
    check "thiếu gói: on thoát 1" "1" "$rc"
    check "thiếu gói: không ghi trạng thái" "false" \
        "$([[ -e "$tmpdir/state/kafka/nightlight" ]] && echo true || echo false)"
    out=$(cat "$fakelog")
    check_contains "thiếu gói: có notify-send" "notify-send Chưa cài hyprsunset" "$out"

    # restore khi thiếu gói: im lặng thoát 0.
    reset_state
    mkdir -p "$tmpdir/state/kafka"
    printf 'on\n4000\n' >"$tmpdir/state/kafka/nightlight"
    : >"$fakelog"
    KAFKA_NIGHTLIGHT_MISSING=1 PATH="$nopkg:$path_orig" XDG_STATE_HOME="$tmpdir/state" FAKE_LOG="$fakelog" \
        bash "$SCRIPT" restore >/dev/null 2>&1
    rc=$?
    check "restore thiếu gói thoát 0" "0" "$rc"
    out=$(cat "$fakelog")
    check "restore thiếu gói im lặng (không notify)" "" "$out"

    rm -rf "$tmpdir"

    if ((fail > 0)); then
        echo "FAIL: $fail mục lỗi, $pass mục đạt"
        exit 1
    fi
    echo "OK: tất cả $pass mục đạt"
}

case "${1:-}" in
    on)
        load_state
        do_on "${2:-$CUR_TEMP}" "false"
        ;;
    off)
        do_off
        ;;
    toggle)
        do_toggle
        ;;
    status)
        do_status "${2:-json}"
        ;;
    restore)
        do_restore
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
