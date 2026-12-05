# LUMIÈRE – Fine Jewelry

LUMIÈRE là hệ thống thương mại điện tử trang sức tích hợp trí tuệ nhân tạo, hỗ trợ tư vấn, tìm kiếm sản phẩm và thiết kế trang sức cá nhân hóa. Hệ thống gồm giao diện khách hàng, cổng quản trị, khu vực nhân viên, API nghiệp vụ và dịch vụ AI.

## Tổng quan dự án

- **Mục tiêu:** kết nối trải nghiệm mua trang sức trực tuyến với tư vấn theo nhu cầu và quy trình gửi duyệt thiết kế riêng.
- **Phạm vi:** danh mục sản phẩm, giỏ hàng, đơn hàng, thanh toán, khách hàng, thành viên, marketing và Atelier thiết kế bằng AI.
- **Đối tượng:** khách vãng lai, khách hàng có tài khoản, quản trị viên và nhân viên. Nhà cung cấp thanh toán, email và AI là dịch vụ tích hợp, không phải vai trò đăng nhập.

README được đối chiếu với source trong nhánh `feature/loyalty-marketing`. Các tính năng Atelier cần policy, thông tin xác thực và kho ảnh riêng; clone repository chưa đủ để bật toàn bộ tính năng. Xem [các phần còn thiếu để tái triển khai](#các-phần-còn-thiếu-để-tái-triển-khai).

## Các chức năng chính

### Khách vãng lai và khách hàng

- Duyệt, tìm kiếm, lọc sản phẩm; xem bộ sưu tập, chi tiết, hình ảnh và đánh giá; trò chuyện tư vấn trang sức.
- Đăng ký, đăng nhập, đăng xuất, quản lý hồ sơ và đặt lại mật khẩu qua email khi SMTP được cấu hình.
- Quản lý giỏ hàng, mua ngay, danh sách yêu thích và đánh giá sản phẩm theo điều kiện của Backend.
- Xem báo giá checkout, áp dụng ưu đãi hợp lệ, sử dụng điểm thưởng cho đơn sản phẩm thông thường, đặt hàng và theo dõi đơn hàng/thanh toán.
- Xem hạng thành viên, số dư và lịch sử điểm, quyền lợi, ưu đãi; lựa chọn nhận email marketing và hủy đăng ký nhận tin.
- Lập yêu cầu thiết kế, nhận đề xuất cá nhân hóa, tạo và lưu thiết kế/ảnh, chọn phiên bản ảnh, gửi quản trị viên duyệt và phản hồi báo giá.
- Đặt một thiết kế đã được duyệt và chấp nhận báo giá; xem ảnh đã chốt và trạng thái đơn thiết kế riêng.

### Quản trị viên

- Quản lý sản phẩm, hình ảnh, giá, tồn kho, trạng thái hiển thị, danh mục và thương hiệu; quản lý thuộc tính sản phẩm đã được xác minh.
- Quản lý đơn hàng, xác nhận thu tiền COD, xem khách hàng và lịch sử điểm; quản lý tài khoản nhân viên và trạng thái tài khoản.
- Quản lý mã giảm giá, chiến dịch marketing, xem trước đối tượng nhận và theo dõi kết quả gửi; xử lý tin nhắn liên hệ.
- Xem dashboard, doanh thu, chỉ báo mua hàng, sản phẩm bán chạy và hỗ trợ truy vấn AI theo dữ liệu nghiệp vụ.
- Xem yêu cầu thiết kế cùng ảnh/snapshot đã gửi, phê duyệt hoặc từ chối, xác nhận giá chính thức; xem thống kê AI, phản hồi khách hàng và xuất CSV có kiểm soát quyền truy cập.
- Kiểm tra tình trạng truy xuất AI và đồng bộ chỉ mục theo quyền và cấu hình diagnostics.

### Nhân viên

- Xem và xử lý đơn hàng trong phạm vi được phân quyền, cập nhật trạng thái, xác nhận thu tiền COD.
- Tra cứu sản phẩm, xem và cập nhật số lượng tồn kho.
- Sử dụng trợ lý nghiệp vụ để tra cứu sản phẩm, thống kê đơn hàng và tồn kho. Phê duyệt thiết kế và báo giá chính thức thuộc quyền quản trị viên.

## Chức năng AI

| Thành phần | Khả năng đã hiện thực |
| --- | --- |
| Chatbot trang sức | Phân tích nhu cầu, ngân sách, thuộc tính và ngữ cảnh hội thoại; tra cứu sản phẩm và giải thích kết quả. Giá/tồn kho được đối chiếu từ Business API. |
| Tìm kiếm và đề xuất | Kết hợp tìm kiếm từ khóa, vector ngữ nghĩa và quan hệ đồ thị; xếp hạng kết quả. Atelier kết hợp nội dung, hành vi của chính khách hàng và tín hiệu cá nhân hóa. |
| RAG | Tạo ngữ cảnh có nguồn từ catalog PostgreSQL, đường dẫn Neo4j và Qdrant; kiểm tra tính nhất quán của dữ liệu trước khi đưa vào đề xuất thiết kế. |
| Phương án thiết kế | Nhận brief có cấu trúc, ràng buộc theo bằng chứng và gọi Groq để tạo nội dung đúng schema; kiểm tra kết quả trước khi trả về/lưu. |
| Ảnh AI | Sinh ảnh qua Cloudflare Workers AI, kiểm tra và chuẩn hóa ảnh WebP; lưu riêng, có phân quyền truy cập. |
| Phiên bản ảnh | Lưu lịch sử lượt sinh/tạo lại, liên kết lượt cha, chọn ảnh đại diện, so sánh trùng/tương tự ảnh và lưu phản hồi của khách hàng. |
| Gửi duyệt và báo giá | Đóng băng yêu cầu, phương án và ảnh đã chọn; hỗ trợ dự toán khi có đầu vào đã xác minh hoặc gửi yêu cầu báo giá thủ công; quản trị viên xác nhận giá chính thức. |
| Đặt hàng riêng | Khách hàng chấp nhận báo giá rồi checkout theo policy COD/SePay đang có hiệu lực; đơn lưu snapshot của thiết kế và báo giá. |
| Thống kê | Theo dõi trạng thái lượt sinh, độ trễ, token, sử dụng/chi phí theo nguồn đo và rating; xuất dữ liệu nghiên cứu đã ẩn danh định danh. |

Ảnh AI là hình ý tưởng. Code không tự suy ra trọng lượng kim loại, thông số đá hoặc giá chế tác từ ảnh. Rating thể hiện sự hài lòng; độ giống ảnh không chứng minh chất lượng hay mức đáp ứng yêu cầu thiết kế.

Đơn riêng sử dụng luồng trạng thái đơn hàng `pending → confirmed → packing → shipping → delivered`, kèm điều kiện policy chế tác và thanh toán; một số trạng thái cho phép hủy. Source chưa có nhật ký công đoạn chế tác riêng như đúc, gắn đá hay kiểm định, vì vậy phần theo dõi hiện tại là tiến trình xử lý đơn.

## Công nghệ sử dụng

| Lớp | Công nghệ theo source/cấu hình |
| --- | --- |
| Frontend | HTML, CSS, JavaScript thuần, Fetch API; phục vụ tĩnh bằng Nginx. Node.js/Playwright phục vụ kiểm thử giao diện, không phải framework ứng dụng. |
| Backend | Python 3.12 trong Docker, FastAPI, Uvicorn, SQLAlchemy, Psycopg, Pydantic, Alembic; Argon2 qua pwdlib cho mật khẩu. |
| AI runtime | FastAPI, Sentence Transformers, PyTorch CPU, pandas, HTTPX/requests; các thuật toán kết hợp/xếp hạng nằm trong source. |
| Embedding | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, vector 384 chiều; revision `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. |
| Tạo nội dung Atelier | Groq OpenAI-compatible API với mô hình `openai/gpt-oss-120b`. |
| Tạo ảnh Atelier | Cloudflare Workers AI, `@cf/black-forest-labs/flux-1-schnell`. |
| Hội thoại tùy chọn | Ollama; overlay `compose.dialogue.yaml` dùng `qwen2.5:3b`; overlay máy chủ Windows dùng `qwen3:0.6b-q4_K_M`. Các nhánh này cần cấu hình và model riêng. |
| Cơ sở dữ liệu nghiệp vụ | PostgreSQL 17. |
| Knowledge Graph | Neo4j 5.26 Community, Cypher; schema tại `AI/knowledge_graph/schema.cypher`. |
| Vector Database | Qdrant `v1.18.3`; collection được định danh theo model/revision/chiều vector. |
| Thanh toán | COD; SePay webhook và VietQR. VNPay bị vô hiệu hóa cho giao dịch mới. |
| Email | SMTP STARTTLS cho đặt lại mật khẩu và marketing có điều kiện bật/đồng ý nhận tin. |
| Hạ tầng | Docker Compose, Nginx 1.28; Caddy 2.10.2 cho HTTPS hosting tùy chọn; Prometheus/Grafana qua profile `monitoring`. |

Docker AI cài từ `AI/requirements-runtime.txt` (kế thừa `requirements-test.txt`) và PyTorch CPU. `AI/requirements.txt` là bộ dependency rộng của các công cụ/agent khác, có CrewAI; không đại diện cho các package được Docker runtime cài. ChromaDB trong bộ dependency rộng không phải Vector Database của stack Compose hiện tại. `requirements.txt` ở gốc đang trống.

## Kiến trúc hệ thống

```mermaid
flowchart LR
    U[Trình duyệt khách hàng / Admin / Staff] --> TLS[Caddy HTTPS - tùy chọn]
    TLS --> N[Nginx reverse-proxy :8080]
    U -->|Local :18080| N
    N -->|Trang tĩnh| F[frontend Nginx :8080]
    N -->|/api - bỏ tiền tố| B[business-api FastAPI :8001]
    N -->|/ai - bỏ tiền tố| A[ai-api FastAPI :8000]
    B --> P[(PostgreSQL)]
    A -->|Catalog có thẩm quyền| B
    B -->|Truy xuất / tạo thiết kế nội bộ| A
    A --> Q[(Qdrant)]
    A --> K[(Neo4j)]
    P -->|Outbox| W[index-worker - profile sync]
    W --> K
    W --> Q
    A --> G[Groq - nội dung thiết kế]
    A --> C[Cloudflare - ảnh FLUX]
    B --> I[(Volume ảnh Atelier riêng)]
    B --> S[SePay / VietQR]
    S -->|Webhook xác thực| N
    B --> E[SMTP]
    A -.-> O[Ollama - tùy chọn]
    M[Prometheus / Grafana - tùy chọn] -.-> B
    M -.-> A
    M -.-> W
```

PostgreSQL giữ dữ liệu nghiệp vụ gốc; Neo4j và Qdrant là các projection phục vụ truy xuất. Worker đồng bộ sản phẩm được bật riêng sau khi có backup và model cache. Đồng bộ hồ sơ cá nhân hóa còn có cầu nối `backend/atelier_tasks.py` và `AI/knowledge_graph/customer_projection.py`; adapter Windows hiện tại chưa được đóng gói thành service Compose tổng quát.

Proxy chặn các đường dẫn `/api/internal/` và `/ai/internal/` ra bên ngoài. Dữ liệu ảnh Atelier chỉ được tải qua các API có kiểm tra quyền; volume ảnh riêng thuộc Business API.

## Cấu trúc thư mục

```text
.
├── frontend/                 # Trang khách hàng, Admin, Staff; CSS/JS, ảnh sản phẩm
├── backend/
│   ├── app/                  # Model, schema, router, service nghiệp vụ và Atelier
│   ├── alembic/              # Migration PostgreSQL
│   ├── scripts/              # Công cụ seed/migration có điều kiện sử dụng
│   ├── tests/                # Kiểm thử phát triển
│   ├── atelier_tasks.py      # Cầu nối đồng bộ personalization
│   ├── loyalty_tasks.py      # Tác vụ thành viên/ưu đãi
│   └── marketing_worker.py   # Worker email marketing
├── AI/
│   ├── jewelry_agents/       # Hội thoại, tra cứu và xếp hạng
│   ├── knowledge_graph/      # Cypher, nhập và projection Neo4j
│   ├── rag/                  # Kiến thức tư vấn và bộ truy xuất
│   ├── config/               # Alias tiếng Việt
│   ├── atelier_*.py          # Truy xuất, tạo nội dung/ảnh và dispatch Atelier
│   └── requirements*.txt     # Dependency AI/runtime/công cụ
├── shared/                   # Contract, ranking, policy, observability dùng chung
├── data/                     # JSON danh mục, chất liệu, đá, thương hiệu, bộ sưu tập
├── output/                   # CSV/JSON nguồn và dữ liệu mẫu được giữ để tái lập
├── generators/               # Công cụ sinh dữ liệu mẫu
├── config/                   # Cấu hình công cụ sinh dữ liệu
├── utils/                    # Hàm hỗ trợ công cụ dữ liệu
├── evaluation/               # Mã đánh giá và đầu vào benchmark; không giữ kết quả chạy
├── scripts/                  # Công cụ vận hành, triển khai, đánh giá và CI còn phụ thuộc
├── infra/                    # Nginx, Caddy, monitoring và Dockerfile worker
├── docs/                     # Hướng dẫn kỹ thuật, schema và ví dụ đã loại dữ liệu riêng
├── .github/workflows/        # CI hiện có
├── .env.example              # Mẫu cấu hình, chỉ dùng giá trị thử nghiệm
├── compose.yaml              # Stack đầy đủ, các service và volume cơ sở
├── compose.*.yaml            # Overlay theo môi trường/chức năng
├── docker-compose.yml        # Cấu hình PostgreSQL local cũ, không phải stack đầy đủ
└── README.md
```

Các CSV/JSON trong `output/` được giữ có vai trò dữ liệu nguồn/mẫu; không phải tất cả đều được import khi triển khai. Báo cáo chạy, screenshot, checkpoint, backup và ghi chép theo prompt/phase được loại khỏi Git bằng quy tắc cụ thể trong `.gitignore`.

Schema có thể xem trong [migrations](backend/alembic/versions), [model Backend](backend/app/models), [schema đồ thị](AI/knowledge_graph/schema.cypher) và [schema Atelier](docs/schemas). [Bản kiểm kê PostgreSQL](docs/DATABASE_SCHEMA_CURRENT.md) là ảnh chụp ở revision `20261201_0018`, chưa bao gồm các migration Atelier mới đến `20261204_0021`; dùng migration/model làm căn cứ hiện tại.

## Luồng thiết kế trang sức bằng AI

```mermaid
flowchart TD
    A[Khách hàng đăng nhập, nhập brief] --> B[Lưu nhu cầu và ngữ cảnh cá nhân hóa]
    B --> C[Truy xuất catalog + Vector Search + Knowledge Graph]
    C --> D[Ngữ cảnh có bằng chứng, kiểm tra ràng buộc]
    D --> E{Policy và quota cho phép?}
    E -->|Có| F[Groq tạo phương án, kiểm tra schema và nội dung]
    E -->|Không| X[Thông báo cấu hình hoặc giới hạn sử dụng]
    F --> G[Lưu thiết kế và lượt sinh]
    G --> H[Cloudflare FLUX sinh ảnh]
    H --> I[Lưu ảnh riêng, phiên bản và lượt cha]
    I --> J{Khách hàng chọn}
    J -->|Tạo lại| H
    J -->|Chốt ảnh| K[Lưu thiết kế và ảnh đã chọn]
    K --> L{Có đầu vào dự toán đã xác minh?}
    L -->|Có| M[Dự toán theo pricing policy]
    L -->|Không| N[Yêu cầu báo giá thủ công]
    M --> O[Gửi snapshot yêu cầu / phương án / ảnh]
    N --> O
    O --> P{Admin duyệt và xác nhận giá}
    P -->|Từ chối| R[Khách chỉnh sửa và gửi lại]
    R --> O
    P -->|Duyệt| S{Khách chấp nhận báo giá?}
    S -->|Có| T[Checkout theo commerce policy COD / SePay]
    S -->|Từ chối| V[Lưu phản hồi báo giá]
    T --> W[Đơn riêng với snapshot bất biến]
    W --> Y[Admin / Staff xử lý theo policy, khách theo dõi trạng thái]
```

Thiếu policy hoặc giá chính thức không được thay bằng giá sản phẩm tham chiếu. Sinh nội dung, sinh ảnh, lưu bền vững và checkout có cổng cấu hình riêng.

## Hướng dẫn cài đặt và triển khai

### Yêu cầu môi trường

- Git, Docker Engine hoặc Docker Desktop ở chế độ Linux containers, Docker Compose v2.
- PowerShell cho các lệnh minh họa dưới đây; thực hiện từ thư mục gốc repository. Trên Linux/macOS cần chuyển cú pháp biến/splat sang shell tương ứng.
- Internet để tải image, dependency và model lần đầu. AI/worker chạy offline với embedding đã cache; Groq/Cloudflare cần kết nối ngoài khi được bật.
- Tài nguyên cho các service: cấu hình giới hạn AI và index-worker tới 3 GB mỗi service, Neo4j khoảng 1,5 GB, cộng PostgreSQL/Qdrant và hệ điều hành. Bật Ollama cần thêm RAM; không bật đồng thời mọi profile trên máy thiếu bộ nhớ.

Các lệnh dưới đây mô tả triển khai mới vào môi trường cô lập. Chúng chưa được chạy trong đợt hoàn thiện tài liệu này. Không dùng chuỗi lệnh triển khai mới để thay thế các container runtime tùy chỉnh đang chạy.

### Clone và cấu hình

```powershell
git clone --branch feature/loyalty-marketing https://github.com/NhungHuyen2110/DATN.git lumiere
Set-Location lumiere
Copy-Item .env.example .env.local
New-Item -ItemType Directory -Force .local-tmp/models, .local-tmp/recovery | Out-Null

$Compose = @('--env-file', '.env.local', '-f', 'compose.yaml', '-f', 'compose.sepay.yaml')
```

Nhánh trên GitHub cần chứa các thay đổi đã được duyệt để clone được phiên bản tương ứng. Chỉnh `.env.local` trước khi chạy: đặt mật khẩu và token riêng; giữ tên DB bắt đầu bằng `lumiere_test` nếu dùng worker ở chế độ `test`. Không dùng lại giá trị thử nghiệm của `.env.example` trên dịch vụ công khai.

| Nhóm | Biến cần cấu hình |
| --- | --- |
| PostgreSQL | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`; Compose tự đặt host `postgres`, port `5432` cho Business API. |
| Neo4j | `NEO4J_PASSWORD`; URI nội bộ là `bolt://neo4j:7687`. |
| Model/vector | `MODEL_CACHE_PATH`, `EMBEDDING_REVISION`, `QDRANT_COLLECTION`; model/revision/chiều vector phải đồng nhất giữa AI và worker. |
| Truy cập | `PUBLIC_PORT` (mặc định `18080`), CORS và URL public phù hợp môi trường. |
| Diagnostics | `LUMIERE_METRICS_TOKEN`, `LUMIERE_AI_DIAGNOSTICS_TOKEN`, `GRAFANA_ADMIN_PASSWORD` (Compose vẫn yêu cầu biến này khi parse). |
| Vận chuyển | `SHIPPING_FLAT_VND`, `SHIPPING_FREE_FROM_VND` cho đơn catalog; đơn riêng dùng commerce policy riêng. |
| Email | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_FROM_NAME`, `PASSWORD_RESET_BASE_URL`; chỉ bật `PASSWORD_RESET_DEMO_MODE` trong môi trường thử nghiệm. |
| Marketing | `MARKETING_PUBLIC_BASE_URL`, `MARKETING_EMAIL_ENABLED`; base Compose cố định cờ gửi là `false`, muốn gửi thật cần overlay vận hành được duyệt. |
| SePay | `SEPAY_ENABLED`, `SEPAY_BANK_CODE`, `SEPAY_ACCOUNT_NUMBER`, `SEPAY_ACCOUNT_NAME`, `SEPAY_WEBHOOK_API_KEY`, `SEPAY_TRANSFER_PREFIX`, `SEPAY_PAYMENT_TIMEOUT_MINUTES`. |

File env của Compose cung cấp giá trị nội suy; chỉ các biến có trong `environment`/`env_file` của service mới vào container. Thêm biến AI vào `.env.local` đơn thuần không tự cấu hình Atelier.

### Build và chuẩn bị embedding cache

```powershell
docker compose @Compose config --quiet
docker compose @Compose --profile sync build frontend business-api ai-api index-worker

# Tải đúng snapshot vào cache dùng chung; chỉ bước chuẩn bị này cho phép download.
docker compose @Compose run --rm --no-deps --user 0 -e HF_HUB_OFFLINE=0 -e TRANSFORMERS_OFFLINE=0 --volume "${PWD}/.local-tmp/models:/models" ai-api python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', revision='e8f8c211226b894fcb81acc59f3b34ba3efd5f42')"
```

Lệnh cache trên tương ứng `MODEL_CACHE_PATH=./.local-tmp/models`. Nếu chọn vị trí khác, thay bind mount cho khớp. Snapshot phải có đủ tokenizer, cấu hình và weights trong cây Hugging Face cache; chỉ sao chép một file weights là chưa đủ. Có thể dùng `scripts/cache_embedding_on_d.py` với `--source` trỏ tới snapshot đã có, nhưng script từ chối ghi đè cache đích.

### Khởi tạo PostgreSQL và catalog

```powershell
docker compose @Compose up -d --wait postgres neo4j qdrant
docker compose @Compose run --rm --no-deps business-api alembic upgrade head

# Backend image không chứa data/ và output/products.csv: mount nguồn khi import.
docker compose @Compose run --rm --no-deps --volume "${PWD}/data:/srv/data:ro" --volume "${PWD}/output:/srv/output:ro" business-api python -B -m app.import_catalog --validate-only
docker compose @Compose run --rm --no-deps --volume "${PWD}/data:/srv/data:ro" --volume "${PWD}/output:/srv/output:ro" business-api python -B -m app.import_catalog --dry-run
docker compose @Compose run --rm --no-deps --volume "${PWD}/data:/srv/data:ro" --volume "${PWD}/output:/srv/output:ro" business-api python -B -m app.import_catalog --apply
```

Importer đọc năm JSON lookup và `output/products.csv`, kiểm tra bộ 500 sản phẩm rồi nhập trong một transaction; không ghi đè dữ liệu đang vận hành khi có xung đột. Nó không seed role hay tài khoản.

**Phần seed tài khoản còn thiếu:** database mới cần các role `customer`, `admin`, `staff` theo model. Hiện chưa có script seed role độc lập phù hợp migration head hiện tại. `backend/scripts/bootstrap_demo_seed.py` chỉ chấp nhận DB demo cụ thể và revision `20261121_0009`, nên không dùng sau `alembic upgrade head`. Sau khi người vận hành chuẩn bị role hợp lệ, có thể tạo tài khoản Admin/Staff bằng lệnh tương tác có sẵn:

```powershell
docker compose @Compose run --rm --no-deps business-api python -B create_admin.py --role admin
docker compose @Compose run --rm --no-deps business-api python -B create_admin.py --role staff
```

Mật khẩu được nhập ẩn. Không dùng dữ liệu khách hàng/đơn hàng trong các CSV mẫu làm dữ liệu vận hành thật, và không chạy `main.py` để tạo lại catalog khi đang triển khai bộ dữ liệu đã chọn.

### Khởi tạo Knowledge Graph và Vector Database

Worker hiện có yêu cầu backup PostgreSQL dạng custom và `backup-reference.json` khớp DB. Với môi trường mới dùng cấu hình mẫu, có thể tạo bộ này như sau; tên file phải mới và thư mục recovery không được chứa bản cần giữ cùng tên:

```powershell
$DbName = (docker compose @Compose exec -T postgres printenv POSTGRES_DB).Trim()
docker compose @Compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/lumiere-catalog.dump'
docker compose @Compose cp postgres:/tmp/lumiere-catalog.dump .local-tmp/recovery/catalog.dump
$BackupHash = (Get-FileHash .local-tmp/recovery/catalog.dump -Algorithm SHA256).Hash.ToLowerInvariant()
@{
    version = 1
    environment = 'test'
    database_host = 'postgres'
    database_port = 5432
    database_name = $DbName
    format = 'pg_dump_custom'
    backup_file = 'catalog.dump'
    backup_sha256 = $BackupHash
} | ConvertTo-Json | Set-Content -Encoding utf8 .local-tmp/recovery/backup-reference.json

docker compose @Compose --profile sync run --rm --no-deps index-worker python -B scripts/run_index_worker.py --environment test --confirm-isolated --backup-reference /recovery/backup-reference.json --reconcile --max-jobs 10000
```

Base Compose mount `.local-tmp/recovery` vào `/recovery` theo `SYNC_BACKUP_DIRECTORY`. Nếu thay đường dẫn, phải chuẩn bị backup/reference trong đúng thư mục đó. Worker đọc catalog PostgreSQL, tạo/cập nhật projection Neo4j và collection Qdrant có phiên bản; `.env.example` dùng collection `jewelry_products_v_c0efd814ee4f`. Đây là đường đồng bộ sản phẩm hiện tại; không dùng script import vector cũ để trộn dữ liệu từ embedding khác.

Sau lần khởi tạo, cần bật `PRODUCT_INDEX_SYNC_ENABLED=true` trên Business API bằng overlay vận hành phù hợp và chạy worker để cập nhật thay đổi catalog liên tục. Base Compose cố định cờ này là `false`; `compose.demo.yaml`/`compose.hosting.yaml` có bật nhưng còn những yêu cầu volume/môi trường riêng. Không ghép overlay chỉ để lấy một cờ mà bỏ qua phần cấu hình còn lại.

### Khởi động và kiểm tra dịch vụ

```powershell
docker compose @Compose up -d frontend business-api ai-api reverse-proxy
docker compose @Compose ps
Invoke-RestMethod http://localhost:18080/health/live
Invoke-RestMethod http://localhost:18080/api/health/ready
Invoke-RestMethod http://localhost:18080/ai/health/live
Invoke-RestMethod http://localhost:18080/ai/health/ready
Invoke-RestMethod http://localhost:18080/api/checkout/payment-methods
```

| URL mặc định | Vai trò |
| --- | --- |
| `http://localhost:18080/` | Giao diện khách hàng |
| `http://localhost:18080/pages/design-atelier.html` | Atelier thiết kế |
| `http://localhost:18080/pages/admin/dashboard.html` | Quản trị, cần đăng nhập đúng quyền |
| `http://localhost:18080/pages/admin/designs.html` | Quản lý thiết kế, cần quyền Admin |
| `http://localhost:18080/pages/staff/orders.html` | Nhân viên xử lý đơn hàng |
| `http://localhost:18080/api/health/ready` | Business API và kết nối PostgreSQL |
| `http://localhost:18080/ai/health/ready` | Readiness AI theo kiểm tra hiện có |
| `http://localhost:18080/grafana/` | Chỉ có khi profile monitoring đã được cấu hình và chạy |

Thay cổng nếu đổi `PUBLIC_PORT`. Liveness không chứng minh RAG, sinh ảnh, email hoặc thanh toán đã được cấu hình đầy đủ. PostgreSQL, Neo4j và Qdrant không được publish port ra host trong stack cơ sở. `docker-compose.yml` chỉ cung cấp PostgreSQL local ở cổng `5433`; luôn chỉ rõ `-f compose.yaml` cho stack đầy đủ.

### Cấu hình AI và Atelier

- AI catalog/RAG dùng `BUSINESS_API_URL`, `QDRANT_URL`, `QDRANT_COLLECTION`, `EMBEDDING_REVISION`, `NEO4J_URI` và `NEO4J_PASSWORD` đã có trong Compose. `AI/config/aliases_vi.json` và tài liệu `AI/rag/` là dữ liệu source cần giữ.
- Để sinh phương án: AI cần `GROQ_API_KEY` và các cấu hình/policy Atelier cho provider `groq`, model `openai/gpt-oss-120b`.
- Để sinh ảnh: AI cần `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` và policy cho provider `cloudflare`. Không đưa các giá trị này vào Frontend.
- Business và AI cần chung `LUMIERE_ATELIER_DISPATCH_SECRET`, cấu hình operations đã được duyệt và cơ chế phân bổ/quota phù hợp source. Các biến cổng persistent generation, image generation và dispatch cần đối chiếu với chế độ operations/local acceptance; không suy luận trạng thái tính năng chỉ từ một cờ `_ENABLED`.
- `compose.atelier-operations.yaml` mount file do `ATELIER_OPERATIONS_POLICY_FILE` chỉ định vào `/srv/shared/.atelier-operations.json` ở cả hai service và bật persistence/recovery cho Business. Overlay này chưa cung cấp đầy đủ credential, dispatch secret, kho ảnh và các cấu hình còn lại.
- `compose.hosting.yaml` có mount volume ngoài `lumiere_atelier_private_images` vào `/atelier-images`, yêu cầu quyền UID/GID `10001:10001`, mode `0700`. Base Compose không có kho ảnh Atelier này.
- Model Ollama là tùy chọn. `compose.dialogue.yaml` cần profile `llm`, model đã được cài và tài nguyên phù hợp; các endpoint `host.docker.internal` trong overlay Windows không phải địa chỉ triển khai tổng quát.

Không có lệnh bật trọn Atelier an toàn từ source hiện tại: cần bổ sung các cấu hình liệt kê bên dưới trước khi triển khai phần này.

### Hosting HTTPS

`compose.hosting.yaml` bổ sung Caddy cho domain sở hữu qua `DEMO_DOMAIN`, HTTPS, secure cookie và volume ảnh riêng. Công cụ `scripts/prepare_demo_hosting.py --domain <TEN_MIEN_SO_HUU>` tạo cấu hình riêng trong `private/`, không tự triển khai. Cần tự chuẩn bị DNS, model cache, backup/reference, seed phù hợp migration hiện tại và volume ảnh trước khi dùng stack hosting.

Không dùng `scripts/bootstrap_demo_catalog.py --apply` như quy trình khởi tạo hiện tại: công cụ gọi script seed chỉ chấp nhận revision cũ nêu trên. Các overlay acceptance/original-data có đường dẫn fixture, backup và tên DB dành cho môi trường trước đó, không phải cấu hình mặc định cho máy mới.

## Thanh toán

- **COD:** tạo đơn chưa thanh toán; nhân viên/quản trị viên xác nhận thu tiền qua API theo quyền và trạng thái nghiệp vụ. Trình duyệt không tự xác nhận đã thu tiền.
- **SePay/VietQR:** Backend tạo phiên chuyển khoản và nội dung tham chiếu; giao diện hiển thị QR/thời hạn và kiểm tra trạng thái. Chỉ webhook xác thực và đối soát hợp lệ mới xác nhận thanh toán. Có xử lý phiên hết hạn, thử lại và giao dịch cần kiểm tra thủ công.
- Cấu hình SePay hiện yêu cầu ngân hàng `VietinBank`, prefix `SEVQR`, số tài khoản/chủ tài khoản hợp lệ và webhook key tối thiểu 16 ký tự. Không công bố các giá trị tài khoản/key trong repository.
- Đăng ký webhook public HTTPS tới `/api/payments/sepay/webhook`, dùng header `Authorization: Apikey <WEBHOOK_KEY>` do người vận hành cấu hình riêng.
- **VNPay:** không được tạo giao dịch mới; `NEW_PAYMENT_METHODS` chỉ gồm `cod` và `sepay`. Adapter callback cũ được giữ phục vụ xử lý giao dịch lịch sử; cờ `VNPAY_ENABLED` cũ không mở lại checkout mới.
- **Đơn thiết kế riêng:** chỉ checkout sau phê duyệt và chấp nhận báo giá, đồng thời policy còn hiệu lực cho phép phương thức đã chọn. Không áp dụng mã giảm giá, không sử dụng điểm thưởng; source cũng không cộng điểm cho đơn riêng. Phí giao hàng và điều kiện chế tác lấy từ commerce policy, không dùng ngầm policy của đơn catalog.

## Bảo mật và cấu hình

- Dùng `.env.local`, `private/` hoặc cơ chế quản lý secrets của môi trường triển khai. `.gitignore` loại file bí mật, cache/model, backup và artifact theo đường dẫn; vẫn giữ các file mẫu, JSON dữ liệu, schema và tài liệu cần thiết.
- Phiên đăng nhập dùng cookie HttpOnly và phân quyền Backend. Khi public qua HTTPS cần secure cookie, CORS, URL email và URL thanh toán khớp domain.
- Diagnostics/metrics có token riêng. Nếu bật monitoring, cấu hình Prometheus phải khớp token thực tế; file mẫu dùng token thử nghiệm. Không mở API nội bộ ra Internet.
- Backup/reference, ảnh thiết kế riêng, credential bindings và cấu hình SMTP cần lưu riêng, phân quyền và sao lưu ngoài Git. Không dùng báo cáo nghiệm thu thay cho cấu hình được phê duyệt.
- `.gitignore` không làm sạch lịch sử commit và cũng không kiểm soát Docker build context. `.dockerignore` hiện chưa liệt kê các JSON policy ẩn Atelier; cần bổ sung ở đợt cấu hình được cho phép trước khi đặt chúng dưới thư mục source dùng để build.
- **Cảnh báo lịch sử Git:** đã phát hiện literal mật khẩu Neo4j trong các phiên bản cũ của `AI/hybrid_retrieval.py`, `AI/jewelry_agents/hybrid_retrieval.py`, `AI/jewelry_agents/tools.py`, `AI/jewelry_agents/retrieval.py` và bản backup. Source hiện dùng biến môi trường. Nếu mật khẩu đó từng hoặc còn được sử dụng, phải thu hồi/đổi trước khi public; bỏ theo dõi file không loại mật khẩu khỏi commit cũ. Đợt hoàn thiện này không sửa lịch sử Git.
- Hướng dẫn SePay cũ `docs/32-sepay-vietqr.md` có một số tài khoản dạng literal chưa xác minh là dữ liệu mẫu. File được bỏ theo dõi để tránh công khai thông tin tài khoản; nội dung cài đặt cần dùng đã được trình bày trong README. Literal đó vẫn có trong lịch sử Git và cần được người sở hữu rà soát trước khi public.

## Các phần còn thiếu để tái triển khai

Đối chiếu source và metadata/file cấu hình runtime ngày **05/12/2026** cho thấy các điểm dưới đây. Không sao chép bí mật hay thay đổi policy runtime trong quá trình rà soát.

| File/thành phần | Khoảng trống cần bổ sung trong đợt được phép sửa cấu hình |
| --- | --- |
| `/srv/shared/.atelier-operations.json` trong cả Business và AI | Runtime có cùng operations policy được bật, gồm provider, credential bindings và `commerce.payment_methods = [cod, sepay]`. Source có bộ đọc và overlay mount, chưa có template/schema đầy đủ của operations policy; cần bản mẫu đã loại thông tin riêng và hướng dẫn tạo/duyệt policy mới. Không commit policy runtime nguyên bản. |
| `docs/ATELIER_CUSTOM_ORDER_POLICY_SCHEMA.json` | Có schema commerce độc lập, nhưng thiếu file mẫu cho policy vận hành COD/SePay thực tế: phê duyệt, hiệu lực, phí vận chuyển, thuế và bằng chứng chế tác. `/srv/backend/.custom-order-local.json` trong runtime là nhánh local chỉ COD, không thay thế operations policy COD/SePay đang được chọn. |
| `.env.example`, `compose.atelier-operations.yaml` | Chưa mô tả/truyền đủ Groq, Cloudflare, dispatch secret, operations config, quota/admission, recovery và kho ảnh. Cần mẫu biến không chứa bí mật và overlay tái lập thống nhất cho cả Business/AI. |
| `compose.yaml`, `compose.hosting.yaml` | Base không mount volume ảnh Atelier; hosting tham chiếu volume ngoài phải tạo và phân quyền trước. Hai container Business/AI hiện được dựng tùy chỉnh, không có nhãn danh sách Compose; cấu hình hiện tại chưa tái lập trọn vẹn bằng chuỗi Compose đã lưu. |
| `/srv/backend/.smtp.env` trong runtime | Có cấu hình SMTP riêng chưa phải file source. File mẫu đã có các tên biến SMTP; cần cấp bí mật qua môi trường/secret hoặc mount riêng. Không đưa tài khoản SMTP vào Git. |
| `backend/scripts/bootstrap_demo_seed.py`, `scripts/bootstrap_demo_catalog.py` | Seed khóa vào revision `20261121_0009` và DB demo cụ thể, trong khi head source là `20261204_0021`. Thiếu seed role/tài khoản phù hợp head mới; cần cập nhật công cụ hoặc quy trình seed riêng được kiểm tra. |
| `MODEL_CACHE_PATH`, `.local-tmp/recovery/backup-reference.json` | Cache/model, backup và reference không nằm trong Git theo chủ đích; phải chuẩn bị mới trên máy đích. Overlay original-data/demo có tham chiếu thư mục backup theo ngày của máy cũ. |
| `scripts/atelier_sync_worker.py`, `scripts/start_atelier_sync.ps1` | Adapter personalization dùng Windows, tên container/thư mục trạng thái cố định; chưa có service Compose hoặc cấu hình tổng quát tương ứng cho máy mới. Cần quy trình đồng bộ hồ sơ trước khi kỳ vọng đầy đủ tín hiệu cá nhân hóa từ đồ thị. |
| Marketing và monitoring | Cần overlay bật gửi email có kiểm soát/consent và cơ chế chạy worker; cấu hình scrape token riêng phải khớp service. Không mặc định là đã hoạt động khi chỉ bật profile. |
| `docs/DATABASE_SCHEMA_CURRENT.md` | Bản kiểm kê cũ ở revision `0018`; cần cập nhật tài liệu schema tới `0021` khi được phép sửa file này. |
| `.dockerignore` | Cần loại rõ các policy JSON ẩn và credential configuration khỏi build context để không vô tình đưa vào image. File này nằm ngoài phạm vi thay đổi hiện tại. |

Các schema cần giữ: [commerce policy](docs/ATELIER_CUSTOM_ORDER_POLICY_SCHEMA.json), [pricing policy](docs/ATELIER_PRICING_POLICY_SCHEMA.json) và [contract Atelier](docs/schemas). Một số công cụ có tên phase/prompt vẫn được giữ vì là phụ thuộc của kiểm thử hoặc công cụ bảo trì còn lại; chúng không phải hướng dẫn khởi động mặc định.

Việc rà soát này chỉ kiểm tra source, Git và đọc metadata/cấu hình chọn lọc của container. Không chạy test, migration, seed, restart, build hoặc rebuild để xác nhận triển khai đầu cuối.

## Tác giả

- **Sinh viên thực hiện:** [Bổ sung họ và tên]
- **Mã sinh viên / lớp:** [Bổ sung]
- **Trường / khoa:** [Bổ sung]
- **Giảng viên hướng dẫn:** [Bổ sung họ và tên]
