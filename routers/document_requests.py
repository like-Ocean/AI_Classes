from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_admin, get_current_user
from helpers.files.document_pdf import attachment, document_form, read_pdf
from models import User
from schemas.document_request import (
    AssignedRequest,
    DocumentPage,
    PublishDetails,
    Recipient,
    RequestSummary,
)
from service import document_request_service as documents


def private_response(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(
    prefix="/document-requests",
    tags=["Document requests"],
    dependencies=[Depends(private_response)],
)
Db = Annotated[AsyncSession, Depends(get_db)]
Admin = Annotated[User, Depends(get_current_admin)]
AuthenticatedUser = Annotated[User, Depends(get_current_user)]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def upload_contract(*, publish=False):
    fields = {
        "file": {
            "type": "string",
            "format": "binary",
            "description": "PDF, максимум 10 МиБ",
        }
    }
    if publish:
        fields["details"] = {
            "type": "string",
            "description": "Параметры публикации в JSON",
            "example": '{"title":"Согласие","description":"Подпишите шаблон","audience":"groups","groups":["А"]}',
        }
    return {
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": list(fields),
                        "properties": fields,
                    }
                }
            },
        }
    }


@router.get("/admin/groups", response_model=list[str])
async def groups(db: Db, admin: Admin):
    return await documents.available_groups(db)


@router.post(
    "/admin",
    response_model=RequestSummary,
    status_code=201,
    openapi_extra=upload_contract(publish=True),
)
async def publish(request: Request, db: Db, admin: Admin):
    """Multipart form with a PDF file and a JSON-encoded PublishDetails field named details."""
    async with document_form(request) as form:
        details = form.get("details")
        if not isinstance(details, str):
            raise HTTPException(422, "Укажите параметры запроса")
        try:
            metadata = PublishDetails.model_validate_json(details)
        except ValidationError as exc:
            raise HTTPException(
                422, "Проверьте заголовок, описание и выбранную аудиторию"
            ) from exc
        pdf = await read_pdf(form)
    return await documents.publish(db, admin.id, metadata, pdf)


@router.get("/admin", response_model=DocumentPage[RequestSummary])
async def published(db: Db, admin: Admin, page: Page = 1, page_size: PageSize = 10):
    return await documents.paginate(db, documents.request_list(), page, page_size)


@router.get("/admin/{request_id}/recipients", response_model=DocumentPage[Recipient])
async def recipients(
    request_id: int, db: Db, admin: Admin, page: Page = 1, page_size: PageSize = 10
):
    return await documents.recipients(db, request_id, page, page_size)


@router.get(
    "/admin/{request_id}/recipients/{student_id}/response", response_class=Response
)
async def response_file(request_id: int, student_id: int, db: Db, admin: Admin):
    pdf = await documents.response_file(db, request_id, student_id)
    return attachment(pdf, f"response-{request_id}-{student_id}")


@router.get("/mine", response_model=DocumentPage[AssignedRequest])
async def mine(
    db: Db, user: AuthenticatedUser, page: Page = 1, page_size: PageSize = 10
):
    return await documents.paginate(
        db, documents.request_list(user.id), page, page_size
    )


@router.get("/mine/{request_id}/template", response_class=Response)
async def template(request_id: int, db: Db, user: AuthenticatedUser):
    return attachment(
        await documents.assigned_template(db, request_id, user.id),
        f"template-{request_id}",
    )


@router.put(
    "/mine/{request_id}/response", status_code=204, openapi_extra=upload_contract()
)
async def submit(request_id: int, request: Request, db: Db, user: AuthenticatedUser):
    """Upload or replace the signed-in user's PDF in the multipart file field."""
    await documents.check_assignment(db, request_id, user.id)
    async with document_form(request) as form:
        pdf = await read_pdf(form)
    await documents.submit(db, request_id, user.id, pdf)
