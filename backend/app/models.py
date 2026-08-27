from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from .db import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Warehouse(Base):
    __tablename__ = "warehouses"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    stocks = relationship("Stock", back_populates="warehouse", cascade="all, delete-orphan")


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    unit = Column(String, nullable=False, default="bag")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    stocks = relationship("Stock", back_populates="product", cascade="all, delete-orphan")


class Stock(Base):
    __tablename__ = "stocks"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    quantity = Column(Float, nullable=False, default=0.0)

    warehouse = relationship("Warehouse", back_populates="stocks")
    product = relationship("Product", back_populates="stocks")


class Receipt(Base):
    __tablename__ = "receipts"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False)
    supplier = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    warehouse = relationship("Warehouse")
    items = relationship("ReceiptItem", back_populates="receipt", cascade="all, delete-orphan")


class ReceiptItem(Base):
    __tablename__ = "receipt_items"

    id = Column(Integer, primary_key=True, index=True)
    receipt_id = Column(Integer, ForeignKey("receipts.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(Float, nullable=False)

    receipt = relationship("Receipt", back_populates="items")
    product = relationship("Product")


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    client_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="new")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class KIZ(Base):
    __tablename__ = "kiz"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, nullable=False, index=True)
    status = Column(String, nullable=False, default="created")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TZ(Base):
    __tablename__ = "tz"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    status = Column(String, nullable=False, default="draft")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MarketplaceProduct(Base):
    __tablename__ = "marketplace_products"

    id = Column(Integer, primary_key=True, index=True)
    marketplace = Column(String, nullable=False)  # ozon / wb
    mp_article = Column(String, nullable=False)
    seller_article = Column(String, nullable=False)
    barcode = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    composition = Column(String, nullable=True)
    growth = Column(String, nullable=True)
    size = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UnassignedInventory(Base):
    __tablename__ = "unassigned_inventory"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    article = Column(String, nullable=True)
    barcode = Column(String, nullable=True)
    product_name = Column(String, nullable=False)
    supplier_article = Column(String, nullable=True)
    quantity = Column(Float, nullable=False, default=0.0)
    legal_entity = Column(String, nullable=True)
    source = Column(String, nullable=False, default="fura")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    warehouse = relationship("Warehouse")


class FuraReceipt(Base):
    __tablename__ = "fura_receipts"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    expected_bags = Column(Integer, nullable=False)
    scanned_bags = Column(Integer, nullable=False, default=0)
    product_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="in_progress")  # in_progress / completed
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    warehouse = relationship("Warehouse")
    scans = relationship("FuraBagScan", back_populates="receipt", cascade="all, delete-orphan")


class FuraBagScan(Base):
    __tablename__ = "fura_bag_scans"

    id = Column(Integer, primary_key=True, index=True)
    receipt_id = Column(Integer, ForeignKey("fura_receipts.id"), nullable=False, index=True)
    kiz_code = Column(String, nullable=False, index=True)
    product_name = Column(String, nullable=True)
    scan_source = Column(String, nullable=False, default="xlsx")  # xlsx / manual
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    receipt = relationship("FuraReceipt", back_populates="scans")


class PieceOrder(Base):
    """Заказ на покупной товар (шапка)."""

    __tablename__ = "piece_orders"

    id = Column(Integer, primary_key=True, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    supplier = Column(String, nullable=False, default="")
    legal_entity = Column(String, nullable=False)
    status = Column(String, nullable=False, default="created")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), default=utc_now, nullable=False)

    warehouse = relationship("Warehouse")
    items = relationship("PieceOrderItem", back_populates="order", cascade="all, delete-orphan")


class PieceOrderItem(Base):
    """Позиция в заказе на покупной товар."""

    __tablename__ = "piece_order_items"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(Integer, ForeignKey("piece_orders.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("marketplace_products.id"), nullable=False, index=True)
    size = Column(String, nullable=True)
    bags_count = Column(Integer, nullable=False)
    pieces_per_bag = Column(Integer, nullable=True)
    multiplicity = Column(Integer, nullable=False, default=1)
    total_pieces = Column(Integer, nullable=True)
    kits_count = Column(Integer, nullable=True)

    order = relationship("PieceOrder", back_populates="items")
    product = relationship("MarketplaceProduct")
