from datetime import datetime
from typing import Any
from pydantic import BaseModel, EmailStr, Field, field_validator

from app.constants import DocumentType


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=72)

    @field_validator("full_name", "email", mode="before")
    @classmethod
    def _strip_whitespace(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=72)

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class UserResponse(BaseModel):
    id: int
    full_name: str
    email: EmailStr
    is_admin: bool = False
    created_at: datetime

    model_config = {"from_attributes": True}


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class BoardInfo(BaseModel):
    key: str
    label: str
    short_label: str


class DocumentTypeInfo(BaseModel):
    key: str
    label: str
    short_description: str
    requires_board: bool = False
    expected_code_type: str = "qr"
    boards: list[BoardInfo] = []
    expected_fields: list[str]


class DocumentCategoryResponse(BaseModel):
    id: int
    category_code: str
    document_type: str
    board: str | None = None
    name: str
    description: str
    expected_fields: list[str]
    created_at: datetime


class ReferenceDocumentResponse(BaseModel):
    id: int
    document_code: str | None = None
    category_id: int | None = None
    document_type: DocumentType
    document_type_label: str
    board: str | None = None
    board_label: str | None = None
    is_system_reference: bool = False
    source_origin: str = "user_upload"
    institution_name: str
    document_version: str
    reference_file_path: str | None = None
    reference_source: str = "user_upload"
    reference_type: str = "user_reference"
    verification_status: str = "user_supplied"
    notes: str | None
    original_filename: str
    mime_type: str
    file_size: int
    sha256_hash: str
    extracted_fields: dict[str, Any]
    qr_payloads: list[dict[str, Any]]
    layout_metrics: dict[str, Any]
    ocr_engine_status: str
    preview_url: str | None
    created_at: datetime


class LibrarySlotStatusResponse(BaseModel):
    slot_key: str
    category_code: str = ""
    document_type: str
    board: str | None = None
    title: str
    folder: str
    available: bool
    genuine_available: bool = False
    fallback_available: bool = False
    status_label: str
    reference_count: int
    references: list[ReferenceDocumentResponse]


class FabricatedTestDocumentResponse(BaseModel):
    id: int
    test_code: str
    category_id: int
    document_type: str
    board: str | None = None
    board_or_institution: str
    tamper_type: str
    title: str
    description: str
    file_path: str
    mime_type: str
    file_size: int
    sha256_hash: str
    expected_outcome: str
    is_controlled_test: bool
    created_at: datetime


class UploadedDocumentResponse(BaseModel):
    id: int
    category_id: int | None = None
    document_type: str
    board: str | None = None
    original_filename: str
    file_path: str
    mime_type: str
    file_size: int
    sha256_hash: str
    upload_status: str
    created_at: datetime


class VerificationHistoryResponse(BaseModel):
    id: int
    uploaded_document_id: int
    verification_result_id: int
    legacy_record_id: int | None = None
    category_code: str
    original_filename: str
    status: str
    status_label: str
    summary: str
    created_at: datetime


class VerificationSummaryResponse(BaseModel):
    id: int
    document_type: DocumentType
    document_type_label: str
    board: str | None = None
    board_label: str | None = None
    original_filename: str
    file_size: int
    status: str
    status_label: str
    reference_id: int | None
    inconsistency_count: int
    created_at: datetime


class VerificationDetailResponse(BaseModel):
    id: int
    uploaded_document_id: int | None = None
    verification_result_id: int | None = None
    document_type: DocumentType
    document_type_label: str
    board: str | None = None
    board_label: str | None = None
    original_filename: str
    mime_type: str
    file_size: int
    sha256_hash: str
    status: str
    status_label: str
    reference_id: int | None
    extracted_info: dict[str, Any]
    qr_results: dict[str, Any]
    reference_comparison: dict[str, Any]
    inconsistencies: list[dict[str, Any]]
    suspicious_regions: list[dict[str, Any]]
    visual_analysis: dict[str, Any]
    explanation: str
    ocr_engine_status: str
    external_registry_status: str
    preview_url: str | None
    annotated_url: str | None
    created_at: datetime


class SystemCapabilitiesResponse(BaseModel):
    tesseract_available: bool
    tesseract_version: str | None
    opencv_available: bool
    qr_decoder_available: bool
    pdf_renderer_available: bool
    external_registry_connected: bool
    external_registry_message: str
    ai_detector_configured: bool = False
    ai_monthly_limit: int = 50
    ai_scans_used: int = 0
    ai_scans_remaining: int = 50
    max_upload_bytes: int
    allowed_extensions: list[str]
