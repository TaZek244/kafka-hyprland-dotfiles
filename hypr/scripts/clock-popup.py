#!/usr/bin/env python3
"""clock-popup.py — tên cũ của popup lịch; giờ lịch là tab "Lịch" của Kafka Hub (hub_calendar.py).

Giữ file này để lệnh/phím tắt cũ vẫn chạy: `clock-popup.py` = `control-popup.py calendar`
(chưa mở thì mở tab Lịch, đang mở tab Lịch thì đóng, đang mở tab khác thì chuyển sang Lịch).
"""

import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))

if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(
            os.spawnv(os.P_WAIT, sys.executable, [sys.executable, os.path.join(HERE, "hub_calendar.py"), "--selftest"])
        )
    os.execv(sys.executable, [sys.executable, os.path.join(HERE, "control-popup.py"), "calendar"])
