import json
import logging
from contextvars import ContextVar
from datetime import datetime, timezone
from uuid import UUID


request_id = ContextVar('request_id', default=None)
logger = logging.getLogger('lotos')


def event(name, *, level=logging.INFO, job_id=None, error=None, **metrics):
    # Call sites supply constant event names. Never pass free text or exception details.
    fields = {'event': name, 'request_id': request_id.get()}
    if isinstance(job_id, UUID):
        fields['job_id'] = str(job_id)
    if 'code' in metrics:
        from helpers.jobs.job_helper import ERROR_MESSAGES
        if metrics['code'] in ERROR_MESSAGES:
            fields['code'] = metrics['code']
    if error is not None:
        fields['error_type'] = type(error).__name__
    for key in ('status', 'duration_ms', 'attempt'):
        if isinstance(metrics.get(key), int):
            fields[key] = metrics[key]
    if metrics.get('method') in ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'):
        fields['method'] = metrics['method']
    if metrics.get('route'):
        fields['route'] = metrics['route']  # registered route template only
    logger.log(level, name, extra={'fields': fields})


class EventFormatter(logging.Formatter):
    def __init__(self, service):
        super().__init__()
        self.service = service

    def format(self, record):
        # Library messages, URLs, SQL parameters and tracebacks can contain secrets.
        data = dict(timestamp=datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                    level=record.levelname, service=self.service)
        if record.name == 'lotos' and hasattr(record, 'fields'):
            data.update(record.fields)
        else:
            data.update(event='runtime', request_id=request_id.get())
            if record.name.split('.')[0] in ('passlib', 'uvicorn', 'httpx', 'sqlalchemy', 'asyncio'):
                data['component'] = record.name.split('.')[0]
            if record.exc_info and record.exc_info[0]:
                data['error_type'] = record.exc_info[0].__name__
        return json.dumps(data, ensure_ascii=False)


def configure_logging(service, level='INFO'):
    stream = logging.StreamHandler()
    stream.setFormatter(EventFormatter(service))
    logging.basicConfig(level=logging.WARNING, handlers=[stream], force=True)
    logger.setLevel(level.upper())
    for name in ('uvicorn', 'uvicorn.error', 'uvicorn.access'):
        channel = logging.getLogger(name)
        channel.handlers.clear()
        channel.propagate = True
        channel.setLevel(logging.WARNING)
