# Tham khảo: Luciole (noctalia-dev/luciole) quản lý repo thế nào

> Đọc ngày 2026-12-08 (README, CONTRIBUTING, SCOPE, PACKAGING, MAINTAINERS, VERSION, justfile, meson.build,
> .gitignore, docs/design/{README,architecture,configuration}.md, trang releases/tags). Chưa đọc: nội dung
> `.github/workflows/*`, `nix/`, `tests/`, `docs/user/*`. Luciole = trình quản lý file Wayland (C++23, OpenGL ES,
> không Qt/GTK), MIT, cùng họ với Noctalia shell và Umbriel. Bản ổn định đầu tiên v1.0.0 ngày 2026-12-03.

## 1. Cách Luciole giữ nội dung dùng lại được

| Vấn đề | Luciole làm gì |
|---|---|
| Code dùng chung giữa nhiều repo | `lib/` (UI, render, Wayland, core) là **bản CHÉP** từ noctalia-shell, không submodule, không subtree. Quy tắc: không sửa `lib/` tại chỗ; sửa ở repo gốc trước rồi chép lại bằng `tools/sync-lib.sh`, "để hai cây không lệch nhau". SCOPE.md ghi rõ "Changes to `lib/`" là việc ngoài phạm vi. |
| Ranh giới module | Mỗi thư mục `src/<x>` là một static library trong `meson.build`, khai báo được phụ thuộc vào gì (vd `model` không được dùng `lib/`). Build chặn được một phần; phần còn lại do review ("Meson cannot reject … review catches those"). |
| Tài liệu quyết định | `SCOPE.md` = cái gì trong / ngoài phạm vi, kèm 4 câu hỏi để quyết định, và "mở rộng phạm vi thì ghi lại ở đây". `docs/design/*.md` = hợp đồng kỹ thuật theo chủ đề (architecture, configuration, rendering-images, file-jobs), có mục "Recorded decisions". `docs/user/*` = hướng dẫn người dùng. |
| Đồng bộ tài liệu | Đổi hành vi → sửa hướng dẫn người dùng TRONG CÙNG thay đổi; đổi kiến trúc → sửa design note cùng lúc. Chú thích trong code không kể lịch sử ("git holds that"). |
| Cấu hình | Mặc định trong code → `~/.config/luciole/config.toml` (người dùng tự viết, GUI không bao giờ sửa) → `settings.toml` (GUI ghi đè). Trạng thái riêng ở `$XDG_STATE_HOME/luciole/state.toml`; cache dùng chung chuẩn freedesktop. Ghi đè giữ nguyên khoá lạ (cho phiên bản khác dùng); "Reset" chỉ xoá khoá đã biết. Gói cài KHÔNG được tạo sẵn dữ liệu người dùng. |
| Đổi tên cài đặt | Cố ý KHÔNG có migration/bí danh: mỗi tên chỉ một cách viết; schema version = 1, sai là báo lỗi. Nạp lại cấu hình lỗi thì giữ bản hợp lệ trước đó. |
| Phiên bản | File `VERSION` (meson đọc làm version). Release = tag git **có ký OpenPGP** của maintainer trong `MAINTAINERS.md`; workflow kiểm tag khớp `VERSION` trước khi phát hành. Bản build ghi `git describe --tags --dirty`. |
| Bản phát hành | `luciole-v<VERSION>.tar.gz` (+ `luciole-latest.tar.gz`) bỏ metadata git/nix. Gói tìm assets theo thứ tự: biến môi trường → cạnh binary → `<prefix>/share/luciole/assets`. |
| Kiểm tra | `justfile` gom mọi việc: configure/build/test/lint/format/format-check/lint-prose/i18n-check/role-alpha-check. Hook pre-commit bằng `lefthook.yml`. CI chạy test + lint trên Arch, thêm job Alpine (musl). |
| Quy ước commit | Conventional Commits `type(scope): tóm tắt`, mỗi PR một thay đổi. |
| .gitignore | Rất ngắn: chỉ build-*, cache, IDE, `result*`, `compile_commands.json`. Mọi file nguồn đều được theo dõi. |

## 2. Đối chiếu với repo Kafka này

| Luciole | Repo này hiện tại | Nên làm |
|---|---|---|
| Commit + tag theo từng mốc | Rất nhiều thay đổi CHƯA commit (hub, bảng màu, hook, Studio, widget…) | **Rủi ro lớn nhất**: chưa commit = chưa được giữ. Commit theo từng chủ đề, gắn tag mốc (`v0.x`) |
| `VERSION` + tag | Không có | Thêm `VERSION`, tag mỗi lần ổn định; `install.sh --version` đọc file đó |
| `SCOPE.md` | Phạm vi nằm rải trong CLAUDE.md | Tách `SCOPE.md`: giữ gì (Hyprland + Kafka, Arch + Ubuntu), không làm gì (GNOME, Quickshell, viết lại bằng C++…) |
| `docs/design/<chủ đề>.md` | Một `CLAUDE.md` rất dài, chứa mọi thứ | Tách theo chủ đề: `docs/design/{waybar,hub,studio,palette,walker,greetd,cursors}.md`; CLAUDE.md chỉ còn lệnh nhanh + mục lục. Nội dung vẫn còn nhưng dễ tìm |
| `lib/` chép + `sync-lib.sh` | Module dùng chung (`hub_ui`, `kafka_theme`, `kafka_conf`, `palette`, `kafka_charts`, `pixelfont`) nằm lẫn với script; `grub-theme-3os` đọc font/ảnh của repo này | Gom module chung vào `hypr/scripts/lib/` (hoặc gói `kafka/`). Repo anh em chép bằng script `tools/sync-lib.sh`, không submodule |
| config / settings / state tách bạch | Đã có: file trong repo = mặc định, `~/.local/state/kafka/overrides/` = bản GUI ghi (kafka_conf.py) | Thêm: ghi đè giữ khoá lạ; "Về mặc định" chỉ xoá khoá đã biết (hiện xoá cả file) |
| Không migration, sai thì báo | Nhiều file trạng thái tự đọc, sai thì về mặc định lặng lẽ | Giữ kiểu "sai thì về mặc định" cho widget (an toàn hơn cho desktop), nhưng ghi log |
| `justfile` + lefthook | Lệnh kiểm tra nằm rải trong CLAUDE.md; `install.sh --only check` chạy một phần | Thêm `justfile`/`Makefile`: `check` = ruff + shellcheck + shfmt + mọi `--selftest` + `Hyprland --verify-config`; hook pre-commit chạy `check` |
| Release tarball bỏ metadata | Ảnh bản quyền đã gitignore (đúng) | Nếu chia sẻ: tạo tarball từ `git archive` theo tag |

## 3. Thứ tự đề xuất (chưa làm, chờ người dùng chọn)
1. Commit phần đang dở theo chủ đề + tag `v0.1.0` (cần người dùng đồng ý).
2. `justfile` với `check` + hook pre-commit.
3. `VERSION` + `SCOPE.md`.
4. Tách CLAUDE.md thành `docs/design/*.md`.
5. Gom module Python dùng chung vào một thư mục + `tools/sync-lib.sh` cho repo anh em.
