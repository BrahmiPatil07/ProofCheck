from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import FabricatedTestDocument, User
from app.schemas.dto import FabricatedTestDocumentResponse
from app.services.security import get_current_user


router = APIRouter(prefix="/api/test-documents", tags=["Fabricated Test Documents"])


@router.get("", response_model=list[FabricatedTestDocumentResponse])
def list_fabricated_test_documents(
    tamper_type: str | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List controlled fabricated test documents (strictly separate from reference_documents)."""
    query = db.query(FabricatedTestDocument)
    if tamper_type:
        query = query.filter(FabricatedTestDocument.tamper_type == tamper_type)
    items = query.order_by(FabricatedTestDocument.id.asc()).all()
    return [
        FabricatedTestDocumentResponse(
            id=item.id,
            test_code=item.test_code,
            category_id=item.category_id,
            document_type=item.document_type,
            board=item.board,
            board_or_institution=item.board_or_institution,
            tamper_type=item.tamper_type,
            title=item.title,
            description=item.description,
            file_path=item.file_path,
            mime_type=item.mime_type,
            file_size=item.file_size,
            sha256_hash=item.sha256_hash,
            expected_outcome=item.expected_outcome,
            is_controlled_test=bool(item.is_controlled_test),
            created_at=item.created_at,
        )
        for item in items
    ]


@router.get("/{test_code}", response_model=FabricatedTestDocumentResponse)
def get_fabricated_test_document(
    test_code: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = db.query(FabricatedTestDocument).filter(FabricatedTestDocument.test_code == test_code).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Controlled test document not found.")
    return FabricatedTestDocumentResponse(
        id=item.id,
        test_code=item.test_code,
        category_id=item.category_id,
        document_type=item.document_type,
        board=item.board,
        board_or_institution=item.board_or_institution,
        tamper_type=item.tamper_type,
        title=item.title,
        description=item.description,
        file_path=item.file_path,
        mime_type=item.mime_type,
        file_size=item.file_size,
        sha256_hash=item.sha256_hash,
        expected_outcome=item.expected_outcome,
        is_controlled_test=bool(item.is_controlled_test),
        created_at=item.created_at,
    )
