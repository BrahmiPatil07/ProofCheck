from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    supabase_uid = Column(String(64), unique=True, index=True, nullable=True)
    full_name = Column(String(120), nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    is_admin = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    references = relationship(
        "ReferenceDocument",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    uploaded_documents = relationship(
        "UploadedDocument",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    verifications = relationship(
        "VerificationRecord",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    history_entries = relationship(
        "VerificationHistory",
        back_populates="user",
        cascade="all, delete-orphan",
    )


class DocumentCategory(Base):
    __tablename__ = "document_categories"

    id = Column(Integer, primary_key=True, index=True)
    category_code = Column(String(64), unique=True, index=True, nullable=False)
    document_type = Column(String(64), nullable=False, index=True)
    board = Column(String(64), nullable=True, index=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=False, default="")
    expected_fields_json = Column(Text, nullable=False, default="[]")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    references = relationship("ReferenceDocument", back_populates="category")
    fabricated_tests = relationship("FabricatedTestDocument", back_populates="category")
    uploaded_documents = relationship("UploadedDocument", back_populates="category")


class ReferenceDocument(Base):
    __tablename__ = "reference_documents"

    id = Column(Integer, primary_key=True, index=True)
    document_code = Column(String(80), unique=True, index=True, nullable=True)
    category_id = Column(Integer, ForeignKey("document_categories.id", ondelete="SET NULL"), nullable=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    is_system_reference = Column(Boolean, default=False, nullable=False, index=True)
    source_origin = Column(String(80), nullable=False, default="user_upload")

    document_type = Column(String(64), nullable=False, index=True)
    board = Column(String(64), nullable=True, index=True)
    institution_name = Column(String(200), nullable=False)
    document_version = Column(String(80), nullable=False)
    notes = Column(Text, nullable=True)

    reference_file_path = Column(String(350), nullable=True)
    reference_source = Column(String(120), nullable=False, default="user_upload")
    reference_type = Column(String(64), nullable=False, default="user_reference")
    verification_status = Column(String(80), nullable=False, default="user_supplied")

    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), nullable=False)
    source_rel_path = Column(String(300), nullable=True)
    preview_image_filename = Column(String(255), nullable=True)
    mime_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    sha256_hash = Column(String(64), nullable=False)

    extracted_text = Column(Text, nullable=False, default="")
    extracted_fields_json = Column(Text, nullable=False, default="{}")
    qr_payloads_json = Column(Text, nullable=False, default="[]")
    layout_metrics_json = Column(Text, nullable=False, default="{}")
    ocr_engine_status = Column(String(120), nullable=False, default="unknown")

    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    owner = relationship("User", back_populates="references")
    category = relationship("DocumentCategory", back_populates="references")
    verifications = relationship("VerificationRecord", back_populates="reference")
    verification_results = relationship("VerificationResult", back_populates="reference")


class FabricatedTestDocument(Base):
    """Controlled fabricated test samples kept strictly separate from trusted reference_documents."""

    __tablename__ = "fabricated_test_documents"

    id = Column(Integer, primary_key=True, index=True)
    test_code = Column(String(80), unique=True, index=True, nullable=False)
    category_id = Column(Integer, ForeignKey("document_categories.id", ondelete="CASCADE"), nullable=False, index=True)
    document_type = Column(String(64), nullable=False, index=True)
    board = Column(String(64), nullable=True, index=True)
    board_or_institution = Column(String(200), nullable=False)
    tamper_type = Column(String(80), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=False, default="")
    file_path = Column(String(350), nullable=False)
    mime_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    sha256_hash = Column(String(64), nullable=False)
    expected_outcome = Column(String(32), nullable=False, default="suspicious")
    is_controlled_test = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    category = relationship("DocumentCategory", back_populates="fabricated_tests")


class UploadedDocument(Base):
    __tablename__ = "uploaded_documents"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    category_id = Column(Integer, ForeignKey("document_categories.id", ondelete="SET NULL"), nullable=True, index=True)
    document_type = Column(String(64), nullable=False, index=True)
    board = Column(String(64), nullable=True, index=True)

    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), nullable=False)
    file_path = Column(String(350), nullable=False)
    preview_image_filename = Column(String(255), nullable=True)
    annotated_image_filename = Column(String(255), nullable=True)
    mime_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    sha256_hash = Column(String(64), nullable=False)
    upload_status = Column(String(40), nullable=False, default="uploaded")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="uploaded_documents")
    category = relationship("DocumentCategory", back_populates="uploaded_documents")
    extracted_info = relationship("ExtractedDocumentInfo", back_populates="uploaded_document", uselist=False, cascade="all, delete-orphan")
    verification_result = relationship("VerificationResult", back_populates="uploaded_document", uselist=False, cascade="all, delete-orphan")
    history_entries = relationship("VerificationHistory", back_populates="uploaded_document", cascade="all, delete-orphan")


class ExtractedDocumentInfo(Base):
    __tablename__ = "extracted_document_info"

    id = Column(Integer, primary_key=True, index=True)
    uploaded_document_id = Column(Integer, ForeignKey("uploaded_documents.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    ocr_engine_status = Column(String(120), nullable=False, default="unknown")
    ocr_version = Column(String(80), nullable=True)
    ocr_confidence = Column(Float, nullable=True)
    word_count = Column(Integer, nullable=False, default=0)
    raw_ocr_text = Column(Text, nullable=False, default="")
    embedded_pdf_text = Column(Text, nullable=False, default="")
    text_layer_mismatch = Column(Boolean, default=False, nullable=False)
    structured_fields_json = Column(Text, nullable=False, default="{}")
    qr_barcodes_json = Column(Text, nullable=False, default="{}")
    visual_features_json = Column(Text, nullable=False, default="{}")
    layout_metrics_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    uploaded_document = relationship("UploadedDocument", back_populates="extracted_info")


class VerificationResult(Base):
    __tablename__ = "verification_results"

    id = Column(Integer, primary_key=True, index=True)
    uploaded_document_id = Column(Integer, ForeignKey("uploaded_documents.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    reference_document_id = Column(Integer, ForeignKey("reference_documents.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(32), nullable=False, index=True)
    status_label = Column(String(80), nullable=False)
    reference_comparison_json = Column(Text, nullable=False, default="{}")
    inconsistencies_json = Column(Text, nullable=False, default="[]")
    suspicious_regions_json = Column(Text, nullable=False, default="[]")
    explanation = Column(Text, nullable=False, default="")
    external_registry_status = Column(String(120), nullable=False, default="not_connected")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    uploaded_document = relationship("UploadedDocument", back_populates="verification_result")
    reference = relationship("ReferenceDocument", back_populates="verification_results")
    history_entries = relationship("VerificationHistory", back_populates="verification_result", cascade="all, delete-orphan")


class VerificationHistory(Base):
    __tablename__ = "verification_history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    uploaded_document_id = Column(Integer, ForeignKey("uploaded_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    verification_result_id = Column(Integer, ForeignKey("verification_results.id", ondelete="CASCADE"), nullable=False, index=True)
    legacy_record_id = Column(Integer, ForeignKey("verification_records.id", ondelete="SET NULL"), nullable=True, index=True)
    category_code = Column(String(64), nullable=False, index=True)
    original_filename = Column(String(255), nullable=False)
    status = Column(String(32), nullable=False, index=True)
    status_label = Column(String(80), nullable=False)
    summary = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="history_entries")
    uploaded_document = relationship("UploadedDocument", back_populates="history_entries")
    verification_result = relationship("VerificationResult", back_populates="history_entries")


class VerificationRecord(Base):
    __tablename__ = "verification_records"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    reference_id = Column(
        Integer,
        ForeignKey("reference_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    document_type = Column(String(64), nullable=False, index=True)
    board = Column(String(64), nullable=True, index=True)

    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), nullable=False)
    preview_image_filename = Column(String(255), nullable=True)
    annotated_image_filename = Column(String(255), nullable=True)
    mime_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    sha256_hash = Column(String(64), nullable=False)

    status = Column(String(32), nullable=False, index=True)
    status_label = Column(String(80), nullable=False)

    extracted_info_json = Column(Text, nullable=False, default="{}")
    qr_results_json = Column(Text, nullable=False, default="{}")
    reference_comparison_json = Column(Text, nullable=False, default="{}")
    inconsistencies_json = Column(Text, nullable=False, default="[]")
    suspicious_regions_json = Column(Text, nullable=False, default="[]")
    visual_analysis_json = Column(Text, nullable=False, default="{}")
    explanation = Column(Text, nullable=False, default="")
    ocr_engine_status = Column(String(120), nullable=False, default="unknown")
    external_registry_status = Column(String(120), nullable=False, default="not_connected")

    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="verifications")
    reference = relationship("ReferenceDocument", back_populates="verifications")


class ExternalApiUsage(Base):
    """Tracks monthly scan usage for external APIs (e.g., Reality Defender 50/month free limit)."""

    __tablename__ = "external_api_usage"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(64), nullable=False, index=True)
    year_month = Column(String(16), nullable=False, index=True)
    scans_used = Column(Integer, nullable=False, default=0)
    monthly_limit = Column(Integer, nullable=False, default=50)
    updated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AiAnalysisCache(Base):
    """Caches completed AI image analysis verdicts by SHA-256 to avoid redundant monthly API scans."""

    __tablename__ = "ai_analysis_cache"

    id = Column(Integer, primary_key=True, index=True)
    sha256_hash = Column(String(64), unique=True, index=True, nullable=False)
    provider = Column(String(64), nullable=False, default="reality_defender")
    status = Column(String(80), nullable=False)
    headline = Column(String(200), nullable=False)
    summary = Column(Text, nullable=False, default="")
    raw_provider_status = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
