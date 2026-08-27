import csv
import json
import re
import zipfile
from datetime import datetime, timezone
import xml.etree.ElementTree as ET
from io import BytesIO, StringIO
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from openpyxl import load_workbook
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session, joinedload

from .db import Base, engine, get_db
from .models import (
    FuraBagScan,
    FuraReceipt,
    KIZ,
    MarketplaceProduct,
    PieceOrder,
    PieceOrderItem,
    UnassignedInventory,
    Warehouse,
)

app = FastAPI(title="WMS Terminal", version="0.2.0")
templates = Jinja2Templates(directory="/frontend/templates")
app.mount("/static", StaticFiles(directory="/frontend/static"), name="static")


XLSX_NS = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def receipt_redirect(message: str, success_link: str = "") -> RedirectResponse:
    params: dict[str, str] = {"message": message}
    if success_link:
        params["success_link"] = success_link
    return RedirectResponse(url=f"/receipt?{urlencode(params)}", status_code=303)


def _parse_xlsx_raw(file_bytes: bytes) -> list[dict]:
    with zipfile.ZipFile(BytesIO(file_bytes)) as archive:
        names = archive.namelist()
        sst: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for si in root.findall("a:si", XLSX_NS):
                texts = [t.text or "" for t in si.findall(".//a:t", XLSX_NS)]
                sst.append("".join(texts))

        sheet_files = [name for name in names if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")]
        rows_out: list[dict] = []
        for sheet_file in sheet_files:
            root = ET.fromstring(archive.read(sheet_file))
            rows = root.findall(".//a:sheetData/a:row", XLSX_NS)
            if not rows:
                continue

            parsed_rows: list[list[str]] = []
            for row in rows:
                cell_values: list[str] = []
                for cell in row.findall("a:c", XLSX_NS):
                    cell_type = cell.attrib.get("t")
                    value_node = cell.find("a:v", XLSX_NS)
                    inline_node = cell.find("a:is", XLSX_NS)
                    value = ""
                    if cell_type == "s" and value_node is not None and value_node.text is not None:
                        idx = int(value_node.text)
                        value = sst[idx] if idx < len(sst) else ""
                    elif cell_type == "inlineStr" and inline_node is not None:
                        texts = [t.text or "" for t in inline_node.findall(".//a:t", XLSX_NS)]
                        value = "".join(texts)
                    elif value_node is not None and value_node.text is not None:
                        value = value_node.text
                    cell_values.append(value)

                if any(str(v).strip() for v in cell_values):
                    parsed_rows.append(cell_values)

            if len(parsed_rows) < 2:
                continue
            headers = [normalize_key(x) for x in parsed_rows[0]]
            for values in parsed_rows[1:]:
                rows_out.append({headers[i] if i < len(headers) else f"col_{i+1}": values[i] for i in range(len(values))})

        return rows_out


def parse_xlsx_rows(file_bytes: bytes) -> list[dict]:
    workbook = load_workbook(filename=BytesIO(file_bytes), read_only=True, data_only=True)
    alias_hints = {
        normalize_key(x)
        for x in [
            "артикул",
            "артикул продавца",
            "артикул мп",
            "barcode",
            "баркод",
            "штрихкод",
            "название",
            "название товара",
            "размер",
            "nmid",
            "sku",
            "vendorcode",
        ]
    }

    all_rows: list[dict] = []
    for ws in workbook.worksheets:
        sheet_rows = list(ws.iter_rows(values_only=True))
        if not sheet_rows:
            continue

        header_idx = 0
        best_score = -1
        for idx, row in enumerate(sheet_rows[:25]):
            values = [normalize_key(cell) for cell in row if cell is not None and str(cell).strip()]
            score = sum(1 for value in values if value in alias_hints)
            if score > best_score:
                best_score = score
                header_idx = idx

        raw_headers = list(sheet_rows[header_idx]) if header_idx < len(sheet_rows) else []
        headers = [normalize_key(cell) if cell is not None else "" for cell in raw_headers]
        if not any(headers):
            continue

        for row in sheet_rows[header_idx + 1 :]:
            if row is None:
                continue
            values = list(row)
            if all(v in (None, "") for v in values):
                continue
            all_rows.append({headers[i] if i < len(headers) else f"col_{i+1}": values[i] for i in range(len(values))})

    # Some WB files have broken dimensions for openpyxl read_only path.
    # Fallback to raw XML parser when we unexpectedly got almost no rows.
    if len(all_rows) <= 1 and zipfile.is_zipfile(BytesIO(file_bytes)):
        raw_rows = _parse_xlsx_raw(file_bytes)
        if len(raw_rows) > len(all_rows):
            return raw_rows
    return all_rows


def parse_csv_rows(file_bytes: bytes) -> list[dict]:
    content = file_bytes.decode("utf-8-sig", errors="ignore")
    sample = content[:4096]
    delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.DictReader(StringIO(content), delimiter=delimiter)
    rows: list[dict] = []
    for row in reader:
        if not row:
            continue
        if all((value is None or str(value).strip() == "") for value in row.values()):
            continue
        rows.append(row)
    return rows


def normalize_key(value: str | None) -> str:
    if value is None:
        return ""
    return str(value).strip().lower().replace("ё", "е")


def get_field(row: dict, aliases: list[str]) -> str:
    alias_set = {normalize_key(alias) for alias in aliases}
    for key, value in row.items():
        if normalize_key(key) in alias_set:
            return str(value or "").strip()
    return ""


def clean_cell(value: str) -> str:
    cleaned = str(value or "").strip()
    if cleaned.startswith("'"):
        cleaned = cleaned[1:]
    return cleaned


def extract_size_from_article(article: str) -> str:
    text = clean_cell(article).lower()
    match = re.search(r"_([a-zа-я0-9]+)\s*р\b", text, flags=re.IGNORECASE)
    if match:
        return match.group(1).upper()
    match = re.search(r"_([a-zа-я0-9]+)$", text, flags=re.IGNORECASE)
    if match:
        return match.group(1).upper()
    return ""


def base_article(article: str) -> str:
    text = clean_cell(article)
    size = extract_size_from_article(text)
    if not text:
        return ""
    if size:
        text = re.sub(r"_([a-zа-я0-9]+)\s*[рР]\b", "", text, flags=re.IGNORECASE)
        text = re.sub(r"_([a-zа-я0-9]+)$", "", text, flags=re.IGNORECASE)
    return text.strip()


def parse_catalog_rows(filename: str, file_bytes: bytes) -> list[dict]:
    lower = filename.lower()
    if lower.startswith("~$"):
        return []
    if lower.endswith(".csv"):
        return parse_csv_rows(file_bytes)
    return parse_xlsx_rows(file_bytes)


def seed_data(db: Session) -> None:
    if db.query(Warehouse).count() == 0:
        db.add_all([Warehouse(name="Макс"), Warehouse(name="Рома"), Warehouse(name="Давид")])
    db.commit()


def migrate_piece_orders_schema() -> None:
    """Перенос старой схемы piece_orders (товар в шапке) в заказ + позиции."""
    insp = inspect(engine)
    if "piece_orders" not in insp.get_table_names():
        Base.metadata.create_all(bind=engine)
        return

    Base.metadata.create_all(bind=engine)
    cols = {c["name"] for c in insp.get_columns("piece_orders")}
    if "product_id" not in cols:
        return

    db = next(get_db())
    try:
        if db.query(PieceOrderItem).count() == 0:
            rows = db.execute(
                text(
                    "SELECT id, product_id, size, bags_count FROM piece_orders "
                    "WHERE product_id IS NOT NULL"
                )
            ).fetchall()
            for row in rows:
                db.add(
                    PieceOrderItem(
                        order_id=row.id,
                        product_id=row.product_id,
                        size=row.size,
                        bags_count=row.bags_count or 0,
                    )
                )
            db.commit()

        with engine.begin() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS piece_orders_new (
                        id INTEGER PRIMARY KEY,
                        warehouse_id INTEGER NOT NULL,
                        legal_entity VARCHAR NOT NULL,
                        status VARCHAR NOT NULL DEFAULT 'created',
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY(warehouse_id) REFERENCES warehouses(id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    INSERT OR IGNORE INTO piece_orders_new (id, warehouse_id, legal_entity, status, created_at)
                    SELECT id, warehouse_id, legal_entity, status, created_at FROM piece_orders
                    """
                )
            )
            conn.execute(text("DROP TABLE piece_orders"))
            conn.execute(text("ALTER TABLE piece_orders_new RENAME TO piece_orders"))
            conn.execute(text("PRAGMA foreign_keys=ON"))
    finally:
        db.close()


def migrate_piece_order_supplier_column() -> None:
    insp = inspect(engine)
    if "piece_orders" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("piece_orders")}
    if "supplier" in cols:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE piece_orders ADD COLUMN supplier VARCHAR NOT NULL DEFAULT ''"))


def migrate_piece_order_item_columns() -> None:
    insp = inspect(engine)
    if "piece_order_items" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("piece_order_items")}
    alters = []
    if "pieces_per_bag" not in cols:
        alters.append("ALTER TABLE piece_order_items ADD COLUMN pieces_per_bag INTEGER")
    if "multiplicity" not in cols:
        alters.append("ALTER TABLE piece_order_items ADD COLUMN multiplicity INTEGER NOT NULL DEFAULT 1")
    if "total_pieces" not in cols:
        alters.append("ALTER TABLE piece_order_items ADD COLUMN total_pieces INTEGER")
    if "kits_count" not in cols:
        alters.append("ALTER TABLE piece_order_items ADD COLUMN kits_count INTEGER")
    if not alters:
        return
    with engine.begin() as conn:
        for stmt in alters:
            conn.execute(text(stmt))


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(bind=engine)
    migrate_piece_orders_schema()
    migrate_piece_order_supplier_column()
    migrate_piece_order_item_columns()
    db = next(get_db())
    try:
        seed_data(db)
    finally:
        db.close()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/actions", response_class=HTMLResponse)
def actions_page(request: Request, message: str = "", db: Session = Depends(get_db)):
    orders = (
        db.query(PieceOrder)
        .options(
            joinedload(PieceOrder.items).joinedload(PieceOrderItem.product),
            joinedload(PieceOrder.warehouse),
        )
        .order_by(PieceOrder.id.desc())
        .all()
    )
    orders_view = []
    for order in orders:
        total_bags = sum(item.bags_count for item in order.items)
        orders_view.append(
            {
                "order": order,
                "total_bags": total_bags,
                "positions_count": len(order.items),
            }
        )
    context = {
        "request": request,
        "orders_view": orders_view,
        "tz_list": [],
        "kiz_list": db.query(KIZ).order_by(KIZ.id.desc()).limit(30).all(),
        "message": message,
    }
    return templates.TemplateResponse("actions.html", context)


@app.get("/warehouse", response_class=HTMLResponse)
def warehouse_page(request: Request, db: Session = Depends(get_db)):
    items = db.query(UnassignedInventory).order_by(UnassignedInventory.id.desc()).all()
    return templates.TemplateResponse("warehouse.html", {"request": request, "items": items})


@app.get("/receipt", response_class=HTMLResponse)
def receipt_page(request: Request, message: str = "", success_link: str = "", db: Session = Depends(get_db)):
    warehouses = db.query(Warehouse).order_by(Warehouse.id).all()
    products = db.query(MarketplaceProduct).order_by(MarketplaceProduct.id.desc()).all()
    pending = db.query(FuraReceipt).filter(FuraReceipt.status == "in_progress").order_by(FuraReceipt.id.desc()).all()
    return templates.TemplateResponse(
        "receipt.html",
        {
            "request": request,
            "warehouses": warehouses,
            "products": products,
            "pending_fura": pending,
            "message": message,
            "success_link": success_link,
        },
    )


@app.post("/warehouses/add")
def add_warehouse(name: str = Form(...), db: Session = Depends(get_db)):
    clean_name = name.strip()
    if clean_name and db.query(Warehouse).filter(Warehouse.name == clean_name).first() is None:
        db.add(Warehouse(name=clean_name))
        db.commit()
    return RedirectResponse(url="/receipt", status_code=303)


@app.post("/warehouses/delete")
def delete_warehouse(warehouse_id: int = Form(...), db: Session = Depends(get_db)):
    used = (
        db.query(FuraReceipt).filter(FuraReceipt.warehouse_id == warehouse_id).count()
        + db.query(UnassignedInventory).filter(UnassignedInventory.warehouse_id == warehouse_id).count()
        + db.query(PieceOrder).filter(PieceOrder.warehouse_id == warehouse_id).count()
    )
    if used > 0:
        return RedirectResponse(
            url="/receipt?message=Склад нельзя удалить: он уже используется в операциях.",
            status_code=303,
        )
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if warehouse is not None:
        db.delete(warehouse)
        db.commit()
    return RedirectResponse(url="/receipt?message=Склад удален.", status_code=303)


@app.post("/receipt/fura")
async def receipt_fura(
    warehouse_id: int = Form(...),
    product_name: str = Form(...),
    expected_bags: int = Form(...),
    article: str = Form(""),
    barcode: str = Form(""),
    supplier_article: str = Form(""),
    xlsx_file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    file_bytes = await xlsx_file.read()
    rows = parse_xlsx_rows(file_bytes)
    receipt = FuraReceipt(
        warehouse_id=warehouse_id,
        expected_bags=expected_bags,
        product_name=product_name.strip(),
        scanned_bags=0,
        status="in_progress",
    )
    db.add(receipt)
    db.flush()

    matched_count = 0
    for row in rows:
        row_name = str(row.get("name", row.get("название", "")) or "").strip()
        kiz_code = str(row.get("kiz", row.get("киз", row.get("код", ""))) or "").strip()
        if not kiz_code:
            continue
        if row_name and row_name != product_name.strip():
            continue
        db.add(FuraBagScan(receipt_id=receipt.id, kiz_code=kiz_code, product_name=row_name, scan_source="xlsx"))
        matched_count += 1

    receipt.scanned_bags = matched_count
    if matched_count >= expected_bags:
        receipt.status = "completed"
        db.add(
            UnassignedInventory(
                warehouse_id=warehouse_id,
                article=article or None,
                barcode=barcode or None,
                product_name=product_name.strip(),
                supplier_article=supplier_article or None,
                quantity=float(expected_bags),
                legal_entity=None,
                source="fura",
            )
        )
        message = "Оприход успешно завершен. Товар отправлен в 'оприходованный, но не назначенный'."
        db.commit()
        return receipt_redirect(message, success_link="warehouse")
    message = (
        f"Сканов недостаточно: {matched_count}/{expected_bags}. "
        f"Используйте 'Разорвать мешок' для дозаполнения по КИЗ."
    )
    db.commit()
    return receipt_redirect(message)


@app.post("/receipt/fura/break")
def break_bag(receipt_id: int = Form(...), kiz_code: str = Form(...), db: Session = Depends(get_db)):
    receipt = db.query(FuraReceipt).filter(FuraReceipt.id == receipt_id).first()
    if receipt is None or receipt.status == "completed":
        return RedirectResponse(url="/receipt?message=Приход не найден или уже закрыт.", status_code=303)

    clean_kiz = kiz_code.strip()
    db.add(FuraBagScan(receipt_id=receipt.id, kiz_code=clean_kiz, product_name=receipt.product_name, scan_source="manual"))
    if db.query(KIZ).filter(KIZ.code == clean_kiz).first() is None:
        db.add(KIZ(code=clean_kiz, status="manual_added"))
    receipt.scanned_bags += 1

    if receipt.scanned_bags >= receipt.expected_bags:
        receipt.status = "completed"
        db.add(
            UnassignedInventory(
                warehouse_id=receipt.warehouse_id,
                article=None,
                barcode=None,
                product_name=receipt.product_name,
                supplier_article=None,
                quantity=float(receipt.expected_bags),
                legal_entity=None,
                source="fura",
            )
        )
        message = "Мешок дозаполнен. Приход завершен и отправлен в не назначенные."
        db.commit()
        return receipt_redirect(message, success_link="warehouse")
    message = f"Мешок дозаполнен. Текущий прогресс: {receipt.scanned_bags}/{receipt.expected_bags}."
    db.commit()
    return receipt_redirect(message)


@app.post("/inventory/assign-legal")
def assign_legal(item_id: int = Form(...), legal_entity: str = Form(...), db: Session = Depends(get_db)):
    item = db.query(UnassignedInventory).filter(UnassignedInventory.id == item_id).first()
    if item:
        item.legal_entity = legal_entity.strip() or "Заглушка Юр.Лица"
        db.commit()
    return RedirectResponse(url="/warehouse", status_code=303)


@app.post("/actions/catalog/import")
async def import_catalog(
    marketplace: str = Form(...),
    xlsx_file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    uploaded_name = xlsx_file.filename or ""
    file_bytes = await xlsx_file.read()
    if uploaded_name.lower().startswith("~$"):
        return RedirectResponse(url="/actions?message=Выбран временный файл Excel (~$...). Закройте Excel и выберите основной файл.", status_code=303)
    rows = parse_catalog_rows(xlsx_file.filename or "", file_bytes)
    imported_count = 0
    for row in rows:
        # Ozon and WB exports use different headers; keep dedicated alias sets.
        if marketplace == "wb":
            mp_article = clean_cell(
                get_field(row, ["nmid", "nm id", "артикул wb", "артикул товара", "wb article", "sku"])
            )
            seller_article = clean_cell(
                get_field(
                    row,
                    [
                        "артикул продавца",
                        "артикул продавца wb",
                        "артикул",
                        "vendorcode",
                        "vendor code",
                    ],
                )
            )
            barcode = clean_cell(
                get_field(
                    row,
                    [
                        "баркод",
                        "barcode",
                        "баркод товара",
                        "штрихкод",
                        "шк",
                        "shk",
                        "баркод(ы)",
                    ],
                )
            )
            name = clean_cell(get_field(row, ["название", "название товара", "предмет", "наименование"]))
            composition = clean_cell(get_field(row, ["состав", "composition", "материал"]))
            growth = clean_cell(get_field(row, ["рост", "ростовка", "growth"]))
            size = clean_cell(get_field(row, ["размер", "российский размер", "тех размер", "size"]))
        else:
            # For Ozon we keep seller article as the primary article visible in UI.
            # Ozon Product ID is a platform id and should not replace article like "10044_27р".
            mp_article = clean_cell(get_field(row, ["артикул", "артикул продавца", "seller_article", "артикул мп", "mp_article"]))
            seller_article = clean_cell(
                get_field(
                    row,
                    [
                        "артикул продавца",
                        "артикул",
                        "seller_article",
                        "vendorcode",
                        "vendor code",
                        "артикул поставщика",
                    ],
                )
            )
            barcode = clean_cell(get_field(row, ["баркод", "barcode", "штрихкод", "shk", "шк", "barcode товара"]))
            name = clean_cell(get_field(row, ["название", "название товара", "name"]))
            composition = clean_cell(get_field(row, ["состав", "composition"]))
            growth = clean_cell(get_field(row, ["рост", "growth", "ростовка"]))
            size = clean_cell(get_field(row, ["размер", "size"]))

        if not any([mp_article, seller_article, barcode, name]):
            continue
        if not mp_article:
            mp_article = seller_article
        if not seller_article:
            seller_article = mp_article
        if not barcode:
            barcode = f"NO_BARCODE_{marketplace}_{mp_article}_{seller_article}"
        if not name:
            name = seller_article or mp_article
        if not size:
            size = extract_size_from_article(seller_article) or extract_size_from_article(mp_article)

        db.add(
            MarketplaceProduct(
                marketplace=marketplace,
                mp_article=mp_article,
                seller_article=seller_article,
                barcode=barcode,
                name=name,
                composition=composition,
                growth=growth,
                size=size,
            )
        )
        imported_count += 1
    db.commit()
    if imported_count == 0:
        return RedirectResponse(
            url="/actions?message=Импортировано 0. Для WB: проверьте, что выбран основной файл (не ~$) и в нем есть колонки Артикул продавца/Артикул WB/Баркод.",
            status_code=303,
        )
    return RedirectResponse(url=f"/actions?message=Импортировано карточек: {imported_count}", status_code=303)


@app.get("/products/lookup")
def lookup_product(
    barcode: str = "",
    article: str = "",
    supplier_article: str = "",
    name: str = "",
    db: Session = Depends(get_db),
):
    query = db.query(MarketplaceProduct)
    if barcode.strip():
        product = query.filter(MarketplaceProduct.barcode == barcode.strip()).first()
    elif article.strip():
        product = query.filter(MarketplaceProduct.mp_article == article.strip()).first()
        if product is None:
            product = query.filter(MarketplaceProduct.seller_article == article.strip()).first()
    elif supplier_article.strip():
        product = query.filter(MarketplaceProduct.seller_article == supplier_article.strip()).first()
    elif name.strip():
        product = query.filter(MarketplaceProduct.name.ilike(f"%{name.strip()}%")).first()
    else:
        product = None

    if product is None:
        return JSONResponse({"found": False})

    return JSONResponse(
        {
            "found": True,
            "item": {
                "article": product.mp_article,
                "supplier_article": product.seller_article,
                "barcode": product.barcode,
                "name": product.name,
                "size": product.size or extract_size_from_article(product.seller_article) or extract_size_from_article(product.mp_article),
            },
        }
    )


@app.get("/products/search")
def search_products(q: str = "", db: Session = Depends(get_db)):
    query_text = q.strip()
    if len(query_text) < 2:
        return JSONResponse({"items": []})

    found = (
        db.query(MarketplaceProduct)
        .filter(
            (MarketplaceProduct.mp_article.ilike(f"{query_text}%"))
            | (MarketplaceProduct.seller_article.ilike(f"{query_text}%"))
            | (MarketplaceProduct.name.ilike(f"%{query_text}%"))
        )
        .order_by(MarketplaceProduct.id.desc())
        .limit(40)
        .all()
    )
    items = [
        {
            "id": product.id,
            "article": product.mp_article,
            "supplier_article": product.seller_article,
            "name": product.name,
            "barcode": product.barcode,
            "size": product.size or extract_size_from_article(product.seller_article) or extract_size_from_article(product.mp_article),
            "base_article": base_article(product.seller_article or product.mp_article),
        }
        for product in found
    ]
    return JSONResponse({"items": items})


@app.post("/receipt/piece/bulk")
def create_piece_orders_bulk(
    warehouse_id: int = Form(...),
    supplier: str = Form(...),
    legal_entity: str = Form(...),
    lines_json: str = Form(...),
    db: Session = Depends(get_db),
):
    try:
        lines = json.loads(lines_json)
    except json.JSONDecodeError:
        return RedirectResponse(url="/receipt?message=Ошибка формата списка товаров.", status_code=303)

    order = PieceOrder(
        warehouse_id=warehouse_id,
        supplier=supplier.strip(),
        legal_entity=legal_entity.strip() or "Заглушка Юр.Лица",
        status="created",
        created_at=datetime.now(timezone.utc),
    )
    db.add(order)
    db.flush()

    created_items = 0
    total_bags = 0
    for line in lines:
        if not isinstance(line, dict):
            continue

        barcode = str(line.get("barcode", "")).strip()
        bags_count = int(line.get("bags_count", 0) or 0)
        pieces_per_bag = int(line.get("pieces_per_bag", 0) or 0)
        multiplicity = int(line.get("multiplicity", 1) or 1)
        if multiplicity <= 0:
            multiplicity = 1
        total_pieces = pieces_per_bag * bags_count
        kits_count = total_pieces // multiplicity if multiplicity else 0
        size = str(line.get("size", "")).strip()
        product_id_raw = line.get("product_id")
        product = None

        if product_id_raw:
            product = db.query(MarketplaceProduct).filter(MarketplaceProduct.id == int(product_id_raw)).first()
        if product is None and barcode:
            product = db.query(MarketplaceProduct).filter(MarketplaceProduct.barcode == barcode).first()
        if product is None or bags_count <= 0:
            continue

        db.add(
            PieceOrderItem(
                order_id=order.id,
                product_id=product.id,
                size=size or product.size,
                bags_count=bags_count,
                pieces_per_bag=pieces_per_bag or None,
                multiplicity=multiplicity,
                total_pieces=total_pieces,
                kits_count=kits_count,
            )
        )
        created_items += 1
        total_bags += bags_count

    if created_items == 0:
        db.rollback()
        return RedirectResponse(url="/receipt?message=Не добавлено ни одной позиции в заказ.", status_code=303)

    db.commit()
    return receipt_redirect(
        f"Создан заказ #{order.id}: {created_items} поз., всего {total_bags} мешков",
        success_link="actions",
    )
