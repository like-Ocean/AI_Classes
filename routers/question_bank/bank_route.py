from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_teacher
from models import User
from schemas.course_versions.versions import DraftResponse
from schemas.question_bank.questions import BankInput, BankItem, BuildTest, Difficulty, GenerateBank, TestStats
from service import question_bank_service as bank

router = APIRouter(prefix='/courses/{course_id}', tags=['Банк вопросов'])
Teacher = Annotated[User, Depends(get_current_teacher)]
Database = Annotated[AsyncSession, Depends(get_db)]


@router.get('/question-bank', response_model=list[BankItem])
async def list_questions(course_id: int, user: Teacher, db: Database,
                         category: str | None = None, difficulty: Difficulty | None = None,
                         offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500)):
    return await bank.list_questions(course_id, user, db, category, difficulty, offset, limit)


@router.post('/question-bank', response_model=BankItem, status_code=201)
async def create_question(course_id: int, data: BankInput, user: Teacher, db: Database):
    return await bank.write(course_id, data, user, db)


@router.post('/question-bank/generate', response_model=list[BankItem], status_code=201)
async def generate_questions(course_id: int, data: GenerateBank, user: Teacher, db: Database):
    return await bank.generate(course_id, data, user, db)


@router.post('/question-bank/build-test', response_model=DraftResponse)
async def add_test_to_draft(course_id: int, data: BuildTest, user: Teacher, db: Database):
    return await bank.build(course_id, data, user, db)


@router.put('/question-bank/{question_id}', response_model=BankItem)
async def replace_question(course_id: int, question_id: int, data: BankInput, user: Teacher, db: Database):
    return await bank.write(course_id, data, user, db, question_id)


@router.delete('/question-bank/{question_id}', status_code=204)
async def delete_question(course_id: int, question_id: int, user: Teacher, db: Database):
    await bank.remove(course_id, question_id, user, db)


@router.get('/tests/{test_id}/analytics', response_model=TestStats, tags=['Аналитика'])
async def test_analytics(course_id: int, test_id: int, user: Teacher, db: Database):
    return await bank.analytics(course_id, test_id, user, db)
