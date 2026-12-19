import copy
import json

import httpx
import pytest
from AI.ai_service import AIService, AIServiceError
from AI.response_schemas import validate_test
from core.config import settings
from tests.helpers import ai_test_payload


def make_service(handler, provider='openrouter', **overrides):
    values = dict(
        AI_PROVIDER=provider, OPENROUTER_API_KEY='test-openrouter-key',
        OPENROUTER_MODEL='test/model', TIMEWEB_AGENT_ACCESS_ID='test-agent',
        TIMEWEB_API_KEY='test-timeweb-key')
    config = settings.model_copy(update={**values, **overrides})
    return AIService(config=config, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize('provider', ['openrouter', 'timeweb'])
async def test_provider_routing_auth_model_and_timeout(provider):
    requests = []
    def handle(request):
        requests.append(request)
        assert request.extensions['timeout']['read'] == settings.AI_TIMEOUT
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(ai_test_payload())}}]})
    service = make_service(handle, provider)
    assert len((await service.generate_test('Lesson', 3))['questions']) == 3
    request = requests[0]
    if provider == 'openrouter':
        assert str(request.url) == 'https://openrouter.ai/api/v1/chat/completions'
        assert request.headers['authorization'] == 'Bearer test-openrouter-key'
        assert json.loads(request.content)['model'] == 'test/model'
    else:
        assert str(request.url) == f'{settings.TIMEWEB_BASE_URL}/api/v1/cloud-ai/agents/test-agent/v1/chat/completions'
        assert request.headers['authorization'] == 'Bearer test-timeweb-key'
        assert json.loads(request.content)['model'] == 'deepseek-chat'


@pytest.mark.parametrize('mode', ['feedback', 'connection'])
async def test_other_ai_calls_use_selected_provider(mode):
    requests = []
    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Useful feedback'}}]})
    service = make_service(handle)
    if mode == 'connection':
        assert (await service.test_connection())['status'] == 'success'
    else:
        assert await service.generate_feedback(material_title='Lesson', material_content='Text', score=100,
            passed=True, total_questions=3, correct_count=3, incorrect_count=0,
            partial_correct_count=0, incorrect_questions_with_answers=[]) == 'Useful feedback'
    assert str(requests[0].url).startswith('https://openrouter.ai/')


@pytest.mark.parametrize('status', [401, 402, 429, 500])
async def test_provider_errors_do_not_leak_response_body(status):
    service = make_service(lambda r: httpx.Response(status, text='secret key and private text'))
    with pytest.raises(AIServiceError, match=f'HTTP {status}') as error:
        await service.generate_test('Lesson', 3)
    assert 'secret' not in str(error.value)


async def test_timeout_is_controlled():
    def handle(request):
        raise httpx.ReadTimeout('private data', request=request)
    with pytest.raises(AIServiceError, match='AI request timeout'):
        await make_service(handle).generate_test('Lesson', 3)


@pytest.mark.parametrize('body', [{}, {'error': {'message': 'private'}}, {'choices': []},
                                   {'choices': [{'message': {'content': None}}]}])
async def test_malformed_envelope_is_rejected(body):
    with pytest.raises(AIServiceError):
        await make_service(lambda r: httpx.Response(200, json=body)).generate_test('Lesson', 3)


async def test_openrouter_requires_its_own_credentials_not_timeweb():
    called = []
    service = make_service(lambda r: called.append(r), OPENROUTER_MODEL='')
    with pytest.raises(AIServiceError, match='OPENROUTER_MODEL'):
        await service.generate_test('Lesson', 3)
    assert called == []


@pytest.mark.parametrize('case', ['bool_string', 'blank_question', 'blank_option', 'wrong_count',
                                 'wrong_type', 'single_two_correct', 'multiple_one_correct', 'duplicate', 'unknown_field'])
def test_strict_test_validation(case):
    data = copy.deepcopy(ai_test_payload())
    question = data['questions'][0]
    if case == 'bool_string': question['options'][0]['is_correct'] = 'false'
    if case == 'blank_question': question['text'] = ' '
    if case == 'blank_option': question['options'][0]['content'] = ''
    if case == 'wrong_count': data['questions'].pop()
    if case == 'wrong_type': question['type'] = 'essay'
    if case == 'single_two_correct': question['options'][1]['is_correct'] = True
    if case == 'multiple_one_correct': data['questions'][1]['options'][1]['is_correct'] = False
    if case == 'duplicate': question['options'][1]['content'] = question['options'][0]['content']
    if case == 'unknown_field': question['unexpected'] = 'value'
    with pytest.raises(ValueError): validate_test(data, 3, ['single', 'multiple'])


async def test_invalid_json_rejected():
    service = make_service(lambda r: httpx.Response(200, json={'choices': [{'message': {'content': 'not JSON'}}]}))
    with pytest.raises(AIServiceError, match='Invalid AI test structure'):
        await service.generate_test('Lesson', 3)


async def test_truncated_feedback_is_not_returned_as_complete():
    def handle(request):
        assert json.loads(request.content)['max_tokens'] == 4000
        return httpx.Response(200, json={'choices': [
            {'finish_reason': 'length', 'message': {'content': 'incomplete'}}]})

    client = make_service(handle, AI_MAX_TOKENS=4000)
    with pytest.raises(AIServiceError, match='token limit'):
        await client.generate_feedback(material_title='Lesson', material_content='Text', score=100,
            passed=True, total_questions=2, correct_count=2, incorrect_count=0,
            partial_correct_count=0, incorrect_questions_with_answers=[])
