from uuid import UUID
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from core.config import settings
from core.database import get_db
from core.dependencies import get_current_teacher
from helpers.uploads.tus_helper import upload_headers, tus_openapi
from models import User
from schemas.files.file import FileResponse
from schemas.files.uploads import UploadSessionResponse
from service import upload_service

uploads_router = APIRouter(prefix='/uploads', tags=['Resumable uploads'])


@uploads_router.options('', summary='Discover tus capabilities')
@uploads_router.options('/{session_id}', include_in_schema=False)
async def upload_capabilities():
    return Response(status_code=204, headers={
        'Tus-Version': '1.0.0', 'Tus-Extension': 'creation,expiration,checksum',
        'Tus-Max-Size': str(settings.MAX_FILE_SIZE), 'Tus-Checksum-Algorithm': 'sha1,sha256',
    })


@uploads_router.post('', status_code=201, response_class=Response, openapi_extra=tus_openapi(creation=True), summary='Create a tus upload session')
async def create_upload(
    request: Request,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    session = await upload_service.create_upload(request, current_teacher, db)
    return Response(status_code=201, headers={**upload_headers(session), 'Location': f'/api/uploads/{session.id}'})


@uploads_router.head('/{session_id}', response_class=Response, openapi_extra=tus_openapi(), summary='Read the confirmed tus upload offset')
async def head_upload(
    session_id: UUID,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    session, _ = await upload_service.inspect_upload(session_id, current_teacher, db)
    return Response(status_code=200, headers=upload_headers(session))


@uploads_router.patch('/{session_id}', response_class=Response, openapi_extra=tus_openapi(patch=True), summary='Send the next tus upload chunk')
async def append_upload(
    session_id: UUID,
    request: Request,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    session = await upload_service.append_upload(session_id, request, current_teacher, db)
    return Response(status_code=204, headers=upload_headers(session))


@uploads_router.get('/{session_id}/status', response_model=UploadSessionResponse, summary='Read upload state separately from media processing')
async def get_upload_status(
    session_id: UUID,
    response: Response,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    session, file = await upload_service.inspect_upload(session_id, current_teacher, db, allow_terminal=True)
    response.headers['Cache-Control'] = 'private, no-store'
    return {
        'session_id': session.id, 'original_filename': session.original_filename, 'status': session.status,
        'uploaded_bytes': session.uploaded_bytes, 'total_bytes': session.total_bytes,
        'max_chunk_size': settings.UPLOAD_MAX_CHUNK_SIZE,
        'expires_at': None if session.status == 'completed' else session.expires_at,
        'error_code': 'file_deleted' if session.status == 'completed' and file is None else session.error_code,
        'upload_url': f'/api/uploads/{session.id}', 'complete_url': f'/api/uploads/{session.id}/complete', 'file': file,
    }


@uploads_router.post('/{session_id}/complete', response_model=FileResponse, summary='Verify and register the completed upload')
async def complete_upload(
    session_id: UUID,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    return await upload_service.complete_upload(session_id, current_teacher, db)


@uploads_router.delete('/{session_id}', status_code=204, response_class=Response, openapi_extra=tus_openapi(), summary='Cancel an unfinished upload')
async def cancel_upload(
    session_id: UUID,
    current_teacher: User = Depends(get_current_teacher),
    db: AsyncSession = Depends(get_db)
):
    await upload_service.cancel_upload(session_id, current_teacher, db)
    return Response(status_code=204)
