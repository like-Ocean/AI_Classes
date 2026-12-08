from dataclasses import dataclass
from typing import Any

DEFAULT_PASSWORD = "Str0ng-Passw0rd!"


@dataclass
class UserInfo:
    id: int
    email: str
    password: str
    role: str
    access_token: str
    refresh_token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}


@dataclass
class CourseSetup:
    teacher: UserInfo
    course_id: int
    module_id: int
    material_id: int

    @property
    def material_path(self) -> str:
        return (
            f"/api/students/my-courses/{self.course_id}"
            f"/modules/{self.module_id}/materials/{self.material_id}"
        )

    @property
    def generate_test_path(self) -> str:
        return (
            f"/api/ai/courses/{self.course_id}"
            f"/modules/{self.module_id}/materials/{self.material_id}/generate-test"
        )


def ai_test_payload(num_questions: int = 3, title: str = "AI generated test") -> dict[str, Any]:
    return {
        "title": title,
        "questions": [
            {
                "text": f"Question {i}?",
                "type": "single" if i % 2 else "multiple",
                "hint_text": f"Hint {i}",
                "options": [
                    {"content": "Right", "is_correct": True},
                    {"content": "Second", "is_correct": i % 2 == 0},
                    {"content": "Also wrong", "is_correct": False},
                    {"content": "Fourth", "is_correct": False},
                ],
            }
            for i in range(1, num_questions + 1)
        ],
    }
