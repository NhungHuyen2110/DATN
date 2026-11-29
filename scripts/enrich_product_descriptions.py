"""Deterministic Vietnamese prose. Dry-run by default; no AI/network clients.

Offline: --snapshot FILE --output PLAN
Live read-only: --database --output PLAN
Approved write: --database --apply --plan PLAN --journal NEW_FILE
Approved undo: --database --apply --rollback JOURNAL
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
FACTS = ('id', 'sku', 'name', 'category', 'brand', 'material', 'gemstone', 'collection')
VERSION = 1


def normalized(value):
    value = unicodedata.normalize('NFD', str(value or '').casefold()).replace('đ', 'd')
    return ' '.join(''.join(c for c in value if not unicodedata.combining(c)).split())


# Exact placeholders only: short but meaningful human descriptions are preserved.
PLACEHOLDERS = {normalized(value) for value in (
    '', '-', '...', 'N/A', 'null', 'none', 'placeholder', 'test', 'todo', 'TBD',
    'Mô tả sản phẩm', 'Chưa có mô tả', 'Đang cập nhật', 'Mô tả đang cập nhật',
    'Mô tả sản phẩm đang được cập nhật', 'Khám phá vẻ đẹp tinh tế trong từng chi tiết',
    'Thông tin sản phẩm, giá và tồn kho được tải từ Business API',
)}


def needs_description(value):
    return normalized(value).rstrip('.!…') in PLACEHOLDERS


def business_identities():
    with (ROOT / 'output/products.csv').open(encoding='utf-8-sig', newline='') as handle:
        return {(int(row['ProductID']), row['SKU']) for row in csv.DictReader(handle)}


def exclusion(row, identities):
    # Fail closed: all non-source products need separate business verification.
    # ID 501 / SKU 111111111111 was explicitly confirmed as test data by the user.
    if row['id'] == 501 and row['sku'] == '111111111111':
        return 'confirmed_test_product'
    values = ' '.join(normalized(row.get(key)) for key in FACTS if key != 'id')
    if re.search(r'\b(?:qa\w*|test\w*|synthetic\w*|fixture\w*|e2e\w*)\b|kiem thu|du lieu thu', values):
        return 'qa_marker'
    if (row['id'], row['sku']) not in identities:
        return 'outside_verified_business_catalog'
    return None


CATEGORY_COPY = {
    'nhan': (
        'Bạn có thể kết hợp mẫu nhẫn này với trang phục thường ngày để tạo điểm nhấn cho đôi tay.',
        'Khi phối nhẫn cùng phụ kiện khác, bạn có thể chọn số lượng vừa phải để tổng thể trang phục hài hòa.',
        'Mẫu nhẫn là một gợi ý để bạn thể hiện sở thích qua những chi tiết nhỏ trong cách phối trang sức.',
    ),
    'bong tai': (
        'Bạn có thể dùng đôi bông tai làm điểm nhấn gần gương mặt khi lựa chọn trang phục theo phong cách riêng.',
        'Khi phối bông tai, hãy cân nhắc kiểu tóc và phụ kiện đi kèm để tạo tổng thể hài hòa.',
        'Mẫu bông tai gợi thêm một lựa chọn cho những ai thích thay đổi điểm nhấn trong cách phối phụ kiện.',
    ),
    'day chuyen': (
        'Bạn có thể phối dây chuyền cùng kiểu cổ áo phù hợp để tạo điểm nhấn cho phần thân trên.',
        'Khi kết hợp dây chuyền với bông tai, bạn có thể chọn một phụ kiện làm điểm nhấn chính cho trang phục.',
        'Mẫu dây chuyền gợi ý một cách thể hiện gu thẩm mỹ qua phụ kiện được chọn cho phần cổ áo.',
    ),
    'lac tay': (
        'Bạn có thể dùng lắc tay làm điểm nhấn ở cổ tay khi phối cùng trang phục theo sở thích.',
        'Khi phối lắc tay với nhẫn, hãy cân nhắc số lượng phụ kiện để tổng thể đôi tay hài hòa.',
        'Mẫu lắc tay là một gợi ý cho bạn khi muốn làm mới cách phối phụ kiện ở cổ tay.',
    ),
    'vong tay': (
        'Bạn có thể phối vòng tay với trang phục thường ngày để tạo điểm nhấn theo phong cách riêng.',
        'Khi kết hợp vòng tay cùng đồng hồ hoặc nhẫn, bạn có thể ưu tiên cách phối phù hợp với sở thích.',
        'Mẫu vòng tay gợi thêm một lựa chọn để bạn thể hiện cá tính qua những phụ kiện ở cổ tay.',
    ),
    'charm': (
        'Bạn có thể tham khảo mẫu charm này khi tìm ý tưởng phối phụ kiện mang dấu ấn cá nhân.',
        'Khi chọn charm để phối cùng phụ kiện đang có, hãy kiểm tra sự tương thích trước khi quyết định.',
        'Mẫu charm là gợi ý cho những ai muốn kể câu chuyện riêng qua cách lựa chọn và kết hợp trang sức.',
    ),
}


def generate(row):
    for field in FACTS:
        if field != 'id' and (not isinstance(row.get(field), str) or not row[field].strip()):
            raise ValueError(f'Missing source fact: {row["id"]}/{field}')
    index = int(hashlib.sha256(str(row['id']).encode()).hexdigest()[:8], 16)
    openings = (
        f'{row["name"]} là mẫu {row["category"].lower()} của {row["brand"]}, thuộc bộ sưu tập {row["collection"]}.',
        f'Thuộc bộ sưu tập {row["collection"]} của {row["brand"]}, {row["name"]} là một lựa chọn trong danh mục {row["category"].lower()}.',
        f'Trong danh mục {row["category"].lower()}, {row["name"]} mang tên thương hiệu {row["brand"]} và thuộc bộ sưu tập {row["collection"]}.',
    )
    # Use the actual gemstone field, never infer stones or metal from the product name.
    if normalized(row['gemstone']) in {'khong', 'khong da', 'khong gan da', 'none', 'no gemstone'}:
        material = f'Mẫu trang sức sử dụng chất liệu {row["material"]} và không gắn đá.'
    else:
        material = (
            f'Chất liệu {row["material"]} được kết hợp cùng đá {row["gemstone"]} trong mẫu trang sức này.',
            f'Mẫu trang sức sử dụng {row["material"]} cùng đá {row["gemstone"]}, gợi thêm lựa chọn khi bạn tìm phụ kiện theo chất liệu yêu thích.',
            f'Với chất liệu {row["material"]} và đá {row["gemstone"]}, sản phẩm là một gợi ý để bạn tham khảo khi lựa chọn trang sức.',
        )[(index // 9) % 3]
    choices = CATEGORY_COPY.get(normalized(row['category']), (
        'Bạn có thể tham khảo mẫu trang sức này khi lựa chọn phụ kiện phù hợp với sở thích và cách phối trang phục của mình.',
    ))
    description = ' '.join((openings[index % 3], material, choices[(index // 3) % len(choices)]))
    if not 40 <= len(description.split()) <= 80:
        raise ValueError(f'Description outside 40–80 words: {row["id"]}')
    return description


def make_plan(rows, identities=None):
    identities = business_identities() if identities is None else identities
    changes, excluded, preserved = [], [], 0
    for row in rows:
        reason = exclusion(row, identities)
        if reason:
            excluded.append({'id': row['id'], 'sku': row['sku'], 'reason': reason})
        elif needs_description(row.get('description')):
            changes.append({**{key: row[key] for key in FACTS},
                            'before': row.get('description'), 'after': generate(row)})
        else:
            preserved += 1
    return {'version': VERSION, 'total': len(rows), 'needs_update': len(changes),
            'preserved': preserved, 'excluded': excluded, 'changes': changes}


def read_database(engine):
    from sqlalchemy import inspect, text
    with engine.connect() as connection:
        if engine.dialect.name == 'postgresql':
            connection.execute(text('SET TRANSACTION READ ONLY'))
        columns = {column['name'] for column in inspect(connection).get_columns('products')}
        description = 'p.description' if 'description' in columns else 'NULL AS description'
        rows = connection.execute(text(f'''SELECT p.id,p.sku,p.name,{description},
            c.name AS category,b.name AS brand,m.name AS material,
            g.name AS gemstone,col.name AS collection FROM products p
            JOIN categories c ON c.id=p.category_id JOIN brands b ON b.id=p.brand_id
            JOIN materials m ON m.id=p.material_id JOIN gemstones g ON g.id=p.gemstone_id
            JOIN collections col ON col.id=p.collection_id ORDER BY p.id''')).mappings().all()
        return [dict(row) for row in rows]


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_new(path, value):
    # Exclusive creation prevents accidentally replacing review or recovery evidence.
    with Path(path).open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
        handle.flush()
        os.fsync(handle.fileno())


def apply_plan(engine, plan, journal=None, rollback=False):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models import Product, Category, Brand, Material, Gemstone, Collection
    from app.services import product_index_jobs  # register the existing ORM outbox hook

    if plan.get('version') != VERSION:
        raise ValueError('Unsupported plan version')
    identities = business_identities()
    seen = set()
    with Session(engine, autoflush=False) as db, db.begin():
        for change in sorted(plan['changes'], key=lambda item: item['id']):
            if change['id'] in seen:
                raise ValueError('Duplicate product in plan')
            seen.add(change['id'])
            product = db.scalar(select(Product).where(Product.id == change['id']).with_for_update())
            if product is None:
                raise ValueError('Product no longer exists')
            row = dict(id=product.id, sku=product.sku, name=product.name)
            for key, model in (('category', Category), ('brand', Brand), ('material', Material),
                               ('gemstone', Gemstone), ('collection', Collection)):
                # Keep source facts stable until the description transaction commits.
                lookup = db.scalar(select(model).where(model.id == getattr(product, key + '_id')).with_for_update())
                row[key] = lookup.name
            if exclusion(row, identities) or any(row[key] != change[key] for key in FACTS):
                raise ValueError('Product scope or source facts changed; regenerate/review plan')
            if not needs_description(change['before']) or change['after'] != generate(row):
                raise ValueError('Unrecognized generated content; regenerate/review plan')
            expected, target = (change['after'], change['before']) if rollback else (change['before'], change['after'])
            if product.description == target:
                continue  # Replaying an already applied plan/rollback is harmless.
            if product.description != expected:
                raise ValueError('Description changed since review; refusing to overwrite')
            product.description = target
        if journal is not None:
            write_new(journal, plan)  # Recovery data exists BEFORE any DB flush/commit.
        db.flush()  # ORM outbox behavior is identical to normal Admin edits.


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--snapshot', type=Path)
    source.add_argument('--database', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--journal', type=Path)
    parser.add_argument('--rollback', type=Path)
    args = parser.parse_args()
    if args.apply and (not args.database or args.output or args.plan and args.rollback or
                       not (args.rollback or args.plan and args.journal)):
        parser.error('--apply requires --database and either --plan + --journal or --rollback')
    if not args.apply and (args.plan or args.journal or args.rollback):
        parser.error('Write/rollback arguments require explicit --apply')
    if args.database:
        sys.path[:0] = [str(ROOT), str(ROOT / 'backend')]
        from app.core.database import engine
    if args.apply:
        plan = load_json(args.rollback or args.plan)
        apply_plan(engine, plan, args.journal, bool(args.rollback))
        print('Transaction complete; descriptions only (plus existing indexing outbox if enabled).')
        return
    snapshot = load_json(args.snapshot) if args.snapshot else None
    rows = (snapshot['products'] if isinstance(snapshot, dict) else snapshot) if args.snapshot else read_database(engine)
    plan = make_plan(rows)
    if args.output:
        write_new(args.output, plan)
    print(json.dumps({**{key: value for key, value in plan.items() if key != 'changes'},
                      'samples': plan['changes'][:10]}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
