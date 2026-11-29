# Thanh toán VietQR và SePay cho LUMIÈRE

Thay lựa chọn VNPAY Sandbox trong Checkout bằng VietQR, giữ COD và API VNPAY cũ. Backend tạo phiên thanh toán cùng transaction đặt hàng; chỉ webhook SePay đã xác thực mới được ghi nhận tiền. Đơn mới dùng mã `LMYYMMDDXXXX`, ví dụ `LM2611290001`; mã và khóa dữ liệu cũ được giữ nguyên. Bản nâng cấp chưa được kích hoạt trên hệ thống đang chạy: cần cấu hình tài khoản, API Key, migration và webhook công khai trước khi dùng tiền thật.

## Cấu trúc và nghiệp vụ đã kiểm tra

- Nhánh `update-frontend-v2`; Git sạch trước khi sửa.
- Frontend HTML và JavaScript thuần: Checkout, chi tiết đơn, API helper và CSS có sẵn. Trang VietQR dùng lại CSS, header, footer và thương hiệu hiện tại.
- Business API FastAPI; PostgreSQL, SQLAlchemy và Alembic. Router không có tiền tố `/api`; reverse proxy loại tiền tố này khi chuyển tiếp.
- `orders`: trạng thái xử lý `pending/confirmed/packing/shipping/delivered/cancelled`; trạng thái thanh toán `unpaid/paid/refunded`. Không thêm enum trạng thái mới.
- `payment_transactions`: trạng thái `pending/succeeded/failed`, `review_required`, `verified_at`, `expires_at`, reference duy nhất và ràng buộc duy nhất giao dịch theo provider.
- Giá, số lượng, coupon và shipping đều tính bằng service Checkout hiện có. Tồn kho trừ một lần khi đặt hàng; webhook chỉ cập nhật thanh toán. Khôi phục kho và hoàn lượt coupon vẫn qua service hủy đơn hiện có.
- COD chỉ được xác nhận sau khi giao và có chứng từ thu tiền. VNPAY Return chỉ đọc; IPN cũ vẫn xác thực và cập nhật giao dịch cũ.
- Dashboard hiện có phân loại giao dịch thành công theo provider, số tiền và `verified_at`; SePay dùng cùng cơ chế, không sửa Dashboard.
- Các mã đơn cũ `LM` + UUID dài 34 ký tự được giữ nguyên; chỉ đơn tạo sau nâng cấp mới dùng `LMYYMMDDXXXX`. Mã thanh toán SePay riêng vẫn có dạng `LM<order_id dạng hex>X<12 ký tự hex>`, tối đa 23 ký tự với giới hạn ID hiện tại. Nội dung đầy đủ `SEVQR <reference>` tối đa 29 ký tự; không phụ thuộc mã hiển thị cũ/mới.

## Các tệp thay đổi và lý do

Tệp mới:

| Tệp | Mục đích |
| --- | --- |
| `backend/app/services/sepay.py` | Cấu hình, phiên VietQR, kiểm tra chủ sở hữu, QR động, hủy/thử lại và đối soát webhook |
| `backend/app/services/order_codes.py` | Cấp mã `LMYYMMDDXXXX` theo ngày Việt Nam bằng upsert nguyên tử |
| `backend/app/models/sepay_webhook.py` | Nhật ký giao dịch ngân hàng đã xác thực, kể cả khoản không khớp đơn |
| `backend/alembic/versions/20261129_0011_sepay.py` | Migration bổ sung, không xóa dữ liệu |
| `backend/alembic/versions/20261129_0012_order_codes.py` | Thêm bộ đếm mã đơn theo ngày, không sửa đơn cũ |
| `backend/tests/test_sepay_api.py` | Kiểm thử API và các trường hợp bất thường bằng dữ liệu giả lập |
| `backend/tests/test_order_codes.py` | Kiểm thử định dạng, đổi ngày, giới hạn, rollback và bảo toàn mã/khóa cũ |
| `frontend/pages/payment.html` | Trang thanh toán trong website |
| `frontend/assets/js/sepay-payment.js` | Hiển thị QR, sao chép, đếm ngược, polling, hủy và thử lại |
| `compose.sepay.yaml` | Truyền cấu hình SePay vào riêng Business API |
| `scripts/test_sepay_browser.py` | Kiểm thử Chrome với API giả lập, desktop/mobile và Checkout COD/VietQR |
| `scripts/test_sepay_postgres.py` | Kiểm tra migration và tranh chấp webhook trên PostgreSQL tạm biệt lập |
| `docs/32-sepay-vietqr.md` | Báo cáo và hướng dẫn cấu hình này |

Tệp sửa:

| Tệp | Mục đích |
| --- | --- |
| `.env.example` | Bổ sung biến SePay, không chứa API Key thật |
| `backend/app/models/__init__.py` | Đăng ký model nhật ký webhook |
| `backend/app/models/order.py` | Cho phép phương thức `sepay`; thêm model bộ đếm mã đơn độc lập với bảng đơn |
| `backend/app/models/payment_transaction.py` | Thêm snapshot cấu hình nhận tiền `sepay_details` |
| `backend/app/schemas/order.py` | Chấp nhận và trả phương thức `sepay` |
| `backend/app/schemas/payment.py` | Xác thực các trường payload SePay được sử dụng |
| `backend/app/routers/payments.py` | Capability VietQR, API phiên thanh toán và webhook |
| `backend/app/services/orders.py` | Tạo mã mới và phiên cùng transaction đặt hàng; chặn xử lý đơn VietQR chưa trả tiền |
| `backend/app/services/payments.py` | Cho phép hủy đơn SePay hết hạn chưa cần đối soát bằng quy trình hoàn kho hiện có |
| `backend/tests/test_customer_content.py` | Cập nhật kỳ vọng Alembic head từ `0010` thành `0012` |
| `backend/tests/test_orders_api.py` | Chỉ biên dịch SELECT khi kiểm tra thứ tự khóa; tránh biên dịch upsert SQLite bằng dialect PostgreSQL |
| `backend/tests/test_coupons_api.py` | Điều chỉnh bộ ghi nhận SELECT trong kiểm thử thứ tự khóa coupon để tương thích upsert cấp mã; không sửa logic coupon |
| `frontend/assets/js/site.js` | Đổi lựa chọn Checkout, mở trang VietQR, thêm liên kết trả tiền từ chi tiết đơn |

Không chỉnh CSS chung, trang chủ, sản phẩm, AI, đăng nhập, phân quyền hoặc quản lý sản phẩm. `.gitignore` đã loại `.env`, `.env.*`, `private/` và `.local-tmp/`; không cần sửa. Không thêm dependency, commit, push hoặc merge.

## API mới

| Method | Đường dẫn trong Business API | Quyền |
| --- | --- | --- |
| GET | `/orders/{id}/payments/sepay` | Customer sở hữu đơn |
| POST | `/orders/{id}/payments/sepay/retry` | Customer sở hữu đơn |
| POST | `/orders/{id}/payments/sepay/cancel` | Customer sở hữu đơn |
| POST | `/payments/sepay/webhook` | Header API Key riêng từ SePay |

`GET /checkout/payment-methods` bổ sung `sepay.enabled/label/message`. API VNPAY cũ vẫn còn. Qua reverse proxy, thêm `/api` trước các đường dẫn trên.

GET trạng thái trả thông tin tài khoản công khai, số tiền đã tính ở server, nội dung chuyển khoản, ảnh QR, thời hạn, thời gian server và trạng thái phiên. Không trả API Key. Mọi thao tác phiên kiểm tra Customer và chủ sở hữu; đơn người khác trả 404.

## Database và xử lý bất thường

Migration `20261129_0011` nối tiếp `20261122_0010`:

1. Mở rộng `ck_orders_payment_method` để nhận `sepay`, vẫn cho phép `cod` và `vnpay`.
2. Thêm cột JSON nullable `payment_transactions.sepay_details`, chứa snapshot ngân hàng, tài khoản, tên và prefix. Giao dịch cũ giữ NULL.
3. Tạo `sepay_webhooks`: `transaction_id` là khóa chính, `order_id` nullable, `payload`, `outcome`, `received_at`. `payload` giữ các trường ngân hàng được schema chấp nhận, gồm số tiền, nội dung và `referenceCode`.

Migration `20261129_0012` nối tiếp `0011`, chỉ tạo bảng `order_code_counters(day DATE PRIMARY KEY, last_value INTEGER)` với CHECK `1..9999`. Không UPDATE bảng orders, không đổi kiểu/cột mã đơn, UUID, khóa chính hoặc khóa ngoại, không backfill mã cũ.

Mã đơn mới dùng ngày tại `Asia/Ho_Chi_Minh`, cấp số `0001`–`9999` riêng mỗi ngày. PostgreSQL upsert khóa dòng bộ đếm để chống trùng giữa nhiều worker, kể cả đơn đầu tiên trong ngày. Bộ đếm nằm chung transaction checkout: lỗi thanh toán, tồn kho, coupon hoặc commit đều rollback việc cấp số. Mã của đơn đã commit rồi hủy không được tái sử dụng. Nếu dữ liệu đã có mã ngắn cùng ngày, bộ cấp mã tiếp tục sau số lớn nhất mà không sửa mã đó. Hết 9.999 số sẽ trả 409 và giữ nguyên giỏ, kho và dữ liệu trước checkout. Không sinh số thứ năm hoặc quay vòng.

Reference SePay được giữ riêng để phân biệt QR của các lần thử lại. Vì webhook dùng reference và ID nội bộ, mã hiển thị dài cũ và `LMYYMMDDXXXX` mới đều tương thích; không đổi reference của phiên đã có chỉ vì nâng cấp mã đơn.

Webhook chèn nhật ký bằng `ON CONFLICT DO NOTHING`, sau đó khóa dòng đơn bằng `FOR UPDATE`. Cùng ID chỉ xử lý một lần; các ID khác nhau cùng trả một đơn cũng chỉ có một lần thành công. Nhật ký và cập nhật thanh toán commit chung; lỗi database rollback và trả lỗi để SePay có thể gửi lại.

Chỉ tự động trả tiền khi giao dịch tiền vào, đúng ngân hàng và tài khoản snapshot, đúng reference hiện tại, đúng toàn bộ số tiền, đơn còn pending/unpaid, chưa hoàn kho, phiên còn hạn và không có cờ đối soát. Không cộng dồn tiền thiếu, không tự nhận tiền thừa và không hoàn tiền tự động.

`outcome` như `amount_mismatch`, `wrong_account`, `unmatched_reference`, `unknown_order`, `stale_reference`, `expired`, `ineligible_order` phục vụ đối soát. Các bất thường gắn với đơn chưa trả tiền đặt `review_required`; không được thử lại/hủy tự động khi đang cần đối soát. Khoản chuyển thêm cho đơn đã trả tiền lưu nhật ký riêng và giữ nguyên giao dịch thành công để không làm sai doanh thu đã xác nhận.

Hủy thanh toán chỉ kết thúc phiên; không tự hủy đơn hoặc hoàn kho. Nhân viên có thể hủy đơn có phiên đã hủy hoặc đã hết hạn và chưa có cờ đối soát qua quy trình hủy hiện có. Kho chỉ được hoàn một lần. Phiên hết hạn tự nó không hoàn kho.

Thử lại trên đơn pending/unpaid không cần đối soát sẽ đổi reference và thời hạn, giữ một payment ledger cho đơn. QR cũ vẫn có thể nhận tiền ở ngân hàng; nội dung cũ được nhận diện theo ID đơn và đưa vào đối soát. Khi retry đang có hiệu lực, gọi retry lần nữa trả cùng phiên.

Thời hạn xét theo lúc backend nhận webhook. Giao dịch đến muộn, kể cả ngân hàng ghi nhận trước hạn nhưng webhook bị chậm, được giữ để đối soát thay vì tự xác nhận. Không cần thêm scheduler hoặc WebSocket.

SQL chỉ đọc cho người vận hành có quyền database:

```sql
SELECT transaction_id, order_id, outcome, received_at,
       payload->>'transferAmount' AS amount,
       payload->>'content' AS content,
       payload->>'referenceCode' AS bank_reference
FROM sepay_webhooks
WHERE outcome NOT IN ('paid', 'outgoing')
ORDER BY received_at DESC;
```

## Cấu hình môi trường

Thêm vào env file riêng đang dùng cho deployment, không đưa lên Git:

```dotenv
SEPAY_ENABLED=true
SEPAY_BANK_CODE=VietinBank
SEPAY_ACCOUNT_NUMBER=109888917837
SEPAY_ACCOUNT_NAME=NGUYEN HONG NGOC HAN
SEPAY_WEBHOOK_API_KEY=<chuoi-ngau-nhien-rieng-cho-webhook>
SEPAY_TRANSFER_PREFIX=SEVQR
SEPAY_PAYMENT_TIMEOUT_MINUTES=15
```

API Key cần ít nhất 16 ký tự; nên dùng chuỗi ngẫu nhiên dài 32 byte trở lên, chỉ lưu ở backend và cấu hình webhook SePay. Đây là khóa xác thực webhook do bạn đặt, không phải mật khẩu ngân hàng hoặc OTP. Backend chỉ bật VietQR khi cấu hình đầy đủ. Timeout chấp nhận 1–60 phút. Tích hợp này giới hạn VietinBank và prefix `SEVQR` theo yêu cầu dự án.

Ảnh QR dùng URL chính thức được SePay hướng dẫn: `https://vietqr.app/img` với `acc`, `bank`, `amount`, `des`, `template`, `holder`. Trình duyệt cần tải được ảnh từ miền này. Không chuyển khách sang website cổng thanh toán; ảnh không có khả năng xác nhận nhận tiền. Nếu ảnh lỗi, thông tin chuyển khoản vẫn hiển thị.

## Docker và migration

Giữ nguyên tên project, env file và toàn bộ compose override đang dùng. Không chạy lệnh với project/env mới trên dữ liệu hiện tại. Ví dụ PowerShell dưới đây dành cho cấu hình cơ sở `compose.yaml`; bổ sung lại các override hiện có của bạn trước `compose.sepay.yaml` nếu deployment sử dụng chúng:

```powershell
$composeArgs = @('--env-file', '<env-file-dang-su-dung>', '-p', 'lumiere-rebuild-test', '-f', 'compose.yaml', '-f', 'compose.sepay.yaml')
docker compose @composeArgs config --quiet
docker compose @composeArgs build business-api frontend
docker compose @composeArgs run --rm --no-deps business-api alembic current
```

Trước migration, sao lưu PostgreSQL theo quy trình hiện có và giữ lại image/code trước nâng cấp. Nếu Alembic current chưa ở `20261122_0010` hoặc `20261129_0011`, kiểm tra migration còn thiếu trước khi chạy; không stamp/reset để bỏ qua lịch sử. Sau đó:

```powershell
docker compose @composeArgs run --rm --no-deps business-api alembic upgrade 20261129_0012
docker compose @composeArgs up -d --no-deps business-api frontend
docker compose @composeArgs exec business-api alembic current
```

Migration cần khóa bảng ngắn khi thay CHECK constraint; thực hiện lúc ít đơn và tránh có checkout đang chạy. Không dùng `down -v`, reset database, xóa volume hoặc tạo lại dữ liệu. Các lệnh trên là hướng dẫn triển khai; chưa chạy với database hiện tại của bạn.

## URL công khai và Cloudflare Tunnel

Proxy hiện có đã hỗ trợ `/api/` và chuyển tiếp Authorization nên không cần sửa nginx. URL webhook dùng đường dẫn:

```text
https://<hostname-cong-khai-co-dinh>/api/payments/sepay/webhook
```

Không dùng `/payments/sepay/webhook` trực tiếp trên nginx hiện có: đường dẫn không có `/api` sẽ đi sang frontend. Đường dẫn không có `/api` chỉ đúng khi truy cập Business API trực tiếp.

Nếu dùng Cloudflare Tunnel, tạo named tunnel và DNS cố định trên tên miền bạn sở hữu, thay vì URL `trycloudflare.com` thay đổi. Ví dụ cấu hình cho cloudflared chạy trên cùng máy với Compose, cổng proxy mặc định 18080:

```yaml
tunnel: <tunnel-uuid>
credentials-file: C:/Users/ADMIN/.cloudflared/<tunnel-uuid>.json
ingress:
  - hostname: payments.example.com
    path: ^/api/payments/sepay/webhook$
    service: http://127.0.0.1:18080
  - service: http_status:404
```

Ví dụ tạo và kiểm tra tunnel, thực hiện bằng tài khoản Cloudflare của bạn:

```powershell
cloudflared tunnel login
cloudflared tunnel create lumiere-sepay
cloudflared tunnel route dns lumiere-sepay payments.example.com
cloudflared tunnel --config '<duong-dan-config.yml>' ingress validate
cloudflared tunnel --config '<duong-dan-config.yml>' run lumiere-sepay
```

Thay hostname và UUID bằng giá trị thật. Nếu `PUBLIC_PORT` khác 18080, đổi service tương ứng. Nếu cloudflared chạy trong container, `127.0.0.1` trỏ về chính container đó; cần cấu hình kết nối riêng phù hợp thay vì dùng ví dụ host trên.

Ingress ví dụ chỉ công khai endpoint webhook. Không trỏ tunnel vào PostgreSQL, Neo4j, Qdrant hoặc Grafana. Website cho khách hàng nếu đã có hostname riêng vẫn dùng cấu hình hiện có. Không đặt Cloudflare Access tương tác hoặc challenge trình duyệt trước webhook; SePay phải POST trực tiếp và được backend kiểm tra API Key.

## Tạo webhook trên SePay

1. Mở Webhooks trong SePay, thêm webhook cho giao dịch **Có tiền vào**.
2. Chọn tài khoản VietinBank đã liên kết chính thức. Không cần filter theo mã thanh toán; backend phân tích `content` trực tiếp và lưu cả khoản không khớp để đối soát.
3. Chọn POST JSON (`application/json`), nhập URL HTTPS cố định ở trên.
4. Chọn xác thực **API Key**. Điền cùng giá trị `SEPAY_WEBHOOK_API_KEY`. SePay gửi `Authorization: Apikey <key>`.
5. Bật gửi lại khi server trả HTTP ngoài 200–299. Backend trả 200 và JSON `{"success": true}` cho sự kiện hợp lệ đã lưu, kể cả cần đối soát. Lỗi xác thực trả 401; payload sai trả 422; lỗi database không được xác nhận thành công.
6. Xem nhật ký webhook và thử gửi payload giả lập trước khi chuyển tiền thật. Nếu nhận 200 nhưng cần đối soát, việc gửi lại cùng ID không đổi kết quả; kiểm tra `outcome` và nội dung giao dịch.

Theo tài liệu SePay, API Key dùng header nêu trên và chống trùng dựa trên `id`. VietinBank cá nhân yêu cầu nội dung có `SEVQR`; ứng dụng luôn tạo nội dung bắt đầu bằng chuỗi này. Tham khảo [Webhook SePay](https://docs.sepay.vn/tich-hop-webhooks.html), [payload và tích hợp](https://developer.sepay.vn/vi/sepay-webhooks/tich-hop-webhook), [tạo VietQR và quy tắc VietinBank](https://developer.sepay.vn/vi/tien-ich-khac/tao-qr-code).

## Kiểm thử và giao dịch thật giá trị nhỏ

Kiểm thử tự động chỉ dùng dữ liệu giả lập, không gửi tiền hoặc gọi API ngân hàng. Chạy backend bằng môi trường đã có trong workspace:

```powershell
.\.local-tmp\backend-test-venv\Scripts\python.exe scripts/run_backend_tests.py
.\.local-tmp\backend-test-venv\Scripts\python.exe scripts/test_sepay_browser.py
```

Script browser dùng Playwright có sẵn trong `.local-tmp/browser-python` và Chrome tại `C:\Program Files\Google\Chrome\Application\chrome.exe`; điều chỉnh đường dẫn nếu máy khác. Các request ra ngoài bị chặn; kiểm tra QR tự động kiểm tra URL và dữ liệu, chưa kiểm tra ứng dụng ngân hàng quét được ảnh thật.

Kiểm thử PostgreSQL dùng container hoàn toàn tạm, không gắn volume dự án và chỉ nghe loopback:

```powershell
docker run --detach --rm --name lumiere-sepay-isolated-qa --mount type=tmpfs,destination=/var/lib/postgresql/data -p 127.0.0.1:15449:5432 -e POSTGRES_DB=lumiere_test_sepay -e POSTGRES_USER=sepay_test -e POSTGRES_PASSWORD=synthetic-test-only postgres:17
.\.local-tmp\backend-test-venv\Scripts\python.exe scripts/test_sepay_postgres.py
docker stop lumiere-sepay-isolated-qa
```

Script PostgreSQL từ chối database không rỗng và chỉ dùng URL giả lập cố định. Kết quả ngày 29/11/2026:

- Backend đầy đủ sau bổ sung mã đơn: **1.158 bài đạt**, 1.066 subtest đạt, 19 cảnh báo deprecation từ bộ test hiện có; không còn bài thất bại. Bao gồm định dạng mới, đổi ngày Việt Nam, rollback bộ đếm, giới hạn 9.999 số/ngày, bảo toàn mã/khóa cũ và toàn bộ kiểm thử thanh toán hiện có.
- Chrome: đạt 11 nhóm kiểm tra gồm shell chung, sao chép tài khoản, cập nhật thành công, dừng polling, tải lại phiên, thử lại, hủy, mobile, rời trang, Checkout VietQR và Checkout COD. API và QR provider được giả lập/chặn mạng; chưa kiểm tra quét QR thực.
- PostgreSQL 17 tạm trên RAM: migration online `0011/0012` đạt, hai mã đơn dài và lịch sử thanh toán COD/VNPAY giả lập được giữ nguyên; 16 lần cấp mã đồng thời không trùng. 8 webhook trùng đồng thời chỉ có một nhật ký, hai khoản chuyển khác ID chỉ thanh toán một lần, hủy/webhook đồng thời giữ trạng thái nhất quán và không trừ kho thêm.
- Compose: `docker compose --env-file .env.example -p lumiere-sepay-config-check -f compose.yaml -f compose.sepay.yaml config --quiet` đạt. Cú pháp JavaScript và `git diff --check` đạt.
- Database và service hiện tại không được migrate hoặc triển khai lại. Container PostgreSQL kiểm thử tạm đã dừng; không tạo/xóa volume dự án.

Ảnh browser nằm trong `.local-tmp/sepay-qa/`.

Sau khi cấu hình deployment, bạn tự kiểm tra giao dịch thật:

1. Đăng nhập Customer, dùng sản phẩm/test order giá trị nhỏ phù hợp dữ liệu hiện có, chọn VietQR. Không sửa giá hàng thật chỉ để test.
2. Đối chiếu mã đơn, tổng tiền (gồm phí và giảm giá), ngân hàng, tên người nhận và tài khoản `109888917837` trước khi chuyển.
3. Dùng app ngân hàng quét QR, kiểm tra nội dung `SEVQR LM…` đúng tuyệt đối. Xác nhận một lần với số tiền đúng như website.
4. Kiểm tra tiền vào VietinBank và giao dịch xuất hiện ở SePay; xem webhook trả 200 `success: true`.
5. Website phải chuyển sang thành công trong lần polling tiếp theo; tải lại và kiểm tra Đơn hàng của tôi. Đơn vẫn chờ xử lý, chưa tự giao hàng.
6. Kiểm tra `payment_transactions.status=succeeded`, `provider_transaction_id`, `verified_at`, `orders.payment_status=paid` và `sepay_webhooks.outcome=paid`. Staff có thể tiếp nhận; Dashboard chỉ ghi nhận một khoản.
7. Gửi lại cùng webhook từ nhật ký SePay: thanh toán, tồn kho và doanh thu không đổi. Không chuyển tiền lần thứ hai để kiểm tra idempotency.

Nếu đã chuyển mà chưa thành công, không chuyển thêm. Kiểm tra SePay, nhật ký webhook, trạng thái `review_required`, tài khoản và reference. Không tự gán paid từ frontend.

## Giới hạn và rollback

- Chưa thực hiện hoặc xác nhận giao dịch tiền thật, chưa kiểm tra QR bằng ứng dụng ngân hàng và chưa cấu hình tài khoản SePay/Cloudflare của bạn.
- Cần kết nối Internet để tải QR; webhook cần HTTPS công khai và cấu hình đúng ở SePay.
- Đối soát ngoại lệ thực hiện qua nhật ký SePay và database bởi người có quyền; chưa thêm màn hình xử lý đối soát hoặc tự hoàn tiền.
- QR ngân hàng không hết hiệu lực theo đồng hồ trên website. Backend chặn tự xác nhận phiên hết hạn, hủy hoặc reference cũ.
- Đơn pending giữ kho theo quy trình hiện có đến khi Staff/Admin hủy. Không thêm cơ chế tự hủy hoặc thay đổi nghiệp vụ tồn kho.

Rollback ưu tiên giữ phiên bản backend có thể nhận webhook cho các đơn SePay còn mở. Dừng nhận đơn VietQR mới bằng cách tạm ẩn lựa chọn ở Checkout; giữ khóa và endpoint webhook hoạt động để xử lý tiền đã chuyển. Nếu tắt hoàn toàn `SEPAY_ENABLED`, webhook sẽ trả 503 và cần đối soát/gửi lại sau khi bật lại.

Khôi phục frontend/image trước nâng cấp chỉ sau khi đã xử lý các đơn SePay còn mở hoặc có kế hoạch đối soát. Backend trước nâng cấp không hiểu phương thức `sepay`; không rollback mù khi database đã có đơn mới. Không downgrade schema, xóa nhật ký hoặc đổi CHECK constraint về chỉ COD/VNPAY khi còn dữ liệu SePay. Hàm downgrade cố ý từ chối thao tác mất lịch sử; schema bổ sung được giữ lại khi rollback ứng dụng.

Giữ cả bảng `order_code_counters` khi rollback code; khi triển khai lại, số tiếp theo phải tiếp tục từ lịch sử đã commit. Backend SePay của phiên bản trước thay đổi mã có thể đọc chuỗi mã ngắn trong cột code hiện có, nhưng cần đánh giá đầy đủ các đơn đang mở trước khi đổi image.

Nếu cần phục hồi backup, thực hiện theo quy trình phục hồi đã kiểm chứng của dự án và đối soát mọi giao dịch tiền thật phát sinh sau thời điểm backup trước khi mở bán lại.

## Phạm vi bổ sung mã đơn sau phần SePay

Phần bổ sung `LMYYMMDDXXXX` chỉ thêm 3 tệp: `backend/app/services/order_codes.py`, `backend/alembic/versions/20261129_0012_order_codes.py`, `backend/tests/test_order_codes.py`.

Các tệp đã chỉnh thêm cho yêu cầu này: `backend/app/models/order.py`, `backend/app/models/__init__.py`, `backend/app/services/orders.py`, `backend/tests/test_orders_api.py`, `backend/tests/test_coupons_api.py`, `backend/tests/test_customer_content.py`, `backend/tests/test_sepay_api.py`, `scripts/test_sepay_postgres.py` và tài liệu này. Không sửa thêm Frontend hoặc service SePay đã triển khai ở bước trước. Tất cả thay đổi SePay trước đó vẫn được giữ trong workspace, chưa commit.
