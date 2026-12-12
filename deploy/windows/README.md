# Demo QR trên Windows: clone trước, chép model, rồi cài

Quy trình này chạy API, Streamlit và trang quét điện thoại với model v1.0.0. Khách demo chỉ truy cập trang quét qua HTTPS có mật khẩu. Streamlit, API quản trị và SQLite ở máy chủ. Cần một gói model do chủ dự án chuyển **riêng**; repo không có trọng số hay liên kết tải công khai.

## Chạy tất cả bằng một lệnh

Sau khi clone và đặt đúng **một** ZIP ở gốc như mục 2, mở Windows Terminal tương tác tại đó:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\run-demo.ps1
```

Lần đầu, lệnh dùng WinGet để cài công cụ còn thiếu, xác minh ZIP, cài venv và chạy bộ test. Chủ máy nhập mật khẩu cho `qr-admin` (từ 12 ký tự) và mật khẩu riêng cho tài khoản xem `demo` (16–64 ký tự ASCII không khoảng trắng). Các lần sau chạy lại **cùng lệnh, cùng checkout, cùng thư mục trạng thái**: giữ DB/lịch sử, nhập mật khẩu quản trị cũ và chọn mật khẩu xem cho phiên mới. Giữ ZIP ở gốc để kiểm lại model và fixtures. Nếu chuyển sang commit mới, dùng một `QR_DEMO_BASE` mới ngoài Git; không ghi đè DB cũ. Nếu WinGet không có hoặc bị chính sách chặn, cài phần mềm bằng nguồn chính thức ở mục 1 rồi chạy lại.

Lệnh tự kiểm sáu ảnh qua API/mobile, chạy gateway có mật khẩu, kiểm đúng listener loopback, mở tunnel và kiểm sáu ảnh qua HTTPS. Chỉ sau `PUBLIC_PASS` mới in `Phone (HTTPS)` để giao cho điện thoại. Dùng **Q** hoặc **Ctrl+C** trong cùng cửa sổ để đóng tunnel, gateway và ba dịch vụ. Nếu một bước lỗi thì các dịch vụ do lần chạy này mở sẽ được dừng. Bằng chứng máy nằm ngoài Git ở `state\install.json` và `state\{local,gateway,public}-*.json`; kiểm Wi-Fi/4G/camera thật theo mục 4. Chạy cùng lệnh với `-LocalOnly` để thử toàn bộ phần cục bộ, bao gồm cổng có mật khẩu, khi không muốn kết nối Cloudflare. Các lệnh riêng bên dưới dùng khi cần chẩn đoán; không chạy song song với lệnh tổng.

Nếu máy đã có Git, Python 3.11 x64, Caddy và cloudflared nhưng không tải được từ
GitHub/PyPI, có thể clone từ Git bundle và đặt `$env:QR_DEMO_WHEELHOUSE` trỏ tới
thư mục chứa các tệp `.whl` khớp `requirements-dev-win311.txt`. Chạy
`.\run-demo.ps1 -LocalOnly` để cài bằng các tệp đó và diễn tập trên máy; pip
vẫn kiểm hash. Muốn có link điện thoại qua Internet, máy chạy tunnel vẫn cần
được phép kết nối ra Cloudflare.

## 1. Cài phần mềm và clone

Dùng Windows 10/11 x64 còn được cập nhật, PowerShell 5.1+, SSD cục bộ với ít nhất 4 GiB trống ở nơi cài và chỗ trống cho TEMP/pip. Nên có 8 GiB RAM. Cần quyền cài phần mềm, DNS và HTTPS tới GitHub, PyPI/CDN, nguồn WinGet và Cloudflare. Tunnel cần kết nối **ra** Cloudflare trên cổng 7844 (QUIC/UDP hoặc HTTP2/TCP); điện thoại cần HTTPS/443. Không cần GPU, Docker, Node, máy chủ DB, IP tĩnh hoặc mở cổng router.

Kiểm `winget --version`. Nếu thiếu, cài **App Installer** của Microsoft rồi mở terminal mới. Chạy từng lệnh dưới cho phần mềm còn thiếu; nếu WinGet báo đã có, kiểm executable thực tế. Nếu mã thoát khác 0, xử lý lỗi cài/UAC trước khi tiếp tục. Nếu chính sách máy không cho dùng WinGet, dùng bộ cài x64 của [Git](https://gitforwindows.org/), [Python](https://www.python.org/downloads/windows/), [Caddy](https://caddyserver.com/docs/install) và [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/). Python phải có launcher `py`.

```powershell
winget install -e --id Git.Git --source winget --architecture x64
winget install -e --id Python.Python.3.11 --source winget --architecture x64
winget install -e --id CaddyServer.Caddy --source winget --architecture x64
winget install -e --id Cloudflare.cloudflared --source winget --architecture x64
```

Mở PowerShell mới (sau khi cài có thể dùng tài khoản thường). Kiểm `git --version`, `py -3.11 --version`, `caddy version`, `cloudflared --version`. Chọn thư mục cha ngắn trên ổ cục bộ. Nếu đã có đúng clone, dùng nó thay vì clone đè; không reset thư mục có công việc dở.

```powershell
git clone https://github.com/tunguyen-195/QUISHINGDetect.git QUISHINGDetect
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location -LiteralPath .\QUISHINGDetect
git rev-parse HEAD
```

## 2. Đặt một ZIP ngay tại gốc clone

```text
QUISHINGDetect/
  README.md
  .git/
  deploy/windows/install.py
  quishing-scanner-model-1.0.0-private.zip   <-- chủ máy chép vào đây
```

Không giải nén ZIP vào checkout. Tên phải giữ nguyên. Mặc định dùng hàng đầu; nếu đã nhận một trong hai gói bao bên dưới thì **chỉ cần gói đó**. Trình cài tự tìm ZIP cạnh README, đối chiếu SHA-256 từng lớp và chỉ lấy ba file model cùng sáu ảnh kiểm thử; không chạy script từ ZIP.

| Gói riêng chấp nhận | SHA-256 |
|---|---|
| `quishing-scanner-model-1.0.0-private.zip` | `fd11e72d8fcbfa569c64236896bb5838cc90d9350b9d92484d82125e60585436` |
| `QUISHINGDetect-model-handoff-private-1.0.0.zip` | `f73c60d48f3b9a58eb08fc9a7e144fe01cd7ca4dd8679d1de6290ebf13f4998b` |
| `QUISHINGDetect-demo-Windows-private.zip` | `0c04d6bf9468be2224a2c1d1e2f7c1e3b14b58fc659574759154aeeef79b1cc2` |

So sánh SHA với thông tin do chủ dự án cung cấp. Nếu thiếu ZIP, có hai bản được hỗ trợ cùng lúc, hoặc hash sai, dừng và lấy lại đúng gói. Không tự chọn model thay thế. Ví dụ cho gói chính:

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\quishing-scanner-model-1.0.0-private.zip
git check-ignore -- quishing-scanner-model-1.0.0-private.zip
git status --porcelain --untracked-files=all
py -3.11 -I deploy/windows/install.py
if ($LASTEXITCODE) { throw 'Install failed' }
```

Git phải báo ZIP được ignore, status rỗng. Installer dùng **chính clone đang mở**. Venv, model, fixtures, DB và biên bản nằm ở `%LOCALAPPDATA%\QUISHINGDetect\windows-demo` (bên ngoài Git). Nếu cần nơi khác, trước khi cài đặt `$env:QR_DEMO_BASE` đến một thư mục **mới** trên SSD ngoài Git, dùng cùng giá trị trong tất cả terminal. Đích có sẵn sẽ không bị ghi đè. Nếu đã cài thành công thì dùng lại trạng thái cũ; nếu cài dở, giữ thư mục cũ để chẩn đoán và chọn đích mới.

Trình cài dùng CPython 3.11 x64, lock Windows, wheel có hash cho FastAPI/Uvicorn, Streamlit, ZXing-C++, Pillow, SciPy, scikit-learn, XGBoost và các thư viện còn lại; SQLite có sẵn trong Python. Cần thấy `pip check` sạch, **29 test pass** (26 kiểm thử scanner và 3 kiểm thử điều phối Windows) của bản này và `LOCAL_INSTALL_PASS`. Nếu thiếu wheel: kiểm đúng Python/kiến trúc/PyPI, không bỏ kiểm hash. Nếu lỗi thiếu DLL MSVC, kiểm [Microsoft VC++ Redistributable x64](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist). Không cài wheel hoặc DLL từ liên kết lạ.

## 3. Chạy và kiểm tại laptop

Ở **mỗi terminal**, mở tại gốc clone. Các bước cần mật khẩu phải chạy tương tác. Dùng cùng đường dẫn trạng thái và cùng bộ cổng. Mặc định: API 8000, Streamlit 8501, mobile 8028, Caddy 8787. Nếu bận, đặt các biến `QR_API_PORT`, `QR_DESKTOP_PORT`, `QR_MOBILE_PORT`, `QR_GATE_PORT` thành bốn số khác nhau trong từng terminal trước khi chạy; không dừng tiến trình lạ.

| Nơi chạy | Lệnh từ gốc clone | Kết quả |
|---|---|---|
| A, chỉ lần đầu | `powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\windows\station.ps1 Bootstrap` | Chủ máy nhập mật khẩu riêng ≥12 ký tự cho `qr-admin`; DB đã có thì không bootstrap lại. |
| A | `powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\windows\station.ps1 Run` | Giữ cửa sổ đang chạy cả ba dịch vụ. |
| B | `powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\windows\station.ps1 Local` | Nhập tài khoản cục bộ. `LOCAL_PASS`: API và mobile có đúng model, sáu fixture khớp ở hai endpoint, lịch sử và đăng xuất hoạt động. |
| Trình duyệt laptop | Mở `http://127.0.0.1:8501` | Đăng nhập, upload `state\fixtures\01-url.png` từ thư mục trạng thái, chọn **Đọc ảnh**: điểm 0.156, dưới ngưỡng 0.559. Xem lịch sử, đăng xuất. |

Trước khi mở Internet, Ctrl+C ở A rồi chạy lại **Run** và **Local** với cùng DB. So `history_before_id` của lần hai với `history_after_id` lần đầu: không giảm. Hai URL `/health` trên API và mobile phải cho `static_risk`, model `qr-url-component-mean-p2b-r1`, phiên bản `1.0.0`, ngưỡng `0.5594685201348838`. Hai ảnh đầu phải cùng điểm; ảnh 03–06 lần lượt là phi web, nhiều mã, không có mã và tên miền ngoài phạm vi, đều không có điểm. Không truy cập URL trong QR.

## 4. Mở điện thoại qua Internet và thu hồi

1. B chạy `powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\windows\station.ps1 Gateway`. Tạo mật khẩu khác cho người xem `demo` (ngẫu nhiên, 16–64 ký tự ASCII không khoảng trắng). Giữ terminal mở. Caddy nghe loopback, đặt đúng Host cho mobile; chỉ trang quét, JS/CSS, health và predict được đi qua.
2. C chạy `powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\windows\station.ps1 Tunnel`. Nó kiểm bốn listener loopback, đúng Caddy và `GATEWAY_PASS` trước khi tạo URL. Chờ connector báo kết nối; URL HTTPS tạm thay đổi mỗi phiên. Không trỏ tunnel trực tiếp vào 8028, 8000 hay 8501. Không đổi cấu hình tunnel sẵn có; dùng tài khoản Windows sạch nếu xung đột.
3. D chạy `powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\windows\station.ps1 Public -PublicUrl 'https://ten-thuc.trycloudflare.com'`, thay bằng **đúng hostname từ terminal C**. `PUBLIC_PASS` đòi hỏi: chưa đăng nhập trả 401, đúng mật khẩu xem được mobile và quét đủ sáu ảnh, đường quản trị/lịch sử trả 404. Nếu sai, dừng C ngay, kiểm local rồi gateway trước khi thử lại. Không tắt kiểm TLS. [Quick Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/) là dịch vụ tạm không bảo đảm uptime; ảnh đi qua Cloudflare nên chỉ dùng QR demo không nhạy cảm.
4. Gửi URL và thông tin truy cập qua kênh riêng. Trên điện thoại thật dùng Safari/Chrome, mở URL HTTPS qua Wi-Fi, đăng nhập và upload ảnh 01. **Tắt Wi-Fi**, mở lại trên 4G/5G hoặc mạng ngoài độc lập; thử upload, cấp quyền camera và chụp cùng QR trên laptop/giấy. Đối chiếu điểm 0.156. Không dùng địa chỉ localhost/IP laptop cho camera điện thoại. Nếu chưa có điện thoại/người thử, ghi `NOT_RUN`; chưa nghiệm thu toàn bộ.
5. Cuối buổi, Ctrl+C **Tunnel → Gateway → Run** trong đúng terminal; thử tải mới URL cũ từ mạng ngoài để xác nhận không còn trả trang scanner. Từ gốc clone chạy `powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\windows\station.ps1 Listeners`: không còn listener của phiên. Lần sau chạy Run → Local → Gateway → Tunnel → Public; không tạo lại DB. Nếu diễn tập trước buổi demo, mở phiên mới, kiểm lại URL mới rồi để chạy đến khi kết thúc buổi.
6. Ghi kết quả riêng ở `state\handoff-result.md`: Git SHA, hash ZIP, phiên bản công cụ, test, hai lần restart/check, điểm, bằng chứng HTTPS/Wi-Fi/4G/camera, trạng thái sau thu hồi và cách chạy lại. `PASS` khi mọi bước đã thử thành công; thiếu thiết bị ghi `PARTIAL`, có lỗi chặn ghi `BLOCKED`. Đối chiếu các file `state\install.json` và `state\{local,gateway,public}-*.json`. Không ghi mật khẩu, token hay chia sẻ link tạm công khai; kiểm `git status --porcelain --untracked-files=all` rỗng. Không stage hoặc push ZIP, model, DB hay kết quả demo.

**Dùng nhiều điện thoại:** dùng chung đúng link `Phone (HTTPS)` của phiên đang chạy.
Mỗi máy tự đăng nhập bằng tài khoản `demo` và mật khẩu của phiên; không cần đăng xuất
máy thứ nhất. Nếu máy thứ hai chỉ hiện trang trắng khi mở link trong ứng dụng nhắn tin,
sao chép nguyên URL, mở Safari hoặc Chrome từ màn hình chính rồi dán vào thanh địa chỉ.
Nếu vẫn lỗi, so sánh trên hai máy cùng thời điểm: hộp đăng nhập/401 là đã đến cổng xác thực;
lỗi DNS hoặc lỗi Cloudflare cần kiểm URL, mạng và connector trên laptop.
Trang hướng dẫn 401 chỉ hiển thị nếu trình duyệt cho phép hiển thị nội dung phản hồi đó.

Nếu launcher báo **HTTP 429 khi tạo Quick Tunnel**, Cloudflare chưa cấp URL mới.
Giữ phiên đang hoạt động nếu có; chờ rồi mới thử tạo phiên khác. Không cần tạo
một tunnel cho mỗi người xem. Nếu DNS báo `NXDOMAIN` với link cũ, kiểm tra
dòng `Phone (HTTPS)` của phiên hiện tại trước khi đổi mạng hay mật khẩu.
