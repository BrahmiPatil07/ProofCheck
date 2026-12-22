import json
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import DocumentCategory
from app.schemas.dto import DocumentCategoryResponse


router = APIRouter(prefix="/api/categories", tags=["Document Categories"])


@router.get("", response_model=list[DocumentCategoryResponse])
def list_document_categories(db: Session = Depends(get_db)):
    categories = db.query(DocumentCategory).order_by(DocumentCategory.id.asc()).all()
    return [
        DocumentCategoryResponse(
            id=cat.id,
            category_code=cat.category_code,
            document_type=cat.document_type,
            board=cat.board,
            name=cat.name,
            description=cat.description,
            expected_fields=json.loads(cat.expected_fields_json or "[]"),
            created_at=cat.created_at,
        )
        for cat in categories
    ]
