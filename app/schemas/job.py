from pydantic import BaseModel
from typing import Optional, List, Any
from datetime import datetime


class JobCreate(BaseModel):
    filename: str


class JobStatusResponse(BaseModel):
    job_id: int
    status: str
    filename: str
    row_count_raw: Optional[int] = None
    row_count_clean: Optional[int] = None
    created_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    summary: Optional[dict] = None

    class Config:
        from_attributes = True


class JobListItem(BaseModel):
    id: int
    status: str
    filename: str
    row_count_raw: Optional[int] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class TransactionOut(BaseModel):
    id: int
    txn_id: Optional[str]
    date: Optional[str]
    merchant: Optional[str]
    amount: Optional[float]
    currency: Optional[str]
    status: Optional[str]
    category: Optional[str]
    account_id: Optional[str]
    notes: Optional[str]
    is_anomaly: bool
    anomaly_reason: Optional[str]
    llm_category: Optional[str]
    llm_failed: bool

    class Config:
        from_attributes = True


class JobResultsResponse(BaseModel):
    job_id: int
    status: str
    cleaned_transactions: List[TransactionOut]
    anomalies: List[TransactionOut]
    category_breakdown: dict
    summary: Optional[dict]
