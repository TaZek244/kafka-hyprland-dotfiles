# Thư mục mẫu bảng màu (`templates/`)

Mỗi file mẫu tại `templates/<đường dẫn>` sinh ra file cấu hình tương ứng tại `<đường dẫn>` trong thư mục gốc repo bằng lệnh:

```sh
hypr/scripts/palette.py build
```

Nguồn màu duy nhất nằm ở `hypr/palette.json`. **Chỉ sửa file mẫu trong `templates/`, đừng sửa trực tiếp file sinh ra** (mọi chỉnh sửa trên file đích sẽ bị ghi đè khi chạy lại `palette.py build`).

## Cú pháp chèn màu

Viết `{{vai_trò}}` hoặc nối các bộ lọc bằng dấu `|`:

```text
{{vai_trò|bộ_lọc_1|bộ_lọc_2}}
```

## Danh sách bộ lọc & định dạng

- `hex` (mặc định): `#rrggbb` (ví dụ `{{accent}}` → `#c94785`)
- `hexa`: `#rrggbbaa` (ví dụ `{{tooltip_bg|alpha:0.94|hexa}}`)
- `bare`: `rrggbb` không có dấu `#` (ví dụ `rgb({{text|bare}})`)
- `barea`: `rrggbbaa` không có dấu `#` (ví dụ `rgba({{accent|barea}})`)
- `rgba`: `rgba(r, g, b, a)` (ví dụ `{{accent|alpha:0.55|rgba}}`)
- `rgb`: `r, g, b`
- `alpha:<số>` (0..1, ví dụ `alpha:0.55`): ghi đè độ trong suốt trước khi xuất định dạng có kênh alpha (`hexa`, `barea`, `rgba`).
