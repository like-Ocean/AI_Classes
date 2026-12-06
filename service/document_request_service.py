from fastapi import HTTPException
from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models import Role, User
from models.document_request import DocumentRecipient as Recipient
from models.document_request import DocumentRequest as Document
from models.Enums import RoleType
from schemas.document_request import PublishDetails


def students(*columns):
    return (
        select(*columns)
        .select_from(User)
        .join(Role)
        .where(Role.name == RoleType.student)
    )


async def available_groups(db):
    query = (
        students(User.document_group_name)
        .where(func.trim(User.document_group_name) != "")
        .distinct()
        .order_by(User.document_group_name)
    )
    return (await db.scalars(query)).all()


async def publish(
    db: AsyncSession, author_id: int, details: PublishDetails, pdf: bytes
):
    document = Document(
        title=details.title,
        description=details.description,
        created_by=author_id,
        template_pdf=pdf,
    )
    db.add(document)
    await db.flush()
    audience = students(literal(document.id), User.id, User.document_group_name)
    if details.audience == "groups":
        audience = audience.where(User.document_group_name.in_(details.groups))
    result = await db.execute(
        insert(Recipient.__table__).from_select(
            ["request_id", "student_id", "group_name"], audience
        )
    )
    if result.rowcount == 0:
        raise HTTPException(422, "В выбранной аудитории нет учеников")
    if details.groups:
        included = await db.scalars(
            select(Recipient.group_name)
            .where(Recipient.request_id == document.id)
            .distinct()
        )
        if set(details.groups) != set(included):
            raise HTTPException(422, "Список групп изменился. Обновите выбор")
    await db.commit()
    return document


async def paginate(db, query, page, page_size):
    total = await db.scalar(
        select(func.count()).select_from(query.order_by(None).subquery())
    )
    rows = await db.execute(query.limit(page_size).offset((page - 1) * page_size))
    return {"items": rows.mappings().all(), "total": total}


def request_list(student_id=None):
    query = select(Document.id, Document.title, Document.description).order_by(
        Document.id.desc()
    )
    if student_id is not None:
        query = (
            query.join(Recipient)
            .where(Recipient.student_id == student_id)
            .add_columns(Recipient.submitted_at)
        )
    return query


async def recipients(db, request_id, page, page_size):
    if await db.scalar(select(Document.id).where(Document.id == request_id)) is None:
        raise HTTPException(404, "Запрос не найден")
    query = (
        select(
            Recipient.student_id,
            User.first_name,
            User.last_name,
            Recipient.group_name,
            Recipient.submitted_at,
        )
        .join(User)
        .where(Recipient.request_id == request_id)
        .order_by(User.last_name, User.first_name, User.id)
    )
    return await paginate(db, query, page, page_size)


def assignment(request_id, student_id):
    return (Recipient.request_id == request_id, Recipient.student_id == student_id)


async def assigned_template(db, request_id, student_id):
    pdf = await db.scalar(
        select(Document.template_pdf)
        .join(Recipient)
        .where(*assignment(request_id, student_id))
    )
    if pdf is None:
        raise HTTPException(404, "Запрос не найден")
    return pdf


async def check_assignment(db, request_id, student_id):
    if (
        await db.scalar(
            select(Recipient.request_id).where(*assignment(request_id, student_id))
        )
        is None
    ):
        raise HTTPException(404, "Запрос не найден")


async def submit(db, request_id, student_id, pdf):
    result = await db.execute(
        update(Recipient)
        .where(*assignment(request_id, student_id))
        .values(response_pdf=pdf, submitted_at=func.now())
        .returning(Recipient.request_id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(404, "Запрос не найден")
    await db.commit()


async def response_file(db, request_id, student_id):
    pdf = await db.scalar(
        select(Recipient.response_pdf).where(*assignment(request_id, student_id))
    )
    if pdf is None:
        raise HTTPException(404, "Ответ не найден")
    return pdf
