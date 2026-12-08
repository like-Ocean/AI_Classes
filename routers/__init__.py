from .document_requests import router as document_router
from .auth import auth_route
from .user import user_route
from .admin import admin_route
from .teacher import teacher_route
from .knowledge_check import crud_test_route
from .student import student_route
from .AI import ai_route
from .public import public_route
from .files import files_route
from .posts import posts_route

routes = [
    document_router,
    auth_route.auth_router,
    user_route.user_router,
    admin_route.admin_router,
    teacher_route.teacher_router,
    crud_test_route.test_router,
    student_route.student_router,
    ai_route.ai_router,
    public_route.public_router,
    files_route.files_router,
    posts_route.posts_router,
]
