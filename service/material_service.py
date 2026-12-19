from pathlib import Path
from helpers.documents.document_helper import EXTENSIONS
from service.document_service import enqueue_document
from typing import List
from fastapi import HTTPException
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from starlette import status
from models import User, Module, Material, MaterialFile, Test
from helpers.tests.history_helper import require_no_attempts
from schemas.courses.course import MaterialCreateRequest, MaterialUpdateRequest
from service.course_service import check_course_access
from service.homework_service import create_homework_assignment
from schemas.homework.homework import HomeworkCreateRequest
from helpers.files.files_helper import (
    get_files, get_material, load_material_files_with_relations,
    process_files
)


async def _normalize_material_positions(module_id: int, db: AsyncSession) -> None:
    result = await db.execute(
        select(Material)
        .where(Material.module_id == module_id)
        .order_by(Material.position, Material.id)
    )
    materials = list(result.scalars().all())
    for index, material in enumerate(materials, start=1):
        if material.position != index:
            material.position = index

    await db.commit()


async def create_material(
    course_id: int, module_id: int,
    data: MaterialCreateRequest,
    user: User, db: AsyncSession, homework: HomeworkCreateRequest | None = None
):
    await check_course_access(course_id, user, db)
    result = await db.execute(
        select(Module).where(
            and_(Module.id == module_id, Module.course_id == course_id)
        )
    )
    module = result.scalar_one_or_none()
    if not module:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Module not found in this course"
        )

    material = Material(
        module_id=module_id,
        type=data.type,
        title=data.title,
        content_url=data.content_url,
        text_content=data.text_content,
        transcript=data.transcript,
        position=data.position
    )

    db.add(material)
    await db.flush()
    if homework:
        await create_homework_assignment(
            course_id=course_id,
            module_id=module_id,
            material_id=material.id,
            user=user,
            db=db,
            description=homework.description,
            allowed_formats=homework.allowed_formats,
            deadline=homework.deadline,
            code_config=homework.code_config,
            commit=False,
        )

    await _normalize_material_positions(module_id, db)

    return material


async def update_material(
    course_id: int, module_id: int,
    material_id: int,
    data: MaterialUpdateRequest,
    user: User, db: AsyncSession
):
    await check_course_access(course_id, user, db)
    result = await db.execute(
        select(Material)
        .join(Module)
        .with_for_update(of=Material)
        .where(
            and_(
                Material.id == material_id,
                Module.id == module_id,
                Module.course_id == course_id
            )
        )
    )
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material not found in this module"
        )

    if data.type is not None:
        material.type = data.type
    if data.title is not None:
        material.title = data.title
    if data.content_url is not None:
        material.content_url = data.content_url
    if data.text_content is not None:
        material.text_content = data.text_content
    if data.transcript is not None:
        material.transcript = data.transcript
    position_changed = False
    if data.position is not None:
        material.position = data.position
        position_changed = True

    await db.commit()
    await db.refresh(material)

    if position_changed:
        await _normalize_material_positions(module_id, db)

    return material


async def delete_material(
    course_id: int, module_id: int, material_id: int,
    user: User, db: AsyncSession
):
    await check_course_access(course_id, user, db)
    result = await db.execute(
        select(Material)
        .join(Module)
        .with_for_update(of=Material)
        .where(
            and_(
                Material.id == material_id,
                Module.id == module_id,
                Module.course_id == course_id
            )
        )
    )
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material not found in this module"
        )

    await require_no_attempts(db, Test.material_id == material_id)
    await db.delete(material)
    await db.commit()

    await _normalize_material_positions(module_id, db)


async def attach_files_to_material(
    course_id: int, module_id: int,
    material_id: int, file_ids: List[int],
    user: User, db: AsyncSession
):
    await check_course_access(course_id, user, db)
    material = await get_material(db, material_id, module_id, course_id, lock=True)
    files = await get_files(db, file_ids)
    from service.file_access_service import require_file_attachment_access
    for file in files:
        await require_file_attachment_access(file, user, db)
    material_files = await process_files(db, material_id, files)
    from service.transcription_service import enqueue_transcription, apply_cached_transcription
    from helpers.transcriptions.transcription_helper import is_media
    from service.presentation_service import enqueue_conversion
    await db.flush()
    for file in sorted(files, key=lambda item: item.id):
        if file.original_filename.lower().endswith('.pptx'):
            await enqueue_conversion(file.id, user, db, commit=False)
        elif is_media(file.original_filename):
            await enqueue_transcription(file.id, user, db, commit=False)
            await apply_cached_transcription(material, file, db)
        elif Path(file.original_filename).suffix.lower() in EXTENSIONS:
            await enqueue_document(file.id, user, db, material_id=material_id, commit=False)
    await db.commit()
    await db.refresh(material)

    return await load_material_files_with_relations(db, material_files)


async def detach_file_from_material(
    course_id: int, module_id: int,
    material_id: int, file_id: int,
    user: User, db: AsyncSession
):
    await check_course_access(course_id, user, db)
    result = await db.execute(
        select(Material)
        .join(Module)
        .with_for_update(of=Material)
        .where(
            and_(
                Material.id == material_id,
                Module.id == module_id,
                Module.course_id == course_id
            )
        )
    )
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material not found in this module"
        )

    result = await db.execute(
        select(MaterialFile).where(
            and_(
                MaterialFile.material_id == material_id,
                MaterialFile.file_id == file_id
            )
        )
    )
    material_file = result.scalar_one_or_none()
    if not material_file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not attached to this material"
        )

    await db.delete(material_file)
    await db.commit()
