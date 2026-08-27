from datetime import datetime
from typing import List

from pydantic import BaseModel


class WarehouseBase(BaseModel):
    name: str


class WarehouseCreate(WarehouseBase):
    pass


class WarehouseOut(WarehouseBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class ProductOut(BaseModel):
    id: int
    name: str
    unit: str

    class Config:
        from_attributes = True


class StockOut(BaseModel):
    id: int
    warehouse_id: int
    product_id: int
    quantity: float
    product: ProductOut

    class Config:
        from_attributes = True


class ReceiptItemCreate(BaseModel):
    product_id: int
    quantity: float


class ReceiptCreate(BaseModel):
    warehouse_id: int
    supplier: str | None = None
    items: List[ReceiptItemCreate]


class ReceiptItemOut(BaseModel):
    id: int
    product_id: int
    quantity: float

    class Config:
        from_attributes = True


class ReceiptOut(BaseModel):
    id: int
    warehouse_id: int
    supplier: str | None
    created_at: datetime
    items: List[ReceiptItemOut]

    class Config:
        from_attributes = True


class OrderCreate(BaseModel):
    client_name: str
    status: str = "new"


class OrderOut(BaseModel):
    id: int
    client_name: str
    status: str
    created_at: datetime

    class Config:
        from_attributes = True


class KIZCreate(BaseModel):
    code: str
    status: str = "created"


class KIZOut(BaseModel):
    id: int
    code: str
    status: str
    created_at: datetime

    class Config:
        from_attributes = True


class TZCreate(BaseModel):
    title: str
    status: str = "draft"


class TZOut(BaseModel):
    id: int
    title: str
    status: str
    created_at: datetime

    class Config:
        from_attributes = True
