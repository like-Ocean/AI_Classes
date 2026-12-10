from starlette.responses import JSONResponse


class TusMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '').rstrip('/')
        base = '/api/uploads'
        resource = path == base or (path.startswith(base + '/') and '/' not in path[len(base) + 1:])
        if scope['type'] != 'http' or not resource:
            return await self.app(scope, receive, send)
        headers = dict(scope['headers'])
        method = headers.get(b'x-http-method-override', scope['method'].encode()).decode('ascii', errors='replace').upper()
        if method not in ('POST', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'):
            response = JSONResponse({'detail': 'Method is not supported for tus uploads'}, status_code=405)
        elif method != 'OPTIONS' and headers.get(b'tus-resumable') != b'1.0.0':
            response = JSONResponse({'detail': 'Tus-Resumable: 1.0.0 is required'}, status_code=412,
                                    headers={'Tus-Version': '1.0.0'})
        else:
            response = None

        async def versioned_send(message):
            if message['type'] == 'http.response.start':
                outgoing = [(key, value) for key, value in message.get('headers', [])
                            if key.lower() not in (b'tus-resumable', b'cache-control')]
                outgoing += [(b'tus-resumable', b'1.0.0'), (b'cache-control', b'private, no-store')]
                message = {**message, 'headers': outgoing}
            await send(message)

        if response is not None:
            return await response(scope, receive, versioned_send)
        return await self.app({**scope, 'method': method}, receive, versioned_send)
