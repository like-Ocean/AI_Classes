import json
from typing import Any

import httpx
from core.config import settings
from .prompts import get_test_generation_prompt, get_feedback_prompt
from .response_schemas import validate_test
from .summary_prompts import summary_messages
from .summary_schemas import SummarySection


class AIServiceError(RuntimeError):
    """Public error without provider response bodies or credentials."""


class AIService:
    def __init__(self, config=None, transport=None):
        self.config = config if config is not None else settings
        self.transport = transport

    def _connection(self):
        config = self.config
        if config.AI_PROVIDER == 'openrouter':
            if not config.OPENROUTER_API_KEY.strip() or not config.OPENROUTER_MODEL.strip():
                raise AIServiceError('OpenRouter requires OPENROUTER_API_KEY and OPENROUTER_MODEL')
            return (f'{config.OPENROUTER_BASE_URL.rstrip("/")}/chat/completions',
                    config.OPENROUTER_API_KEY, config.OPENROUTER_MODEL)
        if not config.TIMEWEB_AGENT_ACCESS_ID.strip():
            raise AIServiceError('Timeweb requires TIMEWEB_AGENT_ACCESS_ID')
        return (f'{config.TIMEWEB_FULL_BASE_URL.rstrip("/")}/v1/chat/completions',
                config.TIMEWEB_API_KEY, config.TIMEWEB_MODEL)

    async def _complete(self, messages, max_tokens=None, temperature=None):
        endpoint, key, model = self._connection()
        headers = {'Content-Type': 'application/json'}
        if key:
            headers['Authorization'] = f'Bearer {key}'
        payload = {'model': model, 'messages': messages,
                   'max_tokens': max_tokens or self.config.AI_MAX_TOKENS,
                   'temperature': self.config.AI_TEMPERATURE if temperature is None else temperature}
        try:
            async with httpx.AsyncClient(timeout=self.config.AI_TIMEOUT, transport=self.transport) as client:
                response = await client.post(endpoint, headers=headers, json=payload)
            if response.status_code != 200:
                raise AIServiceError(f'AI provider returned HTTP {response.status_code}')
            data = response.json()
            if data.get('error'):
                raise AIServiceError('AI provider reported an error')
            content = data['choices'][0]['message']['content']
            if not isinstance(content, str) or not content.strip():
                raise ValueError('Empty content')
            return content.strip()
        except httpx.TimeoutException:
            raise AIServiceError('AI request timeout') from None
        except httpx.RequestError:
            raise AIServiceError('AI provider connection failed') from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise AIServiceError('Invalid AI response format') from None

    async def generate_test(self, material_content: str, num_questions: int = 5,
                            question_types: list[str] | None = None) -> dict[str, Any]:
        question_types = question_types if question_types is not None else ['single', 'multiple']
        content = await self._complete([
            {'role': 'system', 'content': 'Ты - эксперт по созданию образовательных тестов. Генерируй тесты на русском языке в формате JSON.'},
            {'role': 'user', 'content': get_test_generation_prompt(material_content, num_questions, question_types)},
        ])
        try:
            return validate_test(self._parse_json_response(content), num_questions, question_types)
        except (ValueError, TypeError):
            raise AIServiceError('Invalid AI test structure') from None

    async def summarize_lecture(self, data, *, language='ru', combine=False, max_tokens=1600):
        content = await self._complete(summary_messages(data, language, combine=combine),
                                       max_tokens=max_tokens, temperature=0.2)
        try:
            return SummarySection.model_validate(self._parse_json_response(content))
        except (ValueError, TypeError):
            raise AIServiceError('Invalid lecture summary structure') from None

    async def generate_feedback(self, **kwargs) -> str:
        return await self._complete([
            {'role': 'system', 'content': 'Ты - опытный преподаватель. Дай персонализированный конструктивный фидбек студенту.'},
            {'role': 'user', 'content': get_feedback_prompt(**kwargs)},
        ], max_tokens=1000)

    @staticmethod
    def _parse_json_response(content: str):
        content = content.strip()
        if content.startswith('```json'):
            content = content[7:]
        elif content.startswith('```'):
            content = content[3:]
        if content.endswith('```'):
            content = content[:-3]
        return json.loads(content.strip())

    async def test_connection(self) -> dict[str, Any]:
        try:
            content = await self._complete([{'role': 'user', 'content': 'Reply only OK.'}], max_tokens=512)
            _, _, model = self._connection()
            return {'status': 'success', 'message': content, 'provider': self.config.AI_PROVIDER, 'model': model}
        except AIServiceError as error:
            return {'status': 'error', 'message': str(error)}


ai_service = AIService()
