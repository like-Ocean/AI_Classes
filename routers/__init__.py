from .analytics.dashboard_route import router as dashboard_router
from .question_bank.bank_route import router as bank_router
from .subscriptions.subscription_route import router as subscriptions_router
from .course_versions.version_route import router as course_versions_router
from .tenants.tenant_route import router as tenants_router
from .uploads import uploads_router
from .summaries import summaries_router
from .transcriptions import transcriptions_router
from .documents import document_requests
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
from .course_theme import course_theme_route
from .journal import journal_route
from .jobs import jobs_route

from .notifications.notifications_route import router as notifications_router

routes = [
    dashboard_router,
    notifications_router,
    bank_router,
    subscriptions_router,
    course_versions_router,
    tenants_router,
    uploads_router,
    summaries_router,
    transcriptions_router,
    document_requests.router,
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
    course_theme_route.theme_router,
    journal_route.journal_router,
    jobs_route.jobs_router,
]
