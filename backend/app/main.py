from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import Base, SessionLocal, engine, ensure_sqlite_migrations
from app.routers import auth, categories, references, system, test_documents, verifications
from app.services.fabricated_tests import seed_fabricated_test_documents
from app.services.reference_library import seed_document_categories, sync_preloaded_library


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_sqlite_migrations()
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        cats = seed_document_categories(db)
        sync_preloaded_library(db)
        seed_fabricated_test_documents(db, cats)
    finally:
        db.close()
    yield


app = FastAPI(
    title="ProofCheck API",
    description="AI-Assisted Academic Document Authenticity Screening Backend (Phase 1)",
    version="1.1.0",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    formatted_errors: list[dict[str, str]] = []
    messages: list[str] = []
    for err in exc.errors():
        loc = [str(part) for part in err.get("loc", []) if part != "body"]
        field_name = ".".join(loc) if loc else "request"
        raw_msg = err.get("msg", "Invalid value.")
        if field_name == "email":
            friendly = "Please enter a valid email address."
        elif field_name == "full_name":
            friendly = "Full name is required and must be at least 2 characters."
        elif field_name == "password" and "at least" in raw_msg.lower():
            friendly = "Password must be at least 8 characters long."
        else:
            friendly = f"{field_name}: {raw_msg}"
        formatted_errors.append({"field": field_name, "message": friendly})
        messages.append(friendly)

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": " ".join(messages) if messages else "Invalid request payload.",
            "errors": formatted_errors,
        },
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth.router)
app.include_router(system.router)
app.include_router(categories.router)
app.include_router(references.router)
app.include_router(test_documents.router)
app.include_router(verifications.router)


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": settings.app_name}
