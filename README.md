# Quishing QR Scanner

Ứng dụng đọc mã QR từ ảnh PNG, JPEG hoặc WebP và có thể chấm điểm nguy cơ
của URL ngay trên máy. Điểm chỉ dựa trên nội dung URL. Ứng dụng không mở
trang đích và điểm thấp không xác nhận liên kết an toàn.

Repo này chứa mã và kiểm thử. Bản clone mặc định đọc QR (`decode_only`)
và không cần tải model. Chấm điểm URL (`static_risk`) cần gói model cục bộ
tương thích được cung cấp riêng.

**Demo đầy đủ trên máy Windows mới:** [cài phần mềm, nhập model và mở giao diện điện thoại qua HTTPS](deploy/windows/README.md).
Clone repo trước, đặt ZIP model do chủ dự án cung cấp **ngay cạnh README này**,
rồi mở PowerShell ở gốc clone và chạy:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\run-demo.ps1
```

Lệnh này cài phần còn thiếu, nạp model và khởi động API, Streamlit cùng trang
mobile qua HTTPS có mật khẩu. URL điện thoại chỉ hiện sau khi kiểm tra thành công.
Giữ terminal mở; nhấn **Q** hoặc **Ctrl+C** để dừng. Thêm `-LocalOnly` nếu chỉ
muốn diễn tập tại laptop, không tạo URL Internet.

## Chạy cục bộ trên Windows

Dùng Git và Python 3.11 64-bit. Mở PowerShell:

```powershell
git clone https://github.com/tunguyen-195/QUISHINGDetect.git
Set-Location QUISHINGDetect
py -3.11 -m venv .venv
$python = ".venv/Scripts/python.exe"
& $python -m pip install --only-binary=:all: --require-hashes -r requirements-runtime-win311.txt
$env:QUISHING_MODE = "decode_only"
& $python scripts/manage.py run --profile preview
```

Mở <http://127.0.0.1:8028>. Chọn ảnh hoặc bấm **Bật camera**, sau đó bấm
**Chụp và đọc**. Trình duyệt cần quyền camera và một địa chỉ localhost hoặc
HTTPS phù hợp. Cổng chỉ lắng nghe trên máy chạy ứng dụng. Nhấn Ctrl+C để dừng.

Để chạy thêm API và giao diện Streamlit, dừng phiên preview trước rồi chạy:

```powershell
& $python scripts/manage.py bootstrap my-admin
& $python scripts/manage.py run --profile full
```

`bootstrap` yêu cầu nhập mật khẩu tối thiểu 12 ký tự và chỉ áp dụng cho cơ sở
dữ liệu chưa có tài khoản. Streamlit ở <http://127.0.0.1:8501>; API có đăng nhập
ở <http://127.0.0.1:8000>. Có thể đổi các cổng bằng `manage.py run --help`.

## Bật chấm điểm URL với model cục bộ

Để chạy cấu hình demo có chấm điểm, lấy gói
`quishing-scanner-model-1.0.0-private.zip` từ chủ dự án qua kênh riêng.
Nếu chưa có quyền truy cập gói, bản clone vẫn chạy ở `decode_only`.
So SHA-256 của ZIP với giá trị nhận từ chủ dự án trước khi giải nén.
Giải nén ngoài checkout, rồi trỏ `QUISHING_MODEL_DIR` trực tiếp tới thư mục
chứa `manifest.json`:

```powershell
$env:QUISHING_MODE = "static_risk"
$env:QUISHING_MODEL_DIR = "C:/path/to/private-model"
```

Nếu bỏ `QUISHING_MODEL_DIR`, ứng dụng tìm gói ở `models/scanner`. Chỉ nạp gói
từ nguồn bạn tin cậy: manifest chứa hash để phát hiện khác biệt của tệp,
không xác thực người phát hành. Gói tương thích có `manifest.json`,
`components.json` và `shape.ubj`. Nếu gói thiếu hoặc không hợp lệ, dịch vụ
ở chế độ `static_risk` không khởi động. Đặt lại `QUISHING_MODE=decode_only`
và khởi động lại để chỉ đọc QR. Với `--profile full`, kiểm `GET /health`
trên cả cổng API và mobile: `mode=static_risk`,
`model_id=qr-url-component-mean-p2b-r1`, `model_version=1.0.0` và
`threshold=0.5594685201348838` cho đúng cấu hình demo.

Model dùng trong bản demo nội bộ (`qr-url-component-mean-p2b-r1`) được huấn
luyện cho dự án từ [PhreshPhish v1.0.1](https://huggingface.co/datasets/phreshphish/phreshphish/tree/eca603e0ecd4f698f8d4d226c088659e72681239)
của [Thomas Dalton và cộng sự](https://arxiv.org/abs/2507.10854). Đó là nguồn
dữ liệu huấn luyện, không phải nơi tải trọng số. Repo không phân phối model
hoặc dữ liệu. Model demo chưa có xác nhận độc lập về chất lượng dự đoán.

## API và dữ liệu

| Luồng | Hợp đồng |
|---|---|
| Sẵn sàng | `GET /health` trả chế độ và mã, phiên bản, ngưỡng model đang dùng. |
| Upload | `POST /predict` nhận một trường multipart `file`, tối đa 5 MiB. |
| Đăng nhập | `POST /auth/login` nhận JSON `username`, `password`. API dùng `Authorization: Bearer <token>` cho quét, lịch sử và quản trị. |
| Lịch sử | `GET /history`: analyst thấy lượt quét của mình, admin thấy mọi lượt. Lịch sử của bản này gồm trạng thái, thời gian, chế độ và điểm nếu có; không lưu nội dung mã hay tên tệp. |

Trường `status` phân biệt không đọc được mã, nhiều mã, dữ liệu phi web, liên
kết ngoài phạm vi và liên kết chưa đánh giá. `risk_score` là `null` khi không
chấm điểm. API cũ trả xác suất và cho đổi ngưỡng theo request; các trường
`malicious_probability`, `decision_reliable`, `model_dir` và tham số ngưỡng
được bỏ khỏi hợp đồng này.

Preview không tạo cơ sở dữ liệu, không đăng nhập và không lưu lượt quét.
Chế độ full dùng SQLite tại `var/scanner.sqlite3`; đặt `QUISHING_DB_PATH`
nếu cần chuyển vị trí trên ổ đĩa cục bộ. SQLite dùng WAL để việc đọc phiên đăng
nhập ít phải đợi khi ghi lịch sử. Không đặt DB trên ổ mạng. Để sao lưu bằng cách
chép tệp, dừng ứng dụng và chờ SQLite ghi các thay đổi vào tệp chính; không xóa
tệp `-wal` hoặc `-shm` khi ứng dụng đang chạy. UI và API chỉ hiển thị lịch sử
quét trong 30 ngày.
Dùng cơ sở dữ liệu mới cho bản này. Nếu đường dẫn trỏ đến cơ sở dữ liệu của
phiên bản cũ, ứng dụng từ chối mở và giữ nguyên tệp. Đặt `QUISHING_DB_PATH` sang
đường dẫn mới, sau đó chạy `bootstrap` để tạo tài khoản quản trị.

## Kiểm thử

```powershell
& $python -m pip install --only-binary=:all: --require-hashes -r requirements-dev-win311.txt
& $python -m pip check
& $python -m pytest -q tests
```

Bộ giải mã dùng [ZXing-C++](https://github.com/zxing-cpp/zxing-cpp),
phân phối trên PyPI theo Apache License 2.0.
