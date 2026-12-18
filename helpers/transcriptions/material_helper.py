from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from models import Course, Module, MaterialFile, MaterialTranscription


async def apply_transcript(db, material, file_id, artifact, document):
    versioned = await db.scalar(select(Course.versioned).join(Module).where(Module.id == material.module_id))
    if versioned:
        return
    linked = await db.scalar(select(MaterialFile.id).where(
        MaterialFile.material_id == material.id, MaterialFile.file_id == file_id).limit(1))
    if linked is None:
        return
    inserted = await db.scalar(insert(MaterialTranscription).values(
        material_id=material.id, file_id=file_id, artifact_id=artifact.id,
    ).on_conflict_do_nothing(constraint='uq_material_transcription_file').returning(MaterialTranscription.id))
    if inserted is not None and document.text:
        existing = material.transcript or ''
        material.transcript = f'{existing}\n\n--- Следующее видео ---\n\n{document.text}' if existing else document.text
