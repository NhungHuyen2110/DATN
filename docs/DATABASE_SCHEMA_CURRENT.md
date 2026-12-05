# LUMIÈRE — Cấu trúc PostgreSQL hiện tại

Snapshot metadata tại **2026-12-02 21:30:06 (Asia/Bangkok, UTC+07:00)**. Nguồn chuẩn của danh sách cột, ràng buộc và index trong tài liệu này là catalog PostgreSQL đang chạy, không phải suy đoán từ models.

## 1. Phạm vi và kết quả kiểm kê

| Hạng mục | Kết quả |
| --- | --- |
| PostgreSQL | `17.11 (Debian 17.11-1.pgdg13+2)` |
| Container PostgreSQL | `lumiere-rebuild-test-postgres-1` |
| Kết nối kiểm kê | Qua container business API đang chạy `lumiere-business-candidate-step4-20261202` |
| Schema chứa bảng ứng dụng | `public` |
| Tổng số bảng | **33** = **32 bảng ứng dụng** + **1 bảng metadata Alembic** |
| Tổng số cột | **219** = 218 cột ứng dụng + 1 cột Alembic |
| Primary keys / Foreign keys | **33 PK / 39 FK**; FK ghép được tính là một ràng buộc |
| Unique constraints / CHECK constraints | **26 UNIQUE / 62 CHECK** |
| Indexes | **81** = 33 index PK + 26 index UNIQUE constraint + 22 index độc lập |
| Unique indexes độc lập | **5**; trong đó **2 partial unique indexes** |
| Sequences | **18**; chỉ liệt kê tên, không đọc trạng thái/counter |
| Views / materialized views / foreign tables / partitioned tables | **0 / 0 / 0 / 0** trong các schema ngoài hệ thống |
| Triggers do ứng dụng tạo / RLS policies | **0 / 0**; trigger nội bộ thực thi FK không tính là trigger ứng dụng |
| Index health | Tất cả 81 index có `indisvalid = true` và `indisready = true` |
| Constraint validation | Tất cả 160 ràng buộc PK/FK/UNIQUE/CHECK có `convalidated = true` |
| Revision DB | `20261201_0018` |
| Migration head tại workspace | `20261201_0018`; chuỗi tuyến tính 18 revisions |
| DB ↔ SQLAlchemy models | Không phát hiện khác biệt cấu trúc trong phạm vi kiểm tra |
| DB ↔ migrations | Không phát hiện khác biệt cấu trúc trong phạm vi kiểm tra |
| Chế độ đọc | `transaction_read_only = on`, `transaction_isolation = repeatable read` |

Chỉ đọc `pg_catalog`/metadata reflection và `public.alembic_version.version_num` (metadata migration). Không SELECT bản ghi của bảng nghiệp vụ, không đếm khách hàng/đơn hàng, không xuất sample rows. Không xuất URL kết nối, tên tài khoản đăng nhập DB, mật khẩu, token thực tế hoặc API key. Tên cột như `password_hash`, `token_hash`, `marketing_token` vẫn được ghi vì chúng là cấu trúc, không phải giá trị bí mật.

Không thay đổi source, không chạy `upgrade`/`downgrade`/`stamp`, không DDL/DML trên database, không restart/recreate Docker. Thao tác ghi trong workspace chỉ tạo tài liệu này. Đây là snapshot cấu trúc; không xác nhận tính nhất quán dữ liệu, số bản ghi, chất lượng recommendation hay tình trạng đồng bộ dữ liệu sang Neo4j/Qdrant.

## 2. Danh sách đầy đủ các bảng

Số lượng index dưới đây bao gồm index PK và index tự sinh cho UNIQUE constraint. Tất cả tên bảng thuộc schema `public`.

| # | Bảng | Cột | PK | FK | UQ | Index | SQLAlchemy model / nguồn |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `alembic_version` | 1 | `version_num` | 0 | 0 | 1 | Metadata do Alembic quản lý |
| 2 | `atelier_briefs` | 2 | `user_id` | 1 | 0 | 1 | `DesignBrief` — [backend/app/models/personalization.py](../backend/app/models/personalization.py) |
| 3 | `atelier_design_intents` | 5 | `user_id` | 2 | 0 | 1 | `DesignIntent` — [backend/app/models/design_intent.py](../backend/app/models/design_intent.py) |
| 4 | `atelier_profiles` | 6 | `graph_key` | 1 | 1 | 2 | `PreferenceProfile` — [backend/app/models/personalization.py](../backend/app/models/personalization.py) |
| 5 | `brands` | 2 | `id` | 0 | 1 | 2 | `Brand` — [backend/app/models/brand.py](../backend/app/models/brand.py) |
| 6 | `campaign_recipients` | 7 | `id` | 2 | 1 | 3 | `CampaignRecipient` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py) |
| 7 | `cart_items` | 4 | `id` | 2 | 1 | 3 | `CartItem` — [backend/app/models/cart_item.py](../backend/app/models/cart_item.py) |
| 8 | `carts` | 2 | `id` | 1 | 1 | 2 | `Cart` — [backend/app/models/cart.py](../backend/app/models/cart.py) |
| 9 | `categories` | 2 | `id` | 0 | 1 | 2 | `Category` — [backend/app/models/category.py](../backend/app/models/category.py) |
| 10 | `collections` | 2 | `id` | 0 | 1 | 2 | `Collection` — [backend/app/models/collection.py](../backend/app/models/collection.py) |
| 11 | `contact_messages` | 7 | `id` | 0 | 0 | 1 | `ContactMessage` — [backend/app/models/contact_message.py](../backend/app/models/contact_message.py) |
| 12 | `coupon_usages` | 8 | `id` | 3 | 1 | 4 | `CouponUsage` — [backend/app/models/coupon.py](../backend/app/models/coupon.py) |
| 13 | `coupons` | 16 | `id` | 0 | 1 | 2 | `Coupon` — [backend/app/models/coupon.py](../backend/app/models/coupon.py) |
| 14 | `gemstones` | 2 | `id` | 0 | 1 | 2 | `Gemstone` — [backend/app/models/gemstone.py](../backend/app/models/gemstone.py) |
| 15 | `loyalty_accounts` | 4 | `user_id` | 1 | 0 | 1 | `LoyaltyAccount` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py) |
| 16 | `loyalty_tier_milestones` | 3 | `user_id`, `tier` | 1 | 0 | 1 | `LoyaltyTierMilestone` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py) |
| 17 | `loyalty_transactions` | 7 | `id` | 2 | 1 | 3 | `LoyaltyTransaction` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py) |
| 18 | `marketing_campaigns` | 12 | `id` | 2 | 1 | 2 | `MarketingCampaign` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py) |
| 19 | `materials` | 2 | `id` | 0 | 1 | 2 | `Material` — [backend/app/models/material.py](../backend/app/models/material.py) |
| 20 | `order_code_counters` | 2 | `day` | 0 | 0 | 1 | `OrderCodeCounter` — [backend/app/models/order.py](../backend/app/models/order.py) |
| 21 | `order_items` | 8 | `id` | 2 | 1 | 3 | `OrderItem` — [backend/app/models/order_item.py](../backend/app/models/order_item.py) |
| 22 | `orders` | 21 | `id` | 2 | 2 | 4 | `Order` — [backend/app/models/order.py](../backend/app/models/order.py) |
| 23 | `password_reset_tokens` | 5 | `id` | 1 | 0 | 3 | `PasswordResetToken` — [backend/app/routers/password_reset.py](../backend/app/routers/password_reset.py) |
| 24 | `payment_transactions` | 19 | `id` | 2 | 3 | 4 | `PaymentTransaction` — [backend/app/models/payment_transaction.py](../backend/app/models/payment_transaction.py) |
| 25 | `product_attribute_reviews` | 10 | `id` | 2 | 1 | 3 | `ProductAttributeReview` — [backend/app/models/product_attribute_review.py](../backend/app/models/product_attribute_review.py) |
| 26 | `product_index_jobs` | 11 | `product_id` | 0 | 0 | 3 | `ProductIndexJob` — [backend/app/models/product_index_job.py](../backend/app/models/product_index_job.py) |
| 27 | `product_reviews` | 7 | `id` | 2 | 1 | 3 | `ProductReview` — [backend/app/models/customer_content.py](../backend/app/models/customer_content.py) |
| 28 | `products` | 16 | `id` | 5 | 2 | 8 | `Product` — [backend/app/models/product.py](../backend/app/models/product.py) |
| 29 | `roles` | 2 | `id` | 0 | 1 | 2 | `Role` — [backend/app/models/role.py](../backend/app/models/role.py) |
| 30 | `sepay_webhooks` | 5 | `transaction_id` | 1 | 0 | 1 | `SepayWebhook` — [backend/app/models/sepay_webhook.py](../backend/app/models/sepay_webhook.py) |
| 31 | `user_sessions` | 4 | `id` | 1 | 0 | 3 | `UserSession` — [backend/app/models/user_session.py](../backend/app/models/user_session.py) |
| 32 | `users` | 11 | `id` | 1 | 1 | 3 | `User` — [backend/app/models/user.py](../backend/app/models/user.py) |
| 33 | `wishlist_items` | 4 | `id` | 2 | 1 | 3 | `WishlistItem` — [backend/app/models/customer_content.py](../backend/app/models/customer_content.py) |

## 3. Đối chiếu với SQLAlchemy models và migrations

### 3.1. Cách đối chiếu và giới hạn

Models được lấy từ đúng file hiện tại trong workspace, kể cả file chưa commit; khởi tạo metadata riêng trong bộ nhớ, không bootstrap ứng dụng hoặc chạy hook ghi database. Có nạp thêm khai báo `PasswordResetToken` từ `backend/app/routers/password_reset.py` vì model này không nằm trong thư mục models. `alembic_version` được kiểm kê riêng và loại khỏi so sánh với models ứng dụng.

Migrations được phân tích từ AST: dựng metadata dự kiến bằng các khai báo tạo bảng/cột/index/ràng buộc và thay đổi nullable/type trong bộ nhớ, theo thứ tự `revision`/`down_revision`. Không gọi hàm migration `upgrade()`/`downgrade()`, không gắn Alembic Operations với DB; các câu SQL thô, backfill và khóa bảng chỉ được đọc từ source, không thực thi. Metadata đầu của revision 0001 được lấy từ hàm tạo `MetaData` đóng băng của file migration. Vì vậy việc đối chiếu này xác nhận kết quả schema mong đợi, không chứng minh lịch sử chạy các bước backfill.

| Nội dung kiểm tra | Kết quả |
| --- | --- |
| Tên bảng và cột | 32/32 bảng ứng dụng và 218/218 cột khớp models và schema dự kiến của migrations |
| Kiểu dữ liệu, độ dài, precision/scale, nullable | Khớp; dùng dialect PostgreSQL và Alembic comparison |
| Server defaults | Bật `compare_server_default=True`; không có diff |
| PK | So sánh riêng danh sách và thứ tự cột: 32/32 PK ứng dụng khớp |
| FK | 39/39 khớp cột nguồn/đích, thứ tự cột của FK ghép và ON DELETE/ON UPDATE |
| UNIQUE constraints / indexes | Alembic metadata comparison không có diff; kiểm tra thêm hai predicate của partial unique indexes |
| CHECK | 62/62 khớp tên; đã đọc đối chiếu biểu thức DB với models/migrations, không thấy khác biệt ngữ nghĩa |
| Alembic comparison: DB → models | `[]` |
| Alembic comparison: DB → metadata dựng từ migrations | `[]` |
| Revision / migration graph | DB ở head `20261201_0018`; không có revision đang chờ trong workspace |

Alembic autogenerate không thay thế kiểm tra PK/CHECK hoặc mọi đặc tính index; PK, CHECK và hai partial-index predicate đã được kiểm tra bổ sung. PostgreSQL có thể hiển thị `IN (...)` thành `= ANY (ARRAY[...])`, `BETWEEN` thành hai phép so sánh, `trim(x)` thành `TRIM(BOTH FROM x)`, và thêm cast `::text`/`::numeric`; đây là khác biệt cách biểu diễn trong các ràng buộc đã đối chiếu.

Tên constraint thực tế được giữ nguyên ở phần chi tiết. Một số models dùng `unique=True` hoặc FK không đặt tên; PostgreSQL tự sinh tên. Riêng `users.marketing_token` và `marketing_campaigns.automatic_tier`, migration đặt tên lần lượt `uq_users_marketing_token` và `uq_marketing_campaigns_automatic_tier`, còn model chỉ khai báo `unique=True`; ngữ nghĩa UNIQUE vẫn khớp. `qualifying_points` trong `LoyaltyAccount` là ORM synonym của `total_points`, không phải cột vật lý riêng. `default=` và `onupdate=` phía Python cũng không phải server default hoặc trigger DB; cột không có default trong catalog được ghi là `—`.

### 3.2. Chuỗi migrations hiện tại

| Revision | Down revision | File | Thay đổi schema chính |
| --- | --- | --- | --- |
| `20261015_0001` | — | [backend/alembic/versions/20261015_0001_initial_schema.py](../backend/alembic/versions/20261015_0001_initial_schema.py) | Nền tảng tài khoản và catalog: roles, users, user_sessions, 5 taxonomy tables, products. |
| `20261016_0002` | `20261015_0001` | [backend/alembic/versions/20261016_0002_carts.py](../backend/alembic/versions/20261016_0002_carts.py) | carts, cart_items. |
| `20261016_0003` | `20261016_0002` | [backend/alembic/versions/20261016_0003_orders.py](../backend/alembic/versions/20261016_0003_orders.py) | orders, order_items; snapshot sản phẩm trên dòng đơn hàng. |
| `20261016_0004` | `20261016_0003` | [backend/alembic/versions/20261016_0004_payments.py](../backend/alembic/versions/20261016_0004_payments.py) | payment_transactions; orders.payment_method và CHECK phương thức thanh toán. |
| `20261017_0005` | `20261016_0004` | [backend/alembic/versions/20261017_0005_customer_content.py](../backend/alembic/versions/20261017_0005_customer_content.py) | wishlist_items, product_reviews. |
| `20261023_0006` | `20261017_0005` | [backend/alembic/versions/20261023_0006_coupons.py](../backend/alembic/versions/20261023_0006_coupons.py) | coupons, coupon_usages; tham chiếu coupon trên orders; partial unique index. |
| `20261106_0007` | `20261023_0006` | [backend/alembic/versions/20261106_0007_contact.py](../backend/alembic/versions/20261106_0007_contact.py) | contact_messages. |
| `20261118_0008` | `20261106_0007` | [backend/alembic/versions/20261118_0008_product_index_jobs.py](../backend/alembic/versions/20261118_0008_product_index_jobs.py) | product_index_jobs: outbox đồng bộ chỉ mục AI. |
| `20261121_0009` | `20261118_0008` | [backend/alembic/versions/20261121_0009_password_reset.py](../backend/alembic/versions/20261121_0009_password_reset.py) | password_reset_tokens; hỗ trợ bảo toàn bảng khởi tạo sẵn. |
| `20261122_0010` | `20261121_0009` | [backend/alembic/versions/20261122_0010_verified_product_attributes.py](../backend/alembic/versions/20261122_0010_verified_product_attributes.py) | product_attribute_reviews: thuộc tính được người duyệt xác nhận. |
| `20261129_0011` | `20261122_0010` | [backend/alembic/versions/20261129_0011_sepay.py](../backend/alembic/versions/20261129_0011_sepay.py) | sepay_webhooks, payment_transactions.sepay_details; mở rộng CHECK payment_method. |
| `20261129_0012` | `20261129_0011` | [backend/alembic/versions/20261129_0012_order_codes.py](../backend/alembic/versions/20261129_0012_order_codes.py) | order_code_counters. |
| `20261129_0013` | `20261129_0012` | [backend/alembic/versions/20261129_0013_product_visibility.py](../backend/alembic/versions/20261129_0013_product_visibility.py) | products.is_visible. |
| `20261129_0014` | `20261129_0013` | [backend/alembic/versions/20261129_0014_product_description.py](../backend/alembic/versions/20261129_0014_product_description.py) | products.description nullable TEXT; kiểm tra cột nếu đã tồn tại. |
| `20261130_0015` | `20261129_0014` | [backend/alembic/versions/20261130_0015_loyalty_marketing.py](../backend/alembic/versions/20261130_0015_loyalty_marketing.py) | loyalty_accounts, loyalty_transactions, marketing_campaigns, campaign_recipients; consent, coupon tier và FK ghép orders. |
| `20261130_0016` | `20261130_0015` | [backend/alembic/versions/20261130_0016_loyalty_rewards.py](../backend/alembic/versions/20261130_0016_loyalty_rewards.py) | available_points, qualifying_delta, điểm trên orders, daily-benefit indexes, loyalty_tier_milestones và automatic-tier campaign. |
| `20261201_0017` | `20261130_0016` | [backend/alembic/versions/20261201_0017_atelier.py](../backend/alembic/versions/20261201_0017_atelier.py) | atelier_briefs, atelier_profiles. |
| `20261201_0018` | `20261201_0017` | [backend/alembic/versions/20261201_0018_design_intent.py](../backend/alembic/versions/20261201_0018_design_intent.py) | atelier_design_intents; current intent tách khỏi hồ sơ sở thích dài hạn. |

### 3.3. Những chi tiết dễ bị hiểu nhầm là schema drift

- `product_index_jobs.product_id` là PK nhưng cố ý **không có FK** tới `products.id`, để giữ tombstone khi sản phẩm bị xóa; không phải thiếu migration.
- `atelier_profiles.user_id` cho phép NULL và `ON DELETE SET NULL`, để giữ tombstone phục vụ dọn graph. `graph_key` là khóa chuỗi `varchar(36)`, không phải kiểu PostgreSQL `uuid`.
- Ba bảng Atelier dùng `json`, không phải `jsonb`. Các khóa trong JSON được kiểm tra ở ứng dụng, không được thể hiện thành cột/FK vật lý riêng.
- `loyalty_transactions(order_id, user_id)` có FK ghép tới `orders(id, user_id)`, bảo đảm giao dịch điểm thuộc đúng chủ đơn; `user_id` còn tham chiếu `loyalty_accounts.user_id`.
- `ix_users_email`, `ix_user_sessions_token_hash`, `ix_password_reset_tokens_token_hash` là UNIQUE indexes độc lập, không phải UNIQUE constraints trong `pg_constraint`. Hai UNIQUE indexes của `coupon_usages` chỉ áp dụng cho các hàng thỏa predicate.

## 4. Các bảng liên quan đến AI, recommendation, Atelier, lịch sử, audit và thống kê

Phần này phân loại vai trò từ schema và source được đọc; không truy vấn nội dung các bảng. Không có bảng PostgreSQL riêng tên `ai_*`, `recommendations`, `chat_messages`, `interaction_history`, `audit_logs` hoặc bảng tổng hợp thống kê trong snapshot này.

| Nhóm | Bảng hiện có | Vai trò / giới hạn |
| --- | --- | --- |
| AI / chỉ mục | `product_index_jobs` | Outbox theo sản phẩm: generation/delivered_generation, retry, lease, lỗi theo loại, completed_at; không chứa embedding hoặc kết quả sinh thiết kế. |
| AI / dữ kiện được duyệt | `product_attribute_reviews` | Thuộc tính taxonomy được duyệt, reviewer, source_reference, reviewed_at, version, review_log JSON; vừa phục vụ grounding vừa giữ bằng chứng duyệt. |
| Catalog cho AI và recommendation | `products`, `categories`, `brands`, `materials`, `gemstones`, `collections` | Nguồn sản phẩm, taxonomy, giá và tồn kho; is_visible điều khiển hiển thị. Neo4j/Qdrant là kho ngoài PostgreSQL, không tính vào 33 bảng. |
| Atelier / sở thích khai báo | `atelier_briefs` | Mỗi user tối đa một bản preferences JSON; là nguồn sở thích dài hạn, không đồng nhất với brief thiết kế hiện tại. |
| Atelier / hồ sơ tổng hợp | `atelier_profiles` | Payload bằng chứng sở thích; graph_key, fingerprint, generation, synced_fingerprint theo dõi projection sang graph. Mỗi user không NULL tối đa một profile. |
| Atelier / ý định hiện tại | `atelier_design_intents` | Document JSON, sản phẩm tham chiếu, revision và updated_at; mỗi user tối đa một bản hiện hành, không phải lịch sử mọi revision. |
| Recommendation / lịch sử sử dụng | `wishlist_items`, `orders`, `order_items` | personalization.build lấy wishlist, sản phẩm của đơn delivered + paid và atelier_briefs làm bằng chứng dài hạn. Không có bảng lưu mọi lần gọi recommendation hoặc score trả về. |
| Tương tác khách hàng | `product_reviews`, `wishlist_items`, `contact_messages`, `carts`, `cart_items` | Đánh giá, yêu thích, liên hệ và giỏ hàng; phần lớn là trạng thái hiện tại hoặc bản ghi nghiệp vụ, không phải clickstream/view history đầy đủ. product_reviews có trong schema nhưng không được personalization.build dùng làm evidence hiện tại. |
| Xác thực | `users`, `roles`, `user_sessions`, `password_reset_tokens` | Tài khoản, vai trò, session và vòng đời reset token; không phải nhật ký đầy đủ mọi lần đăng nhập/đăng xuất. |
| Audit / thanh toán | `payment_transactions`, `sepay_webhooks` | Giao dịch, người xác nhận, callback_digest, review_required, mốc xác minh; webhook payload/outcome. Không xuất payload hoặc digest thực tế. |
| Audit / điểm và ưu đãi | `loyalty_transactions`, `loyalty_accounts`, `loyalty_tier_milestones`, `coupon_usages`, `coupons` | Ledger earn/reversal/redeem/release, số dư, mốc hạng, trạng thái dùng/hoàn coupon; user consent nằm ở users. |
| Audit / chiến dịch | `marketing_campaigns`, `campaign_recipients` | Người tạo, lịch gửi và trạng thái/attempt_count của từng người nhận; không phải bảng audit thay đổi toàn hệ thống. |
| Thống kê doanh thu / đơn hàng | `orders`, `order_items`, `payment_transactions` | Tính từ bảng nghiệp vụ khi gọi dịch vụ; không có bảng aggregate/materialized view riêng. Dashboard xác nhận thanh toán từ orders + payment_transactions; không cộng trùng dòng order_items. |
| Thống kê tồn kho / khách hàng / marketing | `products`, `users`, `orders`, `loyalty_accounts`, `loyalty_transactions`, `marketing_campaigns`, `campaign_recipients` | Nguồn truy vấn/tổng hợp ở service; không có kho thống kê PostgreSQL riêng trong snapshot. |
| Hạ tầng | `order_code_counters`, `alembic_version` | Bộ cấp mã đơn theo ngày và version schema; không phải lịch sử tương tác khách hàng. |

Lịch sử hội thoại hiện được giữ trong bộ nhớ tiến trình bởi `shared.conversation.ConversationStore` (mặc định tối đa 256 conversations, TTL 1.800 giây; danh sách history giữ 6 lượt gần nhất). Luồng customer trong `AI/rag/conversation_service.py` dùng chung store này. Không có bảng lưu hội thoại/chat hoặc embedding trong PostgreSQL hiện tại. Đây là kết luận từ source hiện tại kết hợp danh sách bảng thực tế, không phải kiểm tra nội dung bộ nhớ của tiến trình.

Kết quả tạo thiết kế trong `backend/app/services/atelier_generation.py` khai báo `persistence = transient_response_only` và `official_design_persisted = false`. Schema không có bảng lưu proposal, ảnh AI được sinh, lịch sử generation hoặc mọi phiên bản document của Atelier. `revision`, `updated_at`, `fingerprint` và `synced_fingerprint` là trạng thái/theo dõi phiên bản hiện hành, không tự tạo lịch sử bất biến.

Nguồn giải thích nghiệp vụ: [backend/app/services/personalization.py](../backend/app/services/personalization.py), [backend/app/services/design_intent.py](../backend/app/services/design_intent.py), [backend/app/services/atelier_recommendation.py](../backend/app/services/atelier_recommendation.py), [backend/app/services/atelier_generation.py](../backend/app/services/atelier_generation.py), [shared/conversation.py](../shared/conversation.py), [AI/rag/conversation_service.py](../AI/rag/conversation_service.py), [backend/app/services/dashboard.py](../backend/app/services/dashboard.py), [backend/app/services/ai_admin_business.py](../backend/app/services/ai_admin_business.py), [backend/app/services/ai_inventory_tools.py](../backend/app/services/ai_inventory_tools.py), [backend/app/services/ai_order_tools.py](../backend/app/services/ai_order_tools.py), [backend/app/services/admin_customers.py](../backend/app/services/admin_customers.py). Các file này chỉ được đọc, không gọi các service.

## 5. Quan hệ giữa các bảng

Bảng dưới liệt kê đủ **39 FK vật lý**, kể cả FK ghép. Quan hệ mô tả từ bảng đích (cha) đến bảng nguồn (con): `1 → 0..N` nghĩa là mỗi bản ghi cha có thể có nhiều bản ghi con; `1 → 0..1` khi bộ cột FK ở con có PK/UNIQUE bảo đảm tối đa một. FK nullable cho phép bản ghi con chưa có cha. Quan hệ qua nội dung JSON hoặc `graph_key` tới Neo4j là quan hệ ứng dụng, không phải FK PostgreSQL.

| FK | Nguồn (con) | Đích (cha) | Cha → con | FK nullable | ON DELETE | ON UPDATE |
| --- | --- | --- | --- | --- | --- | --- |
| `atelier_briefs_user_id_fkey` | `atelier_briefs(user_id)` | `users(id)` | 1 → 0..1 | Không | CASCADE | NO ACTION |
| `atelier_design_intents_reference_product_id_fkey` | `atelier_design_intents(reference_product_id)` | `products(id)` | 1 → 0..N | Có | SET NULL | NO ACTION |
| `atelier_design_intents_user_id_fkey` | `atelier_design_intents(user_id)` | `users(id)` | 1 → 0..1 | Không | CASCADE | NO ACTION |
| `atelier_profiles_user_id_fkey` | `atelier_profiles(user_id)` | `users(id)` | 1 → 0..1 | Có | SET NULL | NO ACTION |
| `campaign_recipients_campaign_id_fkey` | `campaign_recipients(campaign_id)` | `marketing_campaigns(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `campaign_recipients_user_id_fkey` | `campaign_recipients(user_id)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `cart_items_cart_id_fkey` | `cart_items(cart_id)` | `carts(id)` | 1 → 0..N | Không | CASCADE | NO ACTION |
| `cart_items_product_id_fkey` | `cart_items(product_id)` | `products(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `carts_user_id_fkey` | `carts(user_id)` | `users(id)` | 1 → 0..1 | Không | CASCADE | NO ACTION |
| `coupon_usages_coupon_id_fkey` | `coupon_usages(coupon_id)` | `coupons(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `coupon_usages_order_id_fkey` | `coupon_usages(order_id)` | `orders(id)` | 1 → 0..1 | Không | RESTRICT | NO ACTION |
| `coupon_usages_user_id_fkey` | `coupon_usages(user_id)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `loyalty_accounts_user_id_fkey` | `loyalty_accounts(user_id)` | `users(id)` | 1 → 0..1 | Không | RESTRICT | NO ACTION |
| `loyalty_tier_milestones_user_id_fkey` | `loyalty_tier_milestones(user_id)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `loyalty_transactions_order_id_user_id_fkey` | `loyalty_transactions(order_id, user_id)` | `orders(id, user_id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `loyalty_transactions_user_id_fkey` | `loyalty_transactions(user_id)` | `loyalty_accounts(user_id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `marketing_campaigns_coupon_id_fkey` | `marketing_campaigns(coupon_id)` | `coupons(id)` | 1 → 0..N | Có | RESTRICT | NO ACTION |
| `marketing_campaigns_created_by_fkey` | `marketing_campaigns(created_by)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `order_items_order_id_fkey` | `order_items(order_id)` | `orders(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `order_items_product_id_fkey` | `order_items(product_id)` | `products(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `fk_orders_coupon_id` | `orders(coupon_id)` | `coupons(id)` | 1 → 0..N | Có | RESTRICT | NO ACTION |
| `orders_user_id_fkey` | `orders(user_id)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `password_reset_tokens_user_id_fkey` | `password_reset_tokens(user_id)` | `users(id)` | 1 → 0..N | Không | CASCADE | NO ACTION |
| `payment_transactions_confirmed_by_fkey` | `payment_transactions(confirmed_by)` | `users(id)` | 1 → 0..N | Có | RESTRICT | NO ACTION |
| `payment_transactions_order_id_fkey` | `payment_transactions(order_id)` | `orders(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `product_attribute_reviews_product_id_fkey` | `product_attribute_reviews(product_id)` | `products(id)` | 1 → 0..N | Không | CASCADE | NO ACTION |
| `product_attribute_reviews_reviewed_by_fkey` | `product_attribute_reviews(reviewed_by)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `product_reviews_product_id_fkey` | `product_reviews(product_id)` | `products(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `product_reviews_user_id_fkey` | `product_reviews(user_id)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `products_brand_id_fkey` | `products(brand_id)` | `brands(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `products_category_id_fkey` | `products(category_id)` | `categories(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `products_collection_id_fkey` | `products(collection_id)` | `collections(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `products_gemstone_id_fkey` | `products(gemstone_id)` | `gemstones(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `products_material_id_fkey` | `products(material_id)` | `materials(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `sepay_webhooks_order_id_fkey` | `sepay_webhooks(order_id)` | `orders(id)` | 1 → 0..N | Có | RESTRICT | NO ACTION |
| `user_sessions_user_id_fkey` | `user_sessions(user_id)` | `users(id)` | 1 → 0..N | Không | CASCADE | NO ACTION |
| `users_role_id_fkey` | `users(role_id)` | `roles(id)` | 1 → 0..N | Không | NO ACTION | NO ACTION |
| `wishlist_items_product_id_fkey` | `wishlist_items(product_id)` | `products(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |
| `wishlist_items_user_id_fkey` | `wishlist_items(user_id)` | `users(id)` | 1 → 0..N | Không | RESTRICT | NO ACTION |

Mọi FK hiện tại đều `NOT DEFERRABLE`, `INITIALLY IMMEDIATE` và đã validated. `RESTRICT`/`NO ACTION` chặn việc xóa cha khi còn bản ghi tham chiếu theo quy tắc PostgreSQL; `CASCADE` xóa con; `SET NULL` giữ con và bỏ liên kết. Quan hệ không có FK đáng chú ý: `product_index_jobs.product_id → products.id` chỉ là liên kết logic; `contact_messages` và `order_code_counters` không có FK; `atelier_profiles.graph_key` liên kết projection ngoài PostgreSQL.

```mermaid
erDiagram
    users ||--o| atelier_briefs : user_id
    users ||--o| atelier_design_intents : user_id
    users |o--o| atelier_profiles : user_id_nullable
    products |o--o{ atelier_design_intents : reference_product_id_nullable
    users ||--o{ wishlist_items : user_id
    products ||--o{ wishlist_items : product_id
    users ||--o{ orders : user_id
    orders ||--o{ order_items : order_id
    products ||--o{ order_items : product_id
    products ||--o{ product_attribute_reviews : product_id
    users ||--o{ product_attribute_reviews : reviewed_by
```

Sơ đồ chỉ minh họa nhánh Atelier/recommendation; bảng FK phía trên là danh sách quan hệ đầy đủ. Không vẽ đường FK từ outbox sang products vì database không có ràng buộc đó.

## 6. Chi tiết schema thực tế từng bảng

Kiểu dữ liệu và default giữ theo PostgreSQL catalog (`format_type`, `pg_get_expr`). `Nullable = Có` nghĩa là chấp nhận SQL NULL; `—` ở default nghĩa là không có server default. Ký hiệu PK/FK/UQ/U-INDEX trên từng cột chỉ việc **tham gia** ràng buộc/index; với khóa ghép không có nghĩa từng cột tự nó duy nhất. `U-INDEX` chỉ unique index độc lập, cần đọc predicate nếu có. Tên, thứ tự cột và ON DELETE/ON UPDATE được ghi trong định nghĩa constraint. Các index PK/UQ được ghi đầy đủ dù PostgreSQL tự tạo chúng.

### 6.1. `public.alembic_version`

Bảng metadata của Alembic; không có SQLAlchemy model nghiệp vụ. Chỉ đọc giá trị revision `20261201_0018` để đối chiếu version schema.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `version_num` | `character varying(32)` | Không | — | PK: `alembic_version_pkc` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `alembic_version_pkc` | PK | `PRIMARY KEY (version_num)` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint alembic_version_pkc
CREATE UNIQUE INDEX alembic_version_pkc ON public.alembic_version USING btree (version_num);
```

### 6.2. `public.atelier_briefs`

Model: `DesignBrief` — [backend/app/models/personalization.py](../backend/app/models/personalization.py). Migration tạo bảng: `20261201_0017`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `user_id` | `integer` | Không | — | PK: `atelier_briefs_pkey`; FK: `atelier_briefs_user_id_fkey` |
| 2 | `preferences` | `json` | Không | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `atelier_briefs_pkey` | PK | `PRIMARY KEY (user_id)` |
| `atelier_briefs_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint atelier_briefs_pkey
CREATE UNIQUE INDEX atelier_briefs_pkey ON public.atelier_briefs USING btree (user_id);
```

### 6.3. `public.atelier_design_intents`

Model: `DesignIntent` — [backend/app/models/design_intent.py](../backend/app/models/design_intent.py). Migration tạo bảng: `20261201_0018`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `user_id` | `integer` | Không | — | PK: `atelier_design_intents_pkey`; FK: `atelier_design_intents_user_id_fkey` |
| 2 | `document` | `json` | Có | — | — |
| 3 | `reference_product_id` | `integer` | Có | — | FK: `atelier_design_intents_reference_product_id_fkey` |
| 4 | `revision` | `integer` | Không | — | — |
| 5 | `updated_at` | `timestamp with time zone` | Không | `now()` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `atelier_design_intents_pkey` | PK | `PRIMARY KEY (user_id)` |
| `atelier_design_intents_reference_product_id_fkey` | FK | `FOREIGN KEY (reference_product_id) REFERENCES products(id) ON DELETE SET NULL` |
| `atelier_design_intents_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE` |
| `ck_atelier_intent_revision` | CHECK | `CHECK (revision >= 1)` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint atelier_design_intents_pkey
CREATE UNIQUE INDEX atelier_design_intents_pkey ON public.atelier_design_intents USING btree (user_id);
```

### 6.4. `public.atelier_profiles`

Model: `PreferenceProfile` — [backend/app/models/personalization.py](../backend/app/models/personalization.py). Migration tạo bảng: `20261201_0017`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `graph_key` | `character varying(36)` | Không | — | PK: `atelier_profiles_pkey` |
| 2 | `user_id` | `integer` | Có | — | FK: `atelier_profiles_user_id_fkey`; UQ: `atelier_profiles_user_id_key` |
| 3 | `payload` | `json` | Không | — | — |
| 4 | `fingerprint` | `character varying(64)` | Không | — | — |
| 5 | `generation` | `integer` | Không | — | — |
| 6 | `synced_fingerprint` | `character varying(64)` | Có | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `atelier_profiles_pkey` | PK | `PRIMARY KEY (graph_key)` |
| `atelier_profiles_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL` |
| `atelier_profiles_user_id_key` | UNIQUE | `UNIQUE (user_id)` |
| `ck_atelier_generation` | CHECK | `CHECK (generation >= 1)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint atelier_profiles_pkey
CREATE UNIQUE INDEX atelier_profiles_pkey ON public.atelier_profiles USING btree (graph_key);
-- Index của constraint atelier_profiles_user_id_key
CREATE UNIQUE INDEX atelier_profiles_user_id_key ON public.atelier_profiles USING btree (user_id);
```

### 6.5. `public.brands`

Model: `Brand` — [backend/app/models/brand.py](../backend/app/models/brand.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | — | PK: `brands_pkey` |
| 2 | `name` | `character varying(150)` | Không | — | UQ: `brands_name_key` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `brands_name_key` | UNIQUE | `UNIQUE (name)` |
| `brands_pkey` | PK | `PRIMARY KEY (id)` |
| `ck_brands_id_positive` | CHECK | `CHECK (id > 0)` |
| `ck_brands_name_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM name)) > 0)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint brands_name_key
CREATE UNIQUE INDEX brands_name_key ON public.brands USING btree (name);
-- Index của constraint brands_pkey
CREATE UNIQUE INDEX brands_pkey ON public.brands USING btree (id);
```

### 6.6. `public.campaign_recipients`

Model: `CampaignRecipient` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py). Migration tạo bảng: `20261130_0015`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('campaign_recipients_id_seq'::regclass)` | PK: `campaign_recipients_pkey` |
| 2 | `campaign_id` | `integer` | Không | — | FK: `campaign_recipients_campaign_id_fkey`; UQ: `uq_campaign_recipient` |
| 3 | `user_id` | `integer` | Không | — | FK: `campaign_recipients_user_id_fkey`; UQ: `uq_campaign_recipient` |
| 4 | `delivery_status` | `character varying(10)` | Không | `'pending'::character varying` | — |
| 5 | `attempt_count` | `integer` | Không | `0` | — |
| 6 | `sent_at` | `timestamp with time zone` | Có | — | — |
| 7 | `last_error` | `character varying(100)` | Có | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `campaign_recipients_campaign_id_fkey` | FK | `FOREIGN KEY (campaign_id) REFERENCES marketing_campaigns(id) ON DELETE RESTRICT` |
| `campaign_recipients_pkey` | PK | `PRIMARY KEY (id)` |
| `campaign_recipients_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT` |
| `ck_recipient_attempt` | CHECK | `CHECK (attempt_count >= 0 AND attempt_count <= 1)` |
| `ck_recipient_status` | CHECK | `CHECK (delivery_status::text = ANY (ARRAY['pending'::character varying, 'sending'::character varying, 'sent'::character varying, 'failed'::character varying, 'unknown'::character varying, 'skipped'::character varying]::text[]))` |
| `uq_campaign_recipient` | UNIQUE | `UNIQUE (campaign_id, user_id)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint campaign_recipients_pkey
CREATE UNIQUE INDEX campaign_recipients_pkey ON public.campaign_recipients USING btree (id);
-- Index độc lập
CREATE INDEX ix_campaign_recipients_campaign_id ON public.campaign_recipients USING btree (campaign_id);
-- Index của constraint uq_campaign_recipient
CREATE UNIQUE INDEX uq_campaign_recipient ON public.campaign_recipients USING btree (campaign_id, user_id);
```

### 6.7. `public.cart_items`

Model: `CartItem` — [backend/app/models/cart_item.py](../backend/app/models/cart_item.py). Migration tạo bảng: `20261016_0002`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('cart_items_id_seq'::regclass)` | PK: `cart_items_pkey` |
| 2 | `cart_id` | `integer` | Không | — | FK: `cart_items_cart_id_fkey`; UQ: `uq_cart_items_cart_product` |
| 3 | `product_id` | `integer` | Không | — | FK: `cart_items_product_id_fkey`; UQ: `uq_cart_items_cart_product` |
| 4 | `quantity` | `integer` | Không | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `cart_items_cart_id_fkey` | FK | `FOREIGN KEY (cart_id) REFERENCES carts(id) ON DELETE CASCADE` |
| `cart_items_pkey` | PK | `PRIMARY KEY (id)` |
| `cart_items_product_id_fkey` | FK | `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT` |
| `ck_cart_items_quantity_positive` | CHECK | `CHECK (quantity > 0)` |
| `uq_cart_items_cart_product` | UNIQUE | `UNIQUE (cart_id, product_id)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint cart_items_pkey
CREATE UNIQUE INDEX cart_items_pkey ON public.cart_items USING btree (id);
-- Index độc lập
CREATE INDEX ix_cart_items_product_id ON public.cart_items USING btree (product_id);
-- Index của constraint uq_cart_items_cart_product
CREATE UNIQUE INDEX uq_cart_items_cart_product ON public.cart_items USING btree (cart_id, product_id);
```

### 6.8. `public.carts`

Model: `Cart` — [backend/app/models/cart.py](../backend/app/models/cart.py). Migration tạo bảng: `20261016_0002`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('carts_id_seq'::regclass)` | PK: `carts_pkey` |
| 2 | `user_id` | `integer` | Không | — | FK: `carts_user_id_fkey`; UQ: `carts_user_id_key` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `carts_pkey` | PK | `PRIMARY KEY (id)` |
| `carts_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE` |
| `carts_user_id_key` | UNIQUE | `UNIQUE (user_id)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint carts_pkey
CREATE UNIQUE INDEX carts_pkey ON public.carts USING btree (id);
-- Index của constraint carts_user_id_key
CREATE UNIQUE INDEX carts_user_id_key ON public.carts USING btree (user_id);
```

### 6.9. `public.categories`

Model: `Category` — [backend/app/models/category.py](../backend/app/models/category.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | — | PK: `categories_pkey` |
| 2 | `name` | `character varying(150)` | Không | — | UQ: `categories_name_key` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `categories_name_key` | UNIQUE | `UNIQUE (name)` |
| `categories_pkey` | PK | `PRIMARY KEY (id)` |
| `ck_categories_id_positive` | CHECK | `CHECK (id > 0)` |
| `ck_categories_name_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM name)) > 0)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint categories_name_key
CREATE UNIQUE INDEX categories_name_key ON public.categories USING btree (name);
-- Index của constraint categories_pkey
CREATE UNIQUE INDEX categories_pkey ON public.categories USING btree (id);
```

### 6.10. `public.collections`

Model: `Collection` — [backend/app/models/collection.py](../backend/app/models/collection.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | — | PK: `collections_pkey` |
| 2 | `name` | `character varying(150)` | Không | — | UQ: `collections_name_key` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_collections_id_positive` | CHECK | `CHECK (id > 0)` |
| `ck_collections_name_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM name)) > 0)` |
| `collections_name_key` | UNIQUE | `UNIQUE (name)` |
| `collections_pkey` | PK | `PRIMARY KEY (id)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint collections_name_key
CREATE UNIQUE INDEX collections_name_key ON public.collections USING btree (name);
-- Index của constraint collections_pkey
CREATE UNIQUE INDEX collections_pkey ON public.collections USING btree (id);
```

### 6.11. `public.contact_messages`

Model: `ContactMessage` — [backend/app/models/contact_message.py](../backend/app/models/contact_message.py). Migration tạo bảng: `20261106_0007`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('contact_messages_id_seq'::regclass)` | PK: `contact_messages_pkey` |
| 2 | `full_name` | `character varying(150)` | Không | — | — |
| 3 | `email` | `character varying(254)` | Không | — | — |
| 4 | `topic` | `character varying(100)` | Không | — | — |
| 5 | `message` | `character varying(1500)` | Không | — | — |
| 6 | `status` | `character varying(20)` | Không | `'new'::character varying` | — |
| 7 | `created_at` | `timestamp with time zone` | Không | `now()` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_contact_message_length` | CHECK | `CHECK (length(TRIM(BOTH FROM message)) >= 10 AND length(TRIM(BOTH FROM message)) <= 1500)` |
| `ck_contact_status` | CHECK | `CHECK (status::text = ANY (ARRAY['new'::character varying::text, 'in_progress'::character varying::text, 'closed'::character varying::text]))` |
| `contact_messages_pkey` | PK | `PRIMARY KEY (id)` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint contact_messages_pkey
CREATE UNIQUE INDEX contact_messages_pkey ON public.contact_messages USING btree (id);
```

### 6.12. `public.coupon_usages`

Model: `CouponUsage` — [backend/app/models/coupon.py](../backend/app/models/coupon.py). Migration tạo bảng: `20261023_0006`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('coupon_usages_id_seq'::regclass)` | PK: `coupon_usages_pkey` |
| 2 | `coupon_id` | `integer` | Không | — | FK: `coupon_usages_coupon_id_fkey`; U-INDEX: `uq_coupon_usages_active_customer` |
| 3 | `user_id` | `integer` | Không | — | FK: `coupon_usages_user_id_fkey`; U-INDEX: `uq_coupon_usages_active_customer`; U-INDEX: `uq_member_benefit_daily` |
| 4 | `order_id` | `integer` | Không | — | FK: `coupon_usages_order_id_fkey`; UQ: `coupon_usages_order_id_key` |
| 5 | `status` | `character varying(10)` | Không | — | — |
| 6 | `created_at` | `timestamp with time zone` | Không | `now()` | — |
| 7 | `returned_at` | `timestamp with time zone` | Có | — | — |
| 8 | `benefit_day` | `date` | Có | — | U-INDEX: `uq_member_benefit_daily` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_coupon_usages_return` | CHECK | `CHECK (status::text = 'active'::text AND returned_at IS NULL OR status::text = 'returned'::text AND returned_at IS NOT NULL)` |
| `ck_coupon_usages_status` | CHECK | `CHECK (status::text = ANY (ARRAY['active'::character varying::text, 'returned'::character varying::text]))` |
| `coupon_usages_coupon_id_fkey` | FK | `FOREIGN KEY (coupon_id) REFERENCES coupons(id) ON DELETE RESTRICT` |
| `coupon_usages_order_id_fkey` | FK | `FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE RESTRICT` |
| `coupon_usages_order_id_key` | UNIQUE | `UNIQUE (order_id)` |
| `coupon_usages_pkey` | PK | `PRIMARY KEY (id)` |
| `coupon_usages_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT` |

**Indexes thực tế** — 4 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint coupon_usages_order_id_key
CREATE UNIQUE INDEX coupon_usages_order_id_key ON public.coupon_usages USING btree (order_id);
-- Index của constraint coupon_usages_pkey
CREATE UNIQUE INDEX coupon_usages_pkey ON public.coupon_usages USING btree (id);
-- Index độc lập; UNIQUE
CREATE UNIQUE INDEX uq_coupon_usages_active_customer ON public.coupon_usages USING btree (coupon_id, user_id) WHERE (((status)::text = 'active'::text) AND (benefit_day IS NULL));
-- Index độc lập; UNIQUE
CREATE UNIQUE INDEX uq_member_benefit_daily ON public.coupon_usages USING btree (user_id, benefit_day) WHERE (((status)::text = 'active'::text) AND (benefit_day IS NOT NULL));
```

### 6.13. `public.coupons`

Model: `Coupon` — [backend/app/models/coupon.py](../backend/app/models/coupon.py). Migration tạo bảng: `20261023_0006`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('coupons_id_seq'::regclass)` | PK: `coupons_pkey` |
| 2 | `code` | `character varying(24)` | Không | — | UQ: `coupons_code_key` |
| 3 | `discount_type` | `character varying(10)` | Không | — | — |
| 4 | `discount_value` | `numeric(38,2)` | Không | — | — |
| 5 | `max_discount_vnd` | `numeric(38,2)` | Có | — | — |
| 6 | `min_order_vnd` | `numeric(38,2)` | Không | — | — |
| 7 | `usage_limit` | `integer` | Có | — | — |
| 8 | `used_count` | `integer` | Không | `0` | — |
| 9 | `starts_at` | `timestamp with time zone` | Không | — | — |
| 10 | `ends_at` | `timestamp with time zone` | Không | — | — |
| 11 | `is_active` | `boolean` | Không | — | — |
| 12 | `description` | `character varying(500)` | Có | — | — |
| 13 | `created_at` | `timestamp with time zone` | Không | `now()` | — |
| 14 | `updated_at` | `timestamp with time zone` | Không | `now()` | — |
| 15 | `target_tier` | `character varying(10)` | Không | `'all'::character varying` | — |
| 16 | `member_benefit` | `boolean` | Không | `false` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_coupon_tier` | CHECK | `CHECK (target_tier::text = ANY (ARRAY['all'::character varying, 'member'::character varying, 'vip'::character varying, 'pro'::character varying]::text[]))` |
| `ck_coupons_amounts` | CHECK | `CHECK (min_order_vnd >= 0::numeric AND (max_discount_vnd IS NULL OR max_discount_vnd > 0::numeric))` |
| `ck_coupons_code` | CHECK | `CHECK (code::text = upper(TRIM(BOTH FROM code)) AND length(code::text) >= 3 AND length(code::text) <= 24)` |
| `ck_coupons_dates` | CHECK | `CHECK (starts_at < ends_at)` |
| `ck_coupons_type` | CHECK | `CHECK (discount_type::text = ANY (ARRAY['fixed'::character varying::text, 'percent'::character varying::text]))` |
| `ck_coupons_usage` | CHECK | `CHECK (used_count >= 0 AND (usage_limit IS NULL OR usage_limit > 0 AND used_count <= usage_limit))` |
| `ck_coupons_value` | CHECK | `CHECK (discount_value > 0::numeric AND (discount_type::text <> 'percent'::text OR discount_value <= 100::numeric))` |
| `coupons_code_key` | UNIQUE | `UNIQUE (code)` |
| `coupons_pkey` | PK | `PRIMARY KEY (id)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint coupons_code_key
CREATE UNIQUE INDEX coupons_code_key ON public.coupons USING btree (code);
-- Index của constraint coupons_pkey
CREATE UNIQUE INDEX coupons_pkey ON public.coupons USING btree (id);
```

### 6.14. `public.gemstones`

Model: `Gemstone` — [backend/app/models/gemstone.py](../backend/app/models/gemstone.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | — | PK: `gemstones_pkey` |
| 2 | `name` | `character varying(150)` | Không | — | UQ: `gemstones_name_key` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_gemstones_id_positive` | CHECK | `CHECK (id > 0)` |
| `ck_gemstones_name_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM name)) > 0)` |
| `gemstones_name_key` | UNIQUE | `UNIQUE (name)` |
| `gemstones_pkey` | PK | `PRIMARY KEY (id)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint gemstones_name_key
CREATE UNIQUE INDEX gemstones_name_key ON public.gemstones USING btree (name);
-- Index của constraint gemstones_pkey
CREATE UNIQUE INDEX gemstones_pkey ON public.gemstones USING btree (id);
```

### 6.15. `public.loyalty_accounts`

Model: `LoyaltyAccount` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py). Migration tạo bảng: `20261130_0015`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `user_id` | `integer` | Không | — | PK: `loyalty_accounts_pkey`; FK: `loyalty_accounts_user_id_fkey` |
| 2 | `total_points` | `numeric(50,0)` | Không | `'0'::numeric` | — |
| 3 | `updated_at` | `timestamp with time zone` | Không | `now()` | — |
| 4 | `available_points` | `numeric(50,0)` | Không | `'0'::numeric` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_loyalty_available` | CHECK | `CHECK (available_points >= 0::numeric)` |
| `ck_loyalty_balance` | CHECK | `CHECK (total_points >= 0::numeric)` |
| `loyalty_accounts_pkey` | PK | `PRIMARY KEY (user_id)` |
| `loyalty_accounts_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint loyalty_accounts_pkey
CREATE UNIQUE INDEX loyalty_accounts_pkey ON public.loyalty_accounts USING btree (user_id);
```

### 6.16. `public.loyalty_tier_milestones`

Model: `LoyaltyTierMilestone` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py). Migration tạo bảng: `20261130_0016`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `user_id` | `integer` | Không | — | PK: `loyalty_tier_milestones_pkey`; FK: `loyalty_tier_milestones_user_id_fkey` |
| 2 | `tier` | `character varying(10)` | Không | — | PK: `loyalty_tier_milestones_pkey` |
| 3 | `created_at` | `timestamp with time zone` | Không | `now()` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_loyalty_milestone_tier` | CHECK | `CHECK (tier::text = ANY (ARRAY['vip'::character varying, 'pro'::character varying]::text[]))` |
| `loyalty_tier_milestones_pkey` | PK | `PRIMARY KEY (user_id, tier)` |
| `loyalty_tier_milestones_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint loyalty_tier_milestones_pkey
CREATE UNIQUE INDEX loyalty_tier_milestones_pkey ON public.loyalty_tier_milestones USING btree (user_id, tier);
```

### 6.17. `public.loyalty_transactions`

Model: `LoyaltyTransaction` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py). Migration tạo bảng: `20261130_0015`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('loyalty_transactions_id_seq'::regclass)` | PK: `loyalty_transactions_pkey` |
| 2 | `user_id` | `integer` | Không | — | FK: `loyalty_transactions_order_id_user_id_fkey`; FK: `loyalty_transactions_user_id_fkey` |
| 3 | `order_id` | `integer` | Không | — | FK: `loyalty_transactions_order_id_user_id_fkey`; UQ: `uq_loyalty_order_event` |
| 4 | `points_delta` | `numeric(50,0)` | Không | — | — |
| 5 | `event_type` | `character varying(10)` | Không | — | UQ: `uq_loyalty_order_event` |
| 6 | `created_at` | `timestamp with time zone` | Không | `now()` | — |
| 7 | `qualifying_delta` | `numeric(50,0)` | Không | `'0'::numeric` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_loyalty_event` | CHECK | `CHECK (event_type::text = 'earn'::text AND points_delta >= 0::numeric AND qualifying_delta = points_delta OR event_type::text = 'reversal'::text AND points_delta <= 0::numeric AND qualifying_delta = points_delta OR event_type::text = 'redeem'::text AND points_delta < 0::numeric AND qualifying_delta = 0::numeric OR event_type::text = 'release'::text AND points_delta > 0::numeric AND qualifying_delta = 0::numeric)` |
| `loyalty_transactions_order_id_user_id_fkey` | FK | `FOREIGN KEY (order_id, user_id) REFERENCES orders(id, user_id) ON DELETE RESTRICT` |
| `loyalty_transactions_pkey` | PK | `PRIMARY KEY (id)` |
| `loyalty_transactions_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES loyalty_accounts(user_id) ON DELETE RESTRICT` |
| `uq_loyalty_order_event` | UNIQUE | `UNIQUE (order_id, event_type)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_loyalty_transactions_user_id ON public.loyalty_transactions USING btree (user_id);
-- Index của constraint loyalty_transactions_pkey
CREATE UNIQUE INDEX loyalty_transactions_pkey ON public.loyalty_transactions USING btree (id);
-- Index của constraint uq_loyalty_order_event
CREATE UNIQUE INDEX uq_loyalty_order_event ON public.loyalty_transactions USING btree (order_id, event_type);
```

### 6.18. `public.marketing_campaigns`

Model: `MarketingCampaign` — [backend/app/models/loyalty.py](../backend/app/models/loyalty.py). Migration tạo bảng: `20261130_0015`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('marketing_campaigns_id_seq'::regclass)` | PK: `marketing_campaigns_pkey` |
| 2 | `campaign_name` | `character varying(150)` | Không | — | — |
| 3 | `target_tier` | `character varying(10)` | Không | — | — |
| 4 | `coupon_id` | `integer` | Có | — | FK: `marketing_campaigns_coupon_id_fkey` |
| 5 | `subject` | `character varying(200)` | Không | — | — |
| 6 | `content` | `text` | Không | — | — |
| 7 | `status` | `character varying(20)` | Không | `'draft'::character varying` | — |
| 8 | `created_by` | `integer` | Không | — | FK: `marketing_campaigns_created_by_fkey` |
| 9 | `created_at` | `timestamp with time zone` | Không | `now()` | — |
| 10 | `sent_at` | `timestamp with time zone` | Có | — | — |
| 11 | `next_send_at` | `timestamp with time zone` | Có | — | — |
| 12 | `automatic_tier` | `character varying(10)` | Có | — | UQ: `uq_marketing_campaigns_automatic_tier` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_campaign_kind` | CHECK | `CHECK (automatic_tier IS NULL AND coupon_id IS NOT NULL OR automatic_tier IS NOT NULL AND (automatic_tier::text = ANY (ARRAY['vip'::character varying, 'pro'::character varying]::text[])) AND automatic_tier::text = target_tier::text AND coupon_id IS NULL)` |
| `ck_campaign_status` | CHECK | `CHECK (status::text = ANY (ARRAY['draft'::character varying, 'queued'::character varying, 'completed'::character varying]::text[]))` |
| `ck_campaign_tier` | CHECK | `CHECK (target_tier::text = ANY (ARRAY['all'::character varying, 'member'::character varying, 'vip'::character varying, 'pro'::character varying]::text[]))` |
| `marketing_campaigns_coupon_id_fkey` | FK | `FOREIGN KEY (coupon_id) REFERENCES coupons(id) ON DELETE RESTRICT` |
| `marketing_campaigns_created_by_fkey` | FK | `FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE RESTRICT` |
| `marketing_campaigns_pkey` | PK | `PRIMARY KEY (id)` |
| `uq_marketing_campaigns_automatic_tier` | UNIQUE | `UNIQUE (automatic_tier)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint marketing_campaigns_pkey
CREATE UNIQUE INDEX marketing_campaigns_pkey ON public.marketing_campaigns USING btree (id);
-- Index của constraint uq_marketing_campaigns_automatic_tier
CREATE UNIQUE INDEX uq_marketing_campaigns_automatic_tier ON public.marketing_campaigns USING btree (automatic_tier);
```

### 6.19. `public.materials`

Model: `Material` — [backend/app/models/material.py](../backend/app/models/material.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | — | PK: `materials_pkey` |
| 2 | `name` | `character varying(150)` | Không | — | UQ: `materials_name_key` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_materials_id_positive` | CHECK | `CHECK (id > 0)` |
| `ck_materials_name_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM name)) > 0)` |
| `materials_name_key` | UNIQUE | `UNIQUE (name)` |
| `materials_pkey` | PK | `PRIMARY KEY (id)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint materials_name_key
CREATE UNIQUE INDEX materials_name_key ON public.materials USING btree (name);
-- Index của constraint materials_pkey
CREATE UNIQUE INDEX materials_pkey ON public.materials USING btree (id);
```

### 6.20. `public.order_code_counters`

Model: `OrderCodeCounter` — [backend/app/models/order.py](../backend/app/models/order.py). Migration tạo bảng: `20261129_0012`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `day` | `date` | Không | — | PK: `order_code_counters_pkey` |
| 2 | `last_value` | `integer` | Không | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_order_code_counter_range` | CHECK | `CHECK (last_value >= 1 AND last_value <= 9999)` |
| `order_code_counters_pkey` | PK | `PRIMARY KEY (day)` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint order_code_counters_pkey
CREATE UNIQUE INDEX order_code_counters_pkey ON public.order_code_counters USING btree (day);
```

### 6.21. `public.order_items`

Model: `OrderItem` — [backend/app/models/order_item.py](../backend/app/models/order_item.py). Migration tạo bảng: `20261016_0003`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('order_items_id_seq'::regclass)` | PK: `order_items_pkey` |
| 2 | `order_id` | `integer` | Không | — | FK: `order_items_order_id_fkey`; UQ: `uq_order_items_order_product` |
| 3 | `product_id` | `integer` | Không | — | FK: `order_items_product_id_fkey`; UQ: `uq_order_items_order_product` |
| 4 | `sku` | `character varying(50)` | Không | — | — |
| 5 | `product_name` | `character varying(255)` | Không | — | — |
| 6 | `quantity` | `integer` | Không | — | — |
| 7 | `unit_price_vnd` | `numeric(18,2)` | Không | — | — |
| 8 | `line_total_vnd` | `numeric(38,2)` | Không | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_order_items_amounts` | CHECK | `CHECK (unit_price_vnd >= 0::numeric AND line_total_vnd = (unit_price_vnd * quantity::numeric))` |
| `ck_order_items_quantity` | CHECK | `CHECK (quantity > 0)` |
| `order_items_order_id_fkey` | FK | `FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE RESTRICT` |
| `order_items_pkey` | PK | `PRIMARY KEY (id)` |
| `order_items_product_id_fkey` | FK | `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT` |
| `uq_order_items_order_product` | UNIQUE | `UNIQUE (order_id, product_id)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_order_items_product_id ON public.order_items USING btree (product_id);
-- Index của constraint order_items_pkey
CREATE UNIQUE INDEX order_items_pkey ON public.order_items USING btree (id);
-- Index của constraint uq_order_items_order_product
CREATE UNIQUE INDEX uq_order_items_order_product ON public.order_items USING btree (order_id, product_id);
```

### 6.22. `public.orders`

Model: `Order` — [backend/app/models/order.py](../backend/app/models/order.py). Migration tạo bảng: `20261016_0003`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('orders_id_seq'::regclass)` | PK: `orders_pkey`; UQ: `uq_orders_id_user` |
| 2 | `code` | `character varying(40)` | Không | — | UQ: `orders_code_key` |
| 3 | `user_id` | `integer` | Không | — | FK: `orders_user_id_fkey`; UQ: `uq_orders_id_user` |
| 4 | `recipient_name` | `character varying(150)` | Không | — | — |
| 5 | `phone` | `character varying(10)` | Không | — | — |
| 6 | `address` | `character varying(1000)` | Không | — | — |
| 7 | `status` | `character varying(20)` | Không | — | — |
| 8 | `payment_status` | `character varying(20)` | Không | — | — |
| 9 | `stock_restored` | `boolean` | Không | — | — |
| 10 | `subtotal_vnd` | `numeric(38,2)` | Không | — | — |
| 11 | `shipping_vnd` | `numeric(38,2)` | Không | — | — |
| 12 | `discount_vnd` | `numeric(38,2)` | Không | — | — |
| 13 | `total_vnd` | `numeric(38,2)` | Không | — | — |
| 14 | `created_at` | `timestamp with time zone` | Không | `now()` | — |
| 15 | `updated_at` | `timestamp with time zone` | Không | `now()` | — |
| 16 | `payment_method` | `character varying(20)` | Không | `'cod'::character varying` | — |
| 17 | `coupon_id` | `integer` | Có | — | FK: `fk_orders_coupon_id` |
| 18 | `coupon_code` | `character varying(24)` | Có | — | — |
| 19 | `points_discount_vnd` | `numeric(38,2)` | Không | `'0'::numeric` | — |
| 20 | `redeemed_points` | `numeric(50,0)` | Không | `'0'::numeric` | — |
| 21 | `earned_points` | `numeric(50,0)` | Không | `'0'::numeric` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_orders_amounts` | CHECK | `CHECK (subtotal_vnd >= 0::numeric AND shipping_vnd >= 0::numeric AND discount_vnd >= 0::numeric AND discount_vnd <= subtotal_vnd)` |
| `ck_orders_payment_method` | CHECK | `CHECK (payment_method::text = ANY (ARRAY['cod'::character varying, 'vnpay'::character varying, 'sepay'::character varying]::text[]))` |
| `ck_orders_payment_status` | CHECK | `CHECK (payment_status::text = ANY (ARRAY['unpaid'::character varying::text, 'paid'::character varying::text, 'refunded'::character varying::text]))` |
| `ck_orders_points` | CHECK | `CHECK (redeemed_points >= 0::numeric AND points_discount_vnd = (redeemed_points * 100::numeric) AND points_discount_vnd <= ((subtotal_vnd - discount_vnd) * 0.20) AND earned_points >= 0::numeric)` |
| `ck_orders_status` | CHECK | `CHECK (status::text = ANY (ARRAY['pending'::character varying::text, 'confirmed'::character varying::text, 'packing'::character varying::text, 'shipping'::character varying::text, 'delivered'::character varying::text, 'cancelled'::character varying::text]))` |
| `ck_orders_stock_restored` | CHECK | `CHECK (status::text = 'cancelled'::text AND stock_restored OR status::text <> 'cancelled'::text AND NOT stock_restored)` |
| `ck_orders_total` | CHECK | `CHECK (total_vnd = (subtotal_vnd + shipping_vnd - discount_vnd - points_discount_vnd))` |
| `fk_orders_coupon_id` | FK | `FOREIGN KEY (coupon_id) REFERENCES coupons(id) ON DELETE RESTRICT` |
| `orders_code_key` | UNIQUE | `UNIQUE (code)` |
| `orders_pkey` | PK | `PRIMARY KEY (id)` |
| `orders_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT` |
| `uq_orders_id_user` | UNIQUE | `UNIQUE (id, user_id)` |

**Indexes thực tế** — 4 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_orders_user_id ON public.orders USING btree (user_id);
-- Index của constraint orders_code_key
CREATE UNIQUE INDEX orders_code_key ON public.orders USING btree (code);
-- Index của constraint orders_pkey
CREATE UNIQUE INDEX orders_pkey ON public.orders USING btree (id);
-- Index của constraint uq_orders_id_user
CREATE UNIQUE INDEX uq_orders_id_user ON public.orders USING btree (id, user_id);
```

### 6.23. `public.password_reset_tokens`

Model: `PasswordResetToken` — [backend/app/routers/password_reset.py](../backend/app/routers/password_reset.py). Migration tạo bảng: `20261121_0009`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('password_reset_tokens_id_seq'::regclass)` | PK: `password_reset_tokens_pkey` |
| 2 | `user_id` | `integer` | Không | — | FK: `password_reset_tokens_user_id_fkey` |
| 3 | `token_hash` | `character varying(64)` | Không | — | U-INDEX: `ix_password_reset_tokens_token_hash` |
| 4 | `expires_at` | `timestamp with time zone` | Không | — | — |
| 5 | `used_at` | `timestamp with time zone` | Có | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `password_reset_tokens_pkey` | PK | `PRIMARY KEY (id)` |
| `password_reset_tokens_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập; UNIQUE
CREATE UNIQUE INDEX ix_password_reset_tokens_token_hash ON public.password_reset_tokens USING btree (token_hash);
-- Index độc lập
CREATE INDEX ix_password_reset_tokens_user_id ON public.password_reset_tokens USING btree (user_id);
-- Index của constraint password_reset_tokens_pkey
CREATE UNIQUE INDEX password_reset_tokens_pkey ON public.password_reset_tokens USING btree (id);
```

### 6.24. `public.payment_transactions`

Model: `PaymentTransaction` — [backend/app/models/payment_transaction.py](../backend/app/models/payment_transaction.py). Migration tạo bảng: `20261016_0004`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('payment_transactions_id_seq'::regclass)` | PK: `payment_transactions_pkey` |
| 2 | `order_id` | `integer` | Không | — | FK: `payment_transactions_order_id_fkey`; UQ: `uq_payment_order_provider` |
| 3 | `provider` | `character varying(20)` | Không | — | UQ: `uq_payment_order_provider`; UQ: `uq_payment_provider_transaction` |
| 4 | `reference` | `character varying(100)` | Không | — | UQ: `payment_transactions_reference_key` |
| 5 | `amount_vnd` | `numeric(38,2)` | Không | — | — |
| 6 | `status` | `character varying(20)` | Không | — | — |
| 7 | `review_required` | `boolean` | Không | — | — |
| 8 | `provider_transaction_id` | `character varying(100)` | Có | — | UQ: `uq_payment_provider_transaction` |
| 9 | `response_code` | `character varying(2)` | Có | — | — |
| 10 | `provider_status` | `character varying(2)` | Có | — | — |
| 11 | `callback_digest` | `character varying(64)` | Có | — | — |
| 12 | `merchant_code` | `character varying(8)` | Có | — | — |
| 13 | `return_url` | `character varying(255)` | Có | — | — |
| 14 | `client_ip` | `character varying(45)` | Có | — | — |
| 15 | `expires_at` | `timestamp with time zone` | Có | — | — |
| 16 | `verified_at` | `timestamp with time zone` | Có | — | — |
| 17 | `confirmed_by` | `integer` | Có | — | FK: `payment_transactions_confirmed_by_fkey` |
| 18 | `created_at` | `timestamp with time zone` | Không | `now()` | — |
| 19 | `sepay_details` | `json` | Có | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_payment_amount` | CHECK | `CHECK (amount_vnd > 0::numeric)` |
| `ck_payment_status` | CHECK | `CHECK (status::text = ANY (ARRAY['pending'::character varying::text, 'succeeded'::character varying::text, 'failed'::character varying::text]))` |
| `payment_transactions_confirmed_by_fkey` | FK | `FOREIGN KEY (confirmed_by) REFERENCES users(id) ON DELETE RESTRICT` |
| `payment_transactions_order_id_fkey` | FK | `FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE RESTRICT` |
| `payment_transactions_pkey` | PK | `PRIMARY KEY (id)` |
| `payment_transactions_reference_key` | UNIQUE | `UNIQUE (reference)` |
| `uq_payment_order_provider` | UNIQUE | `UNIQUE (order_id, provider)` |
| `uq_payment_provider_transaction` | UNIQUE | `UNIQUE (provider, provider_transaction_id)` |

**Indexes thực tế** — 4 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint payment_transactions_pkey
CREATE UNIQUE INDEX payment_transactions_pkey ON public.payment_transactions USING btree (id);
-- Index của constraint payment_transactions_reference_key
CREATE UNIQUE INDEX payment_transactions_reference_key ON public.payment_transactions USING btree (reference);
-- Index của constraint uq_payment_order_provider
CREATE UNIQUE INDEX uq_payment_order_provider ON public.payment_transactions USING btree (order_id, provider);
-- Index của constraint uq_payment_provider_transaction
CREATE UNIQUE INDEX uq_payment_provider_transaction ON public.payment_transactions USING btree (provider, provider_transaction_id);
```

### 6.25. `public.product_attribute_reviews`

Model: `ProductAttributeReview` — [backend/app/models/product_attribute_review.py](../backend/app/models/product_attribute_review.py). Migration tạo bảng: `20261122_0010`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('product_attribute_reviews_id_seq'::regclass)` | PK: `product_attribute_reviews_pkey` |
| 2 | `product_id` | `integer` | Không | — | FK: `product_attribute_reviews_product_id_fkey`; UQ: `uq_product_review_attribute` |
| 3 | `label` | `character varying(16)` | Không | — | UQ: `uq_product_review_attribute` |
| 4 | `canonical_id` | `character varying(32)` | Không | — | UQ: `uq_product_review_attribute` |
| 5 | `source_reference` | `character varying(200)` | Không | — | — |
| 6 | `reviewed_by` | `integer` | Không | — | FK: `product_attribute_reviews_reviewed_by_fkey` |
| 7 | `reviewed_at` | `timestamp with time zone` | Không | — | — |
| 8 | `active` | `boolean` | Không | — | — |
| 9 | `version` | `integer` | Không | — | — |
| 10 | `review_log` | `json` | Không | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_attribute_review_source` | CHECK | `CHECK (length(TRIM(BOTH FROM source_reference)) > 0)` |
| `ck_attribute_review_version` | CHECK | `CHECK (version > 0)` |
| `ck_reviewed_attribute_canonical` | CHECK | `CHECK (label::text = 'Audience'::text AND (canonical_id::text = ANY (ARRAY['female'::character varying, 'male'::character varying, 'child_female'::character varying]::text[])) OR label::text = 'Style'::text AND (canonical_id::text = ANY (ARRAY['elegant'::character varying, 'minimalist'::character varying, 'refined'::character varying]::text[])))` |
| `product_attribute_reviews_pkey` | PK | `PRIMARY KEY (id)` |
| `product_attribute_reviews_product_id_fkey` | FK | `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE` |
| `product_attribute_reviews_reviewed_by_fkey` | FK | `FOREIGN KEY (reviewed_by) REFERENCES users(id) ON DELETE RESTRICT` |
| `uq_product_review_attribute` | UNIQUE | `UNIQUE (product_id, label, canonical_id)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_product_attribute_reviews_product_id ON public.product_attribute_reviews USING btree (product_id);
-- Index của constraint product_attribute_reviews_pkey
CREATE UNIQUE INDEX product_attribute_reviews_pkey ON public.product_attribute_reviews USING btree (id);
-- Index của constraint uq_product_review_attribute
CREATE UNIQUE INDEX uq_product_review_attribute ON public.product_attribute_reviews USING btree (product_id, label, canonical_id);
```

### 6.26. `public.product_index_jobs`

Model: `ProductIndexJob` — [backend/app/models/product_index_job.py](../backend/app/models/product_index_job.py). Migration tạo bảng: `20261118_0008`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `product_id` | `integer` | Không | — | PK: `product_index_jobs_pkey` |
| 2 | `generation` | `bigint` | Không | — | — |
| 3 | `delivered_generation` | `bigint` | Không | — | — |
| 4 | `status` | `character varying(12)` | Không | — | — |
| 5 | `attempts` | `integer` | Không | — | — |
| 6 | `next_attempt_at` | `timestamp with time zone` | Không | — | — |
| 7 | `dirty_since` | `timestamp with time zone` | Có | — | — |
| 8 | `lease_until` | `timestamp with time zone` | Có | — | — |
| 9 | `lease_token` | `character varying(32)` | Có | — | — |
| 10 | `last_error_type` | `character varying(100)` | Có | — | — |
| 11 | `completed_at` | `timestamp with time zone` | Có | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_index_job_generation` | CHECK | `CHECK (product_id > 0 AND generation > 0 AND delivered_generation >= 0 AND delivered_generation <= generation)` |
| `ck_index_job_lease` | CHECK | `CHECK (status::text = 'processing'::text AND lease_token IS NOT NULL AND lease_until IS NOT NULL OR status::text <> 'processing'::text AND lease_token IS NULL AND lease_until IS NULL)` |
| `ck_index_job_status` | CHECK | `CHECK ((status::text = ANY (ARRAY['pending'::character varying, 'processing'::character varying, 'done'::character varying, 'dead'::character varying]::text[])) AND attempts >= 0)` |
| `product_index_jobs_pkey` | PK | `PRIMARY KEY (product_id)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_product_index_jobs_lease_until ON public.product_index_jobs USING btree (lease_until);
-- Index độc lập
CREATE INDEX ix_product_index_jobs_next_attempt_at ON public.product_index_jobs USING btree (next_attempt_at);
-- Index của constraint product_index_jobs_pkey
CREATE UNIQUE INDEX product_index_jobs_pkey ON public.product_index_jobs USING btree (product_id);
```

### 6.27. `public.product_reviews`

Model: `ProductReview` — [backend/app/models/customer_content.py](../backend/app/models/customer_content.py). Migration tạo bảng: `20261017_0005`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('product_reviews_id_seq'::regclass)` | PK: `product_reviews_pkey` |
| 2 | `user_id` | `integer` | Không | — | FK: `product_reviews_user_id_fkey`; UQ: `uq_reviews_user_product` |
| 3 | `product_id` | `integer` | Không | — | FK: `product_reviews_product_id_fkey`; UQ: `uq_reviews_user_product` |
| 4 | `rating` | `integer` | Không | — | — |
| 5 | `comment` | `character varying(2000)` | Không | — | — |
| 6 | `created_at` | `timestamp with time zone` | Không | `now()` | — |
| 7 | `updated_at` | `timestamp with time zone` | Không | `now()` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_reviews_comment` | CHECK | `CHECK (length(TRIM(BOTH FROM comment)) >= 1 AND length(TRIM(BOTH FROM comment)) <= 2000)` |
| `ck_reviews_rating` | CHECK | `CHECK (rating >= 1 AND rating <= 5)` |
| `product_reviews_pkey` | PK | `PRIMARY KEY (id)` |
| `product_reviews_product_id_fkey` | FK | `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT` |
| `product_reviews_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT` |
| `uq_reviews_user_product` | UNIQUE | `UNIQUE (user_id, product_id)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_product_reviews_product_id ON public.product_reviews USING btree (product_id);
-- Index của constraint product_reviews_pkey
CREATE UNIQUE INDEX product_reviews_pkey ON public.product_reviews USING btree (id);
-- Index của constraint uq_reviews_user_product
CREATE UNIQUE INDEX uq_reviews_user_product ON public.product_reviews USING btree (user_id, product_id);
```

### 6.28. `public.products`

Model: `Product` — [backend/app/models/product.py](../backend/app/models/product.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | — | PK: `products_pkey` |
| 2 | `sku` | `character varying(50)` | Không | — | UQ: `products_sku_key` |
| 3 | `barcode` | `character varying(50)` | Không | — | UQ: `products_barcode_key` |
| 4 | `name` | `character varying(255)` | Không | — | — |
| 5 | `category_id` | `integer` | Không | — | FK: `products_category_id_fkey` |
| 6 | `brand_id` | `integer` | Không | — | FK: `products_brand_id_fkey` |
| 7 | `material_id` | `integer` | Không | — | FK: `products_material_id_fkey` |
| 8 | `gemstone_id` | `integer` | Không | — | FK: `products_gemstone_id_fkey` |
| 9 | `collection_id` | `integer` | Không | — | FK: `products_collection_id_fkey` |
| 10 | `weight` | `numeric(10,2)` | Không | — | — |
| 11 | `sale_price` | `numeric(18,2)` | Không | — | — |
| 12 | `wholesale_price` | `numeric(18,2)` | Không | — | — |
| 13 | `cost_price` | `numeric(18,2)` | Không | — | — |
| 14 | `stock` | `integer` | Không | — | — |
| 15 | `is_visible` | `boolean` | Không | `true` | — |
| 16 | `description` | `text` | Có | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `ck_products_barcode_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM barcode)) > 0)` |
| `ck_products_cost_price_nonnegative` | CHECK | `CHECK (cost_price >= 0::numeric)` |
| `ck_products_id_positive` | CHECK | `CHECK (id > 0)` |
| `ck_products_name_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM name)) > 0)` |
| `ck_products_sale_price_nonnegative` | CHECK | `CHECK (sale_price >= 0::numeric)` |
| `ck_products_sku_not_blank` | CHECK | `CHECK (length(TRIM(BOTH FROM sku)) > 0)` |
| `ck_products_stock_nonnegative` | CHECK | `CHECK (stock >= 0)` |
| `ck_products_weight_positive` | CHECK | `CHECK (weight > 0::numeric)` |
| `ck_products_wholesale_price_nonnegative` | CHECK | `CHECK (wholesale_price >= 0::numeric)` |
| `products_barcode_key` | UNIQUE | `UNIQUE (barcode)` |
| `products_brand_id_fkey` | FK | `FOREIGN KEY (brand_id) REFERENCES brands(id) ON DELETE RESTRICT` |
| `products_category_id_fkey` | FK | `FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE RESTRICT` |
| `products_collection_id_fkey` | FK | `FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE RESTRICT` |
| `products_gemstone_id_fkey` | FK | `FOREIGN KEY (gemstone_id) REFERENCES gemstones(id) ON DELETE RESTRICT` |
| `products_material_id_fkey` | FK | `FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE RESTRICT` |
| `products_pkey` | PK | `PRIMARY KEY (id)` |
| `products_sku_key` | UNIQUE | `UNIQUE (sku)` |

**Indexes thực tế** — 8 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_products_brand_id ON public.products USING btree (brand_id);
-- Index độc lập
CREATE INDEX ix_products_category_id ON public.products USING btree (category_id);
-- Index độc lập
CREATE INDEX ix_products_collection_id ON public.products USING btree (collection_id);
-- Index độc lập
CREATE INDEX ix_products_gemstone_id ON public.products USING btree (gemstone_id);
-- Index độc lập
CREATE INDEX ix_products_material_id ON public.products USING btree (material_id);
-- Index của constraint products_barcode_key
CREATE UNIQUE INDEX products_barcode_key ON public.products USING btree (barcode);
-- Index của constraint products_pkey
CREATE UNIQUE INDEX products_pkey ON public.products USING btree (id);
-- Index của constraint products_sku_key
CREATE UNIQUE INDEX products_sku_key ON public.products USING btree (sku);
```

### 6.29. `public.roles`

Model: `Role` — [backend/app/models/role.py](../backend/app/models/role.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('roles_id_seq'::regclass)` | PK: `roles_pkey` |
| 2 | `name` | `character varying(30)` | Không | — | UQ: `roles_name_key` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `roles_name_key` | UNIQUE | `UNIQUE (name)` |
| `roles_pkey` | PK | `PRIMARY KEY (id)` |

**Indexes thực tế** — 2 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint roles_name_key
CREATE UNIQUE INDEX roles_name_key ON public.roles USING btree (name);
-- Index của constraint roles_pkey
CREATE UNIQUE INDEX roles_pkey ON public.roles USING btree (id);
```

### 6.30. `public.sepay_webhooks`

Model: `SepayWebhook` — [backend/app/models/sepay_webhook.py](../backend/app/models/sepay_webhook.py). Migration tạo bảng: `20261129_0011`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `transaction_id` | `character varying(100)` | Không | — | PK: `sepay_webhooks_pkey` |
| 2 | `order_id` | `integer` | Có | — | FK: `sepay_webhooks_order_id_fkey` |
| 3 | `payload` | `json` | Không | — | — |
| 4 | `outcome` | `character varying(40)` | Không | — | — |
| 5 | `received_at` | `timestamp with time zone` | Không | `now()` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `sepay_webhooks_order_id_fkey` | FK | `FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE RESTRICT` |
| `sepay_webhooks_pkey` | PK | `PRIMARY KEY (transaction_id)` |

**Indexes thực tế** — 1 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index của constraint sepay_webhooks_pkey
CREATE UNIQUE INDEX sepay_webhooks_pkey ON public.sepay_webhooks USING btree (transaction_id);
```

### 6.31. `public.user_sessions`

Model: `UserSession` — [backend/app/models/user_session.py](../backend/app/models/user_session.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('user_sessions_id_seq'::regclass)` | PK: `user_sessions_pkey` |
| 2 | `user_id` | `integer` | Không | — | FK: `user_sessions_user_id_fkey` |
| 3 | `token_hash` | `character varying(64)` | Không | — | U-INDEX: `ix_user_sessions_token_hash` |
| 4 | `expires_at` | `timestamp with time zone` | Không | — | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `user_sessions_pkey` | PK | `PRIMARY KEY (id)` |
| `user_sessions_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập; UNIQUE
CREATE UNIQUE INDEX ix_user_sessions_token_hash ON public.user_sessions USING btree (token_hash);
-- Index độc lập
CREATE INDEX ix_user_sessions_user_id ON public.user_sessions USING btree (user_id);
-- Index của constraint user_sessions_pkey
CREATE UNIQUE INDEX user_sessions_pkey ON public.user_sessions USING btree (id);
```

### 6.32. `public.users`

Model: `User` — [backend/app/models/user.py](../backend/app/models/user.py). Migration tạo bảng: `20261015_0001`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('users_id_seq'::regclass)` | PK: `users_pkey` |
| 2 | `role_id` | `integer` | Không | — | FK: `users_role_id_fkey` |
| 3 | `full_name` | `character varying(150)` | Không | — | — |
| 4 | `email` | `character varying(255)` | Không | — | U-INDEX: `ix_users_email` |
| 5 | `phone` | `character varying(20)` | Có | — | — |
| 6 | `password_hash` | `character varying(255)` | Không | — | — |
| 7 | `is_active` | `boolean` | Không | — | — |
| 8 | `created_at` | `timestamp with time zone` | Không | — | — |
| 9 | `marketing_opt_in` | `boolean` | Không | `false` | — |
| 10 | `marketing_consented_at` | `timestamp with time zone` | Có | — | — |
| 11 | `marketing_token` | `character varying(64)` | Có | — | UQ: `uq_users_marketing_token` |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `uq_users_marketing_token` | UNIQUE | `UNIQUE (marketing_token)` |
| `users_pkey` | PK | `PRIMARY KEY (id)` |
| `users_role_id_fkey` | FK | `FOREIGN KEY (role_id) REFERENCES roles(id)` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập; UNIQUE
CREATE UNIQUE INDEX ix_users_email ON public.users USING btree (email);
-- Index của constraint uq_users_marketing_token
CREATE UNIQUE INDEX uq_users_marketing_token ON public.users USING btree (marketing_token);
-- Index của constraint users_pkey
CREATE UNIQUE INDEX users_pkey ON public.users USING btree (id);
```

### 6.33. `public.wishlist_items`

Model: `WishlistItem` — [backend/app/models/customer_content.py](../backend/app/models/customer_content.py). Migration tạo bảng: `20261017_0005`.

| # | Cột | Kiểu PostgreSQL | Nullable | Server default | Khóa / unique |
| --- | --- | --- | --- | --- | --- |
| 1 | `id` | `integer` | Không | `nextval('wishlist_items_id_seq'::regclass)` | PK: `wishlist_items_pkey` |
| 2 | `user_id` | `integer` | Không | — | UQ: `uq_wishlist_user_product`; FK: `wishlist_items_user_id_fkey` |
| 3 | `product_id` | `integer` | Không | — | UQ: `uq_wishlist_user_product`; FK: `wishlist_items_product_id_fkey` |
| 4 | `created_at` | `timestamp with time zone` | Không | `now()` | — |

**Ràng buộc thực tế**

| Tên | Loại | Định nghĩa PostgreSQL |
| --- | --- | --- |
| `uq_wishlist_user_product` | UNIQUE | `UNIQUE (user_id, product_id)` |
| `wishlist_items_pkey` | PK | `PRIMARY KEY (id)` |
| `wishlist_items_product_id_fkey` | FK | `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT` |
| `wishlist_items_user_id_fkey` | FK | `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT` |

**Indexes thực tế** — 3 index; tất cả valid/ready, phương thức B-tree.

```sql
-- Index độc lập
CREATE INDEX ix_wishlist_items_product_id ON public.wishlist_items USING btree (product_id);
-- Index của constraint uq_wishlist_user_product
CREATE UNIQUE INDEX uq_wishlist_user_product ON public.wishlist_items USING btree (user_id, product_id);
-- Index của constraint wishlist_items_pkey
CREATE UNIQUE INDEX wishlist_items_pkey ON public.wishlist_items USING btree (id);
```

## 7. Sequences và đặc tính bổ sung

Có 18 sequences trong schema `public`. Không đọc `last_value`, `is_called` hoặc gọi `nextval`/`setval`. Liên kết sequence với cột thể hiện qua `nextval(...)` trong cột Server default ở phần 6; cột ID không có default không được suy luận là tự tăng.

| # | Sequence |
| --- | --- |
| 1 | `public.campaign_recipients_id_seq` |
| 2 | `public.cart_items_id_seq` |
| 3 | `public.carts_id_seq` |
| 4 | `public.contact_messages_id_seq` |
| 5 | `public.coupon_usages_id_seq` |
| 6 | `public.coupons_id_seq` |
| 7 | `public.loyalty_transactions_id_seq` |
| 8 | `public.marketing_campaigns_id_seq` |
| 9 | `public.order_items_id_seq` |
| 10 | `public.orders_id_seq` |
| 11 | `public.password_reset_tokens_id_seq` |
| 12 | `public.payment_transactions_id_seq` |
| 13 | `public.product_attribute_reviews_id_seq` |
| 14 | `public.product_reviews_id_seq` |
| 15 | `public.roles_id_seq` |
| 16 | `public.user_sessions_id_seq` |
| 17 | `public.users_id_seq` |
| 18 | `public.wishlist_items_id_seq` |

Tất cả 33 bảng là bảng thường, persistent (`relkind = r`, `relpersistence = p`); không bật row-level security (`relrowsecurity = false`). Không có application trigger, policy, view, materialized view, foreign table hoặc bảng partitioned trong các schema ngoài hệ thống được kiểm kê. Không xuất hàm SQL, cấu hình Docker/environment hay nội dung kho Neo4j/Qdrant vì ngoài phạm vi cấu trúc bảng PostgreSQL được yêu cầu.

## 8. Dấu vết nguồn đối chiếu

SHA-256 dưới đây tính trên nội dung UTF-8 của source lúc thu thập (bỏ BOM nếu có), để phân biệt snapshot này với các chỉnh sửa về sau. Các file không bị sửa. `backend/app/models/__init__.py` xác định tập models đăng ký; router password reset cung cấp model bổ sung. File mới/chưa commit vẫn được đối chiếu nếu tồn tại trong workspace.

| File | SHA-256 nội dung |
| --- | --- |
| [backend/alembic/versions/20261015_0001_initial_schema.py](../backend/alembic/versions/20261015_0001_initial_schema.py) | `b2f7b85b7b43be39cee92c42484bbe353e5f36fc6b9bbfd0d06c231d5f1e02dd` |
| [backend/alembic/versions/20261016_0002_carts.py](../backend/alembic/versions/20261016_0002_carts.py) | `8d8d5713b1d8ef84ea1840f0ac4202f28fdeb6150fdb380684239b150ddea2b2` |
| [backend/alembic/versions/20261016_0003_orders.py](../backend/alembic/versions/20261016_0003_orders.py) | `d9bd0c4630e3e126e5517a19f13a8f3c5f0e657f4bf7d5a9699aaac259ee6c7c` |
| [backend/alembic/versions/20261016_0004_payments.py](../backend/alembic/versions/20261016_0004_payments.py) | `9e34b8066c20f5ad7740a91f7b35336e8cc0763f53be0511f1204968f8dc129b` |
| [backend/alembic/versions/20261017_0005_customer_content.py](../backend/alembic/versions/20261017_0005_customer_content.py) | `523f586b44f39a065d394bcfa97ee0f4e012594e818f1921d11c76d46c741e44` |
| [backend/alembic/versions/20261023_0006_coupons.py](../backend/alembic/versions/20261023_0006_coupons.py) | `415bf02b14b2905354c3376f170bc63b5097134a7c1096c01b55c101de851fe4` |
| [backend/alembic/versions/20261106_0007_contact.py](../backend/alembic/versions/20261106_0007_contact.py) | `a031c8aa9d16ffc3b6b29aa93aa23982444b8c2b178bb48dbb390c2d3adaa8f6` |
| [backend/alembic/versions/20261118_0008_product_index_jobs.py](../backend/alembic/versions/20261118_0008_product_index_jobs.py) | `7a7703a4fb14b364802d2304ba4805913684246e100efecfcb99d3dc0f5fd172` |
| [backend/alembic/versions/20261121_0009_password_reset.py](../backend/alembic/versions/20261121_0009_password_reset.py) | `3d6fe83671ea00fc9715352afdacb6bd4ca78ee44f7720c57d0c598713492d74` |
| [backend/alembic/versions/20261122_0010_verified_product_attributes.py](../backend/alembic/versions/20261122_0010_verified_product_attributes.py) | `b559eb7f256e213d55f398dbf5ba11291c93a40743f40335e0f91cbbc1f64793` |
| [backend/alembic/versions/20261129_0011_sepay.py](../backend/alembic/versions/20261129_0011_sepay.py) | `c63f2150c6ac2fce7b50e243977a33b78ccf017615337e58920d10d010c1f02a` |
| [backend/alembic/versions/20261129_0012_order_codes.py](../backend/alembic/versions/20261129_0012_order_codes.py) | `91863f566b207f4673d3921e2b38fa0d4d3a9cb3f9d6fd05f918a6c9a9e6dee5` |
| [backend/alembic/versions/20261129_0013_product_visibility.py](../backend/alembic/versions/20261129_0013_product_visibility.py) | `f85b9d68af0876eef3d7f5867d0ac4bd2b6acfa0028db9e786a4a5981d643aa1` |
| [backend/alembic/versions/20261129_0014_product_description.py](../backend/alembic/versions/20261129_0014_product_description.py) | `61cb5851b1c1bde8eeb6bec209a6646aa6ff899ee62d80b01c890082f1739bdc` |
| [backend/alembic/versions/20261130_0015_loyalty_marketing.py](../backend/alembic/versions/20261130_0015_loyalty_marketing.py) | `123f9580f62fb86c2d4022736b9a373a90dc149b53b14ddd6088acf9e88419ae` |
| [backend/alembic/versions/20261130_0016_loyalty_rewards.py](../backend/alembic/versions/20261130_0016_loyalty_rewards.py) | `05f9f66fbcebd70dac5eaea12d28fc6e325dfb544bc266248629839c5a6c5e35` |
| [backend/alembic/versions/20261201_0017_atelier.py](../backend/alembic/versions/20261201_0017_atelier.py) | `f05f64034804fed2cc2cf20d0d1e444a88dd0c7696ea38057ab859c31fdb70c3` |
| [backend/alembic/versions/20261201_0018_design_intent.py](../backend/alembic/versions/20261201_0018_design_intent.py) | `9ab8d45080c174c8635596dfe1a073ff302306819cc0ec01ddb90954513f95b9` |
| [backend/app/models/__init__.py](../backend/app/models/__init__.py) | `e325ca9a50009b85fcd7315fdec23f3a8c2fd3fee9db43297e6d3e8057152b34` |
| [backend/app/models/brand.py](../backend/app/models/brand.py) | `93225646a6550ab755d2ca678725f2020f3b5c8debc30db8a7fc22a4cf8b90ca` |
| [backend/app/models/cart.py](../backend/app/models/cart.py) | `55b64f235d03a10dc689f4c3f87b1473d6180d0b28963c6acaed72d060bda0a1` |
| [backend/app/models/cart_item.py](../backend/app/models/cart_item.py) | `d72f9be00aa3a1d59b2e802e57f3c94333da443b43dfeb07dfa8b21af384ab32` |
| [backend/app/models/category.py](../backend/app/models/category.py) | `24aa4a45083dfbdba94a0553251bb848547287ce9b899e21d9a0f6cd94abc55c` |
| [backend/app/models/collection.py](../backend/app/models/collection.py) | `3fe5c80964164a5a6ed93105435b62abd40c29d8bddb2d57ffa66677c7241964` |
| [backend/app/models/contact_message.py](../backend/app/models/contact_message.py) | `06c8964fbf7e9cf9890c7c388cf219e62628c04f2ef7b61c51f53686cd39b180` |
| [backend/app/models/coupon.py](../backend/app/models/coupon.py) | `0d5655eda1a01974c9894b070a0e3c737d4a3555eeb327abc89a69abaa0b76ae` |
| [backend/app/models/customer_content.py](../backend/app/models/customer_content.py) | `24eca8d7177bb78ddeebbb19946edf922e63d077b8a100800961b2af5e1516a8` |
| [backend/app/models/design_intent.py](../backend/app/models/design_intent.py) | `d38aacb6a0ace37a0e595888f83fd08d14364df975ac3beccfa4858c71902e08` |
| [backend/app/models/gemstone.py](../backend/app/models/gemstone.py) | `a16a57958cabd6dd1d24104dce8b85f3369d34c0cfafb4d81591590f7aa6f954` |
| [backend/app/models/loyalty.py](../backend/app/models/loyalty.py) | `925ffee833a238ad079562308df3b86a1f81a41013a649de8ca7a323bdec9516` |
| [backend/app/models/material.py](../backend/app/models/material.py) | `88d3ff1979802822ea419fcf0062738502a5093eb8b22ccc96d70279c3f46cd1` |
| [backend/app/models/order.py](../backend/app/models/order.py) | `20f82c29e75255ce5e295d14e91da100afdb5ec5ef3e819bcf8f7d9ca938bc05` |
| [backend/app/models/order_item.py](../backend/app/models/order_item.py) | `34d9c9d1585f81500d3d506982a997a628f22f344bc9e90e737e65795e13c4c6` |
| [backend/app/models/payment_transaction.py](../backend/app/models/payment_transaction.py) | `84a8a0b9117bddfd1eb10097d12ef0f689d15f1a72d28e2d3090a94f2d884c99` |
| [backend/app/models/personalization.py](../backend/app/models/personalization.py) | `cefe61268ab66906994afdd0d834c43f6ed9b5ca758ac31bfc5d3bfb9f20a020` |
| [backend/app/models/product.py](../backend/app/models/product.py) | `0e66e2a80076cf76c686d6546f2ac21831c5717e922046c05c7bfe4b31c4f6e7` |
| [backend/app/models/product_attribute_review.py](../backend/app/models/product_attribute_review.py) | `0468e4d3d33c6c11ab58987706586008537718a856273731f987927fbb2ebaa5` |
| [backend/app/models/product_index_job.py](../backend/app/models/product_index_job.py) | `d9a02a9271970922433b61702d52d60da0c1789551d47b8b7e9e51e8e348431c` |
| [backend/app/models/role.py](../backend/app/models/role.py) | `2564440bbb2aca03a7879743d057cb625b08ff6d24050210f97106bc661eb2e3` |
| [backend/app/models/sepay_webhook.py](../backend/app/models/sepay_webhook.py) | `6b8f8d63d10d928054d3cce77b917ce2e00989f9d743132b3f4e08a355f1bdea` |
| [backend/app/models/user.py](../backend/app/models/user.py) | `7d38ce4d614cfeec67980c548621656e866b1bb357c1ab3b7a1410d9f82d7f63` |
| [backend/app/models/user_session.py](../backend/app/models/user_session.py) | `648ec969584c417797fa62ab1e124dbc1966e73c42437b578723228f1c275468` |
| [backend/app/routers/password_reset.py](../backend/app/routers/password_reset.py) | `d7ad2b3ad3834835cec9d375b33f1eca34a495fe0bdd99101f326744284d4861` |

Tài liệu được sinh từ một transaction catalog nhất quán (`REPEATABLE READ READ ONLY`) và đóng bằng rollback. Mọi tổng số ở đây là số đối tượng schema, không phải số bản ghi nghiệp vụ.
