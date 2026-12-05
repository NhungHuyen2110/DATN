# Hướng dẫn gán nhãn Phase 3.2C.1

Trạng thái ban đầu: **100 tình huống mô phỏng, 0 nhãn human được duyệt**.
Không sửa `data/benchmark-v1`. Sao chép `query_review.csv` và `relevance.csv`
sang thư mục review riêng. Giữ nguyên scenario/product ID, split và dataset ID.
Không gửi snapshot bằng chứng cá nhân lên dịch vụ công khai.

## Tài liệu người đánh giá được xem

- `scenarios.json`/`.csv`: yêu cầu hiện tại, nguồn bằng chứng, giới hạn và split.
- `catalog.json`/`.csv`: toàn bộ 500 sản phẩm, giá bán/stock/visibility/taxonomy
  tại snapshot; không suy luận Style/Audience hoặc kích thước từ tên sản phẩm.
- `evidence.json`: bản ghi đã khử định danh từ wishlist, delivered+paid và brief
  nếu có. Snapshot này không có brief thật; 4 brief mâu thuẫn là mô phỏng có nhãn.
- Mọi `scenario_origin` là `simulated_design_request`. Một lịch sử có thật trong
  database không biến một yêu cầu mô phỏng thành yêu cầu của khách hàng đó.

Không mở output ranking, score thành phần, thứ tự dự đoán, effective weights,
semantic similarity hay paths do thuật toán chọn khi gán relevance. Thứ tự sản phẩm
trong bảng relevance được xáo cố định bằng seed; pool là toàn bộ catalog, không phải
top K của thuật toán. `eligibility_audit.NOT_GROUND_TRUTH.json` chỉ phục vụ đối soát
sau lượt đánh giá độc lập đầu tiên. Không sao chép kết quả audit thành nhãn.

## Rubric relevance

| Nhãn | Quy tắc |
| --- | --- |
| 0 | Không phù hợp; vi phạm ràng buộc đã biết, không bán được, hoặc không có cơ sở liên quan. |
| 1 | Có liên quan một phần nhưng chưa đủ phù hợp/thiếu bằng chứng xác minh yêu cầu bắt buộc. Không tính là đáp án relevant trong Precision/Recall. Không dùng 1 cho sai loại, quá ngân sách hoặc sai taxonomy đã biết. |
| 2 | Đáp ứng toàn bộ ràng buộc bắt buộc đã xác minh, phù hợp nhu cầu; có thể được đề xuất. |
| 3 | Đáp ứng ràng buộc bắt buộc và phù hợp rõ ràng với sở thích/yêu cầu ưu tiên dựa trên bằng chứng được phép. Không mặc định 3 cho sản phẩm đã mua hoặc wishlist. |

Không có bằng chứng là unknown, không phải fact phủ định. Style/Audience cần
review sản phẩm đã được bật và active; snapshot này không có. Yêu cầu cấu trúc và
stone-free chưa có chứng cứ cấu trúc. Không gán 2–3 dựa trên phỏng đoán tên, ảnh,
description, graph degree hoặc score. Nếu người duyệt có bằng chứng ngoài snapshot,
ghi nhận để tạo phiên bản snapshot mới; không sửa facts của phiên bản đang đóng băng.
Chủ đề nature/love là mong muốn chủ quan; đánh giá sự phù hợp với lý do rõ ràng,
không chuyển thành thuộc tính sản phẩm đã xác minh.

Ưu tiên: current intent → explicit long-term → delivered+paid → wishlist.
History không ghi đè category/material/gemstone hiện tại hay ngân sách.
Quantity và nhiều order cùng sản phẩm không tự động làm tăng relevance.

## Cách duyệt

1. Người A đánh giá độc lập yêu cầu và cả 500 sản phẩm cho mỗi tình huống.
   Điền `relevance` 0–3, `reviewer_id`, `reviewed_at_utc`, `rationale`, `evidence_refs`.
   Có thể dùng `catalog:ID:material`, `catalog:ID:price_vnd`, `evidence:KEY:collection`
   làm tham chiếu. Không điền grade bằng công thức ranking hay để trống rồi coi là 0.
2. Người B đọc độc lập cùng bộ dữ liệu, lưu bản đánh giá thứ hai riêng trước khi
   xem nhãn A. So sánh hai bản theo `(scenario_id, product_id)`; lưu số bất đồng,
   tỷ lệ agreement và weighted Cohen kappa (linear ordinal weights) trước hòa giải.
   Báo cáo riêng theo loại và nhóm thiếu bằng chứng; kappa không xác định nếu
   marginal suy biến. Không tự đặt giá trị 1 trong trường hợp này.
3. Hòa giải bất đồng bằng rubric/bằng chứng; người thứ ba quyết định nếu chưa thống
   nhất. Giữ hai bản gốc. Bảng consolidated ghi người gán ban đầu và người duyệt
   cuối khác nhau ở `adjudicator_id`, `adjudicated_at_utc`; lý do phải chứa quyết
   định hòa giải nếu đổi nhãn. Khi hoàn tất, đặt `status=human_approved`.
4. Duyệt `query_review.csv`: `answerability=answerable` nếu có ít nhất một sản phẩm
   grade ≥2; `no_catalog_match` nếu đầy đủ facts cho thấy không có đáp án;
   `insufficient_evidence` nếu không thể xác nhận ràng buộc bắt buộc. Hai nhóm sau
   không được có grade ≥2. Điền hai người duyệt, thời gian, rationale/evidence refs.
   Đây là quyết định human độc lập, không lấy nhãn từ số lượng candidate/ranking.
5. Người phụ trách review tạo `signoff.json` theo ví dụ bên cạnh, sau khi kiểm tra
   bảng đầy đủ và hai lượt duyệt. Origin phải là `human_review`; không nhờ AI tự
   nhận mình là reviewer hoặc ký thay. Điền SHA256 của **bản CSV đã duyệt**, không
   dùng hash của bảng trống ban đầu. Mỗi split có signoff riêng.

Có thể duyệt batch các sản phẩm sai category/giá, nhưng chỉ sau khi người đánh giá
kiểm tra các facts và ký từng dòng/batch có trace. Tool hiện yêu cầu từng dòng đầy
đủ metadata. 50.000 dòng là chi phí của exhaustive Recall; nếu chuyển sang pooling,
phải phát hành protocol khác, báo Recall trong pool và judged coverage, không gọi
là Recall trên toàn catalog.

## Tách tập và approval

Hiệu chỉnh dùng 40 tình huống; đánh giá cuối dùng 60. Mỗi loại có 10/15 tình huống.
Hai tập không chung evidence owner, family hoặc full context hash. Hai hồ sơ ở mỗi
tập; các biến thể của một hồ sơ ở cùng phía. Catalog được dùng chung là deliberate
transductive catalog evaluation, không phải thí nghiệm khái quát hóa sản phẩm mới.
Không huấn luyện/điều chỉnh bằng nhãn cuối. Người giữ nhãn cuối chỉ cung cấp signoff
và bảng cuối sau khi weights/code/config đã khóa. Nếu đã xem nhãn cuối để chỉnh,
đánh dấu contamination và tạo holdout mới; tool không phát hiện được việc con người
đã nhìn dữ liệu bên ngoài chương trình.

Ghi nhớ: trường `origin=human_review` và ID người duyệt là khai báo có trách nhiệm,
không phải công cụ chứng minh danh tính. Nhãn sinh bởi thuật toán/AI chỉ là draft,
dù có điểm hoặc giải thích thuyết phục. Các approval trong unit tests là fixture
tổng hợp tạm thời để kiểm tra gate; không phải ground truth của benchmark.
