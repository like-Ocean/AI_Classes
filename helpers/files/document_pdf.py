from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request, Response
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_FORM_BYTES = MAX_PDF_BYTES + 128 * 1024


class FormTooLarge(MultiPartException):
    pass


@asynccontextmanager
async def document_form(request: Request) -> AsyncIterator[FormData]:
    """Bound the entire stream, including requests without Content-Length."""
    if request.headers.get("content-type", "").split(";")[0] != "multipart/form-data":
        raise HTTPException(415, "Ожидается форма с PDF")

    async def bounded_stream():
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_FORM_BYTES:
                raise FormTooLarge("Файл превышает 10 МиБ")
            yield chunk

    parser = MultiPartParser(
        request.headers,
        bounded_stream(),
        max_files=1,
        max_fields=1,
        max_part_size=120 * 1024,
    )
    try:
        form = await parser.parse()
    except FormTooLarge as exc:
        raise HTTPException(413, exc.message) from exc
    except (MultiPartException, MultipartParseError) as exc:
        raise HTTPException(400, "Не удалось прочитать форму с PDF") from exc
    try:
        yield form
    finally:
        await form.close()


async def read_pdf(form: FormData) -> bytes:
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not (
        upload.filename or ""
    ).lower().endswith(".pdf"):
        raise HTTPException(415, "Выберите файл PDF")
    if upload.content_type not in {"application/pdf", "application/octet-stream"}:
        raise HTTPException(415, "Выберите файл PDF")
    content = await upload.read(MAX_PDF_BYTES + 1)
    if len(content) > MAX_PDF_BYTES:
        raise HTTPException(413, "Файл превышает 10 МиБ")
    if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
        raise HTTPException(415, "Содержимое файла не соответствует PDF")
    return content


def attachment(content: bytes, name: str) -> Response:
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
