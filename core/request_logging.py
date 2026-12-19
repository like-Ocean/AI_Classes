import logging
from time import monotonic
from uuid import uuid4

from starlette.datastructures import MutableHeaders

from core.event_log import event, request_id


class RequestLogging:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        identifier = uuid4().hex
        token = request_id.set(identifier)
        scope.setdefault('state', {})['request_id'] = identifier
        started = monotonic()
        status = 500
        failure = None

        async def respond(message):
            nonlocal status
            if message['type'] == 'http.response.start':
                status = message['status']
                MutableHeaders(scope=message)['X-Request-ID'] = identifier
            await send(message)

        try:
            await self.app(scope, receive, respond)
        except Exception as error:
            failure = error
            raise
        finally:
            try:
                event('http.request', level=logging.ERROR if failure or status >= 500 else logging.INFO,
                      method=scope['method'], route=getattr(scope.get('route'), 'path', None),
                      status=status, duration_ms=int((monotonic() - started) * 1000), error=failure)
            finally:
                request_id.reset(token)
