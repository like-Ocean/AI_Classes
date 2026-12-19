from typing import List
from fastapi import HTTPException
from sqlalchemy import select, and_
from sqlalchemy.orm import selectinload
from starlette import status
from models import Module, Material, File, MaterialFile


async def get_material(db, material_id: int, module_id: int, course_id: int, *, lock=False):
    statement = (
        select(Material)
        .join(Module)
        .where(
            and_(
                Material.id == material_id,
                Module.id == module_id,
                Module.course_id == course_id
            )
        )
    )
    if lock:
        statement = statement.with_for_update(of=Material)
    result = await db.execute(statement)
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material not found in this module"
        )
    return material


async def get_files(db, file_ids: List[int]):
    result = await db.execute(
        select(File).where(File.id.in_(file_ids))
    )
    files = result.scalars().all()
    if len(files) != len(file_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Some files not found"
        )
    return files


async def process_files(db, material_id: int, files: List[File]):
    material_files = []

    for file in files:
        existing = await db.execute(
            select(MaterialFile).where(
                and_(
                    MaterialFile.material_id == material_id,
                    MaterialFile.file_id == file.id
                )
            )
        )
        if existing.scalar_one_or_none():
            print(f"File {file.filename} already attached, skipping")
            continue

        material_file = MaterialFile(material_id=material_id, file_id=file.id)
        db.add(material_file)
        material_files.append(material_file)

    return material_files


async def load_material_files_with_relations(db, material_files: List[MaterialFile]):
    result = []
    for mf in material_files:
        loaded = await db.execute(
            select(MaterialFile)
            .options(
                selectinload(MaterialFile.file),
                selectinload(MaterialFile.material)
            )
            .where(MaterialFile.id == mf.id)
        )
        result.append(loaded.scalar_one())
    return result
