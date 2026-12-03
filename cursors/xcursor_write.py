#!/usr/bin/env python3
"""xcursor_write.py — ghi file con trỏ Xcursor từ PNG (thay cho xcursorgen, máy không có). Chỉ thư viện chuẩn.

API:  read_png(path) -> (w, h, rgba_bytes)
      write_xcursor(out, [{"size", "png", "xhot", "yhot", "delay"}, ...])  (nhiều cỡ + nhiều khung động)
      parse_xcursor(path) -> list dict (phục vụ kiểm tra)
CLI:  xcursor_write.py <out> <size>:<png>:<xhot>:<yhot>[:<delay>] ...
      xcursor_write.py --selftest
"""

import os
import struct
import sys
import tempfile
import zlib

IMAGE_TYPE = 0xFFFD0002   # XCURSOR_IMAGE
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _paeth(a, b, c):
    """Bộ dự đoán Paeth của PNG: chọn giá trị gần nhất với a + b - c."""
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else (b if pb <= pc else c)


def read_png(path):
    """Đọc PNG 8-bit RGBA (color type 6) hoặc RGB (2), không xen kẽ → (w, h, bytes RGBA).

    Tự giải nén IDAT bằng zlib rồi đảo 5 bộ lọc PNG: None, Sub, Up, Average, Paeth.
    Với PNG RGB (ctype 2) thì thêm kênh alpha = 255 cho mỗi pixel.
    """
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:8] != PNG_SIG:
        raise ValueError(f"{path}: không phải PNG (signature sai)")
    pos, idat, ctype = 8, b"", None
    while pos + 12 <= len(data):
        ln, typ = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + ln]
        if typ == b"IHDR":
            w, h, depth, ctype, _cmp, _flt, inter = struct.unpack(">IIBBBBB", body)
            if depth != 8 or ctype not in (2, 6) or inter:
                raise ValueError(f"{path}: chỉ hỗ trợ PNG 8-bit RGB/RGBA không xen kẽ")
        elif typ == b"IDAT":
            idat += body
        elif typ == b"IEND":
            break
        pos += 12 + ln
    if ctype is None:
        raise ValueError(f"{path}: thiếu chunk IHDR")
    bpp = 4 if ctype == 6 else 3
    stride = w * bpp
    raw = zlib.decompress(idat)
    out = bytearray()
    prev = bytearray(stride)
    i = 0
    for _y in range(h):
        ft = raw[i]
        if ft not in (0, 1, 2, 3, 4):
            raise ValueError(f"{path}: bộ lọc PNG không hợp lệ ({ft})")
        line = bytearray(raw[i + 1 : i + 1 + stride])
        i += 1 + stride
        if len(line) != stride:
            raise ValueError(f"{path}: dữ liệu IDAT bị thiếu")
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0   # pixel bên trái (đã phục hồi)
            b = prev[x]                             # pixel phía trên
            c = prev[x - bpp] if x >= bpp else 0    # pixel chéo trái trên
            if ft == 1:       # Sub
                line[x] = (line[x] + a) & 0xFF
            elif ft == 2:     # Up
                line[x] = (line[x] + b) & 0xFF
            elif ft == 3:     # Average
                line[x] = (line[x] + ((a + b) >> 1)) & 0xFF
            elif ft == 4:     # Paeth
                line[x] = (line[x] + _paeth(a, b, c)) & 0xFF
            # ft == 0 (None): giữ nguyên byte
        prev = line
        if bpp == 4:
            out += line
        else:  # RGB → RGBA
            for x in range(0, stride, 3):
                out += line[x : x + 3] + b"\xff"
    return w, h, bytes(out)


def _argb_premul(rgba):
    """Đổi RGBA thành dãy CARD32 little-endian ARGB, màu đã nhân alpha (làm tròn)."""
    px = []
    for k in range(0, len(rgba), 4):
        r, g, b, a = rgba[k : k + 4]
        px.append(
            (a << 24)
            | (((r * a + 127) // 255) << 16)
            | (((g * a + 127) // 255) << 8)
            | ((b * a + 127) // 255)
        )
    return struct.pack(f"<{len(px)}I", *px)


def write_xcursor(out_path, frames):
    """Ghi file Xcursor: nhiều nominal size, mỗi size có thể có nhiều khung động.

    frames: list dict {"size", "png", "xhot", "yhot", "delay"(ms)}.
    TOC sắp theo size tăng dần; sort ổn định nên giữ nguyên thứ tự khung cùng size.
    """
    imgs = []
    for frame in sorted(frames, key=lambda f: int(f["size"])):
        w, h, rgba = read_png(frame["png"])
        xh = max(0, min(int(frame["xhot"]), w - 1))
        yh = max(0, min(int(frame["yhot"]), h - 1))
        # Chunk image: 36 byte header gồm 9 CARD32, theo sau là w*h pixel ARGB.
        chunk = struct.pack(
            "<9I",
            36,
            IMAGE_TYPE,
            int(frame["size"]),
            1,
            w,
            h,
            xh,
            yh,
            int(frame.get("delay", 0)),
        ) + _argb_premul(rgba)
        imgs.append((int(frame["size"]), chunk))
    n = len(imgs)
    pos = 16 + 12 * n  # offset tuyệt đối của chunk đầu = header + bảng TOC
    head = struct.pack("<4sIII", b"Xcur", 16, 0x00010000, n)
    toc, body = b"", b""
    for size, chunk in imgs:
        toc += struct.pack("<III", IMAGE_TYPE, size, pos)
        body += chunk
        pos += len(chunk)
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(head + toc + body)
    os.replace(tmp, out_path)


def parse_xcursor(path):
    """Đọc lại file Xcursor thành list dict để phục vụ selftest/kiểm chứng."""
    with open(path, "rb") as fh:
        d = fh.read()
    magic, hs, ver, n = struct.unpack("<4sIII", d[:16])
    if magic != b"Xcur":
        raise ValueError("sai magic Xcur")
    res = []
    for k in range(n):
        typ, sub, pos = struct.unpack("<III", d[16 + 12 * k : 28 + 12 * k])
        hl, t, size, cv, w, h, xh, yh, delay = struct.unpack("<9I", d[pos : pos + 36])
        pix = struct.unpack(f"<{w * h}I", d[pos + 36 : pos + 36 + 4 * w * h])
        res.append(
            {
                "toc_type": typ,
                "toc_size": sub,
                "position": pos,
                "chunk_header_len": hl,
                "file_version": ver,
                "chunk_version": cv,
                "size": size,
                "w": w,
                "h": h,
                "xhot": xh,
                "yhot": yh,
                "delay": delay,
                "pixels": pix,
            }
        )
    return res


# ---------- tiện ích kiểm thử ----------
def _write_png(path, w, h, rgba, filt=0, ctype=6):
    """Ghi PNG tối giản cho selftest: RGBA (6) hoặc RGB (2), dùng 1 bộ lọc cho mọi hàng."""
    bpp = 4 if ctype == 6 else 3
    stride, raw, prev = w * bpp, b"", bytes(w * bpp)
    for y in range(h):
        line = rgba[y * w * 4 : (y + 1) * w * 4]
        if ctype == 2:  # bỏ alpha để tạo PNG RGB
            line = bytes(v for i, v in enumerate(line) if i % 4 != 3)
        enc = bytearray()
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b, c = prev[x], (prev[x - bpp] if x >= bpp else 0)
            pred = {0: 0, 1: a, 2: b, 3: (a + b) >> 1, 4: _paeth(a, b, c)}[filt]
            enc.append((line[x] - pred) & 0xFF)
        raw += bytes([filt]) + bytes(enc)
        prev = line

    def chunk(t, body):
        crc = zlib.crc32(t + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", crc)

    with open(path, "wb") as fh:
        fh.write(
            PNG_SIG
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"")
        )


def selftest():
    """Tự kiểm tra: 5 bộ lọc PNG, RGB→RGBA, Xcursor 2 cỡ / 3 khung, hotspot/delay/ARGB."""
    ok = True

    def check(name, cond):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + name)
        ok = ok and bool(cond)

    with tempfile.TemporaryDirectory() as t:
        px = bytes([255, 0, 0, 128, 0, 255, 0, 255, 10, 20, 30, 0, 200, 100, 50, 64])
        for f in (0, 1, 2, 3, 4):
            p = os.path.join(t, f"a{f}.png")
            _write_png(p, 2, 2, px, f)
            check(f"read_png bộ lọc {f}", read_png(p) == (2, 2, px))

        p_rgb = os.path.join(t, "rgb.png")
        _write_png(p_rgb, 2, 1, px[:8], 1, 2)
        check(
            "read_png RGB → alpha 255",
            read_png(p_rgb) == (2, 1, bytes([255, 0, 0, 255, 0, 255, 0, 255])),
        )

        big = bytes((x * 7 + y * 13 + c * 29) & 0xFF for y in range(5) for x in range(4) for c in range(4))
        p_big = os.path.join(t, "b.png")
        _write_png(p_big, 4, 5, big, 4)
        check("read_png Paeth 4x5", read_png(p_big) == (4, 5, big))

        out = os.path.join(t, "cur")
        write_xcursor(
            out,
            [
                {"size": 32, "png": p_big, "xhot": 9, "yhot": 1, "delay": 50},
                {"size": 24, "png": os.path.join(t, "a0.png"), "xhot": 1, "yhot": 1, "delay": 70},
                {"size": 24, "png": os.path.join(t, "a4.png"), "xhot": 0, "yhot": 0, "delay": 70},
            ],
        )
        raw = open(out, "rb").read()
        check(
            "magic / header / version / ntoc",
            raw[:4] == b"Xcur" and struct.unpack("<3I", raw[4:16]) == (16, 0x00010000, 3),
        )
        r = parse_xcursor(out)
        check(
            "sắp theo cỡ, giữ thứ tự khung",
            [x["size"] for x in r] == [24, 24, 32] and r[0]["xhot"] == 1 and r[1]["xhot"] == 0,
        )
        check("toc type/subtype = image & size", all(x["toc_type"] == IMAGE_TYPE and x["toc_size"] == x["size"] for x in r))
        check("chunk header 36 / version 1", all(x["chunk_header_len"] == 36 and x["chunk_version"] == 1 for x in r))
        check("kích thước ảnh", [(x["w"], x["h"]) for x in r] == [(2, 2), (2, 2), (4, 5)])
        check("kẹp hotspot", r[2]["xhot"] == 3 and r[2]["yhot"] == 1)
        check("delay", r[0]["delay"] == 70 and r[2]["delay"] == 50)
        check("premultiplied (255,0,0,128) → 0x80800000", r[0]["pixels"][0] == 0x80800000)
        check("alpha 0 → 0", r[0]["pixels"][2] == 0)
    return 0 if ok else 1


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if len(argv) < 2:
        print(
            "Lỗi: thiếu đối số.\n"
            "Dùng: xcursor_write.py <out> <size>:<png>:<xhot>:<yhot>[:<delay>] ...\n"
            "      xcursor_write.py --selftest",
            file=sys.stderr,
        )
        return 2
    frames = []
    for spec in argv[1:]:
        parts = spec.split(":")
        if len(parts) not in (4, 5):
            print(f"Lỗi: sai cú pháp '{spec}' (cần size:png:xhot:yhot[:delay])", file=sys.stderr)
            return 2
        try:
            size, xhot, yhot = int(parts[0]), int(parts[2]), int(parts[3])
            delay = int(parts[4]) if len(parts) == 5 else 0
        except ValueError as exc:
            print(f"Lỗi: số không hợp lệ trong '{spec}': {exc}", file=sys.stderr)
            return 2
        if not os.path.isfile(parts[1]):
            print(f"Lỗi: không tìm thấy PNG '{parts[1]}'", file=sys.stderr)
            return 2
        frames.append({"size": size, "png": parts[1], "xhot": xhot, "yhot": yhot, "delay": delay})
    write_xcursor(argv[0], frames)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
