import hashlib
import json

from AI.ai_service import AIService, AIServiceError
from AI.summary_schemas import SummarySection
from helpers.jobs.job_helper import TaskError
from helpers.jobs.thread_helper import run_blocking
from .storage_helper import read_progress, write_progress
from .summary_helper import LectureSummaryDocument, SummaryChapter


def _encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


async def generate_summary(root, payload, chunks, transcription, config):
    progress = await run_blocking(read_progress, root, payload, config)
    client = AIService(config=config.model_copy(update={'AI_TIMEOUT': min(config.AI_TIMEOUT, config.SUMMARY_REQUEST_TIMEOUT_SECONDS)}))

    async def section(data, *, combine=False):
        key = ('reduce:' if combine else 'map:') + hashlib.sha256(_encoded(data).encode()).hexdigest()
        if key in progress.nodes:
            return progress.nodes[key]
        if progress.requests >= config.SUMMARY_MAX_REQUESTS:
            raise TaskError('summary_request_limit', permanent=True)
        progress.requests += 1
        await run_blocking(write_progress, root, payload, progress, config)
        try:
            result = await client.summarize_lecture(data, language=config.SUMMARY_LANGUAGE,
                combine=combine, max_tokens=config.SUMMARY_RESPONSE_MAX_TOKENS)
            result = SummarySection.model_validate(result)
        except (AIServiceError, ValueError, TypeError):
            raise TaskError('summary_ai_error') from None
        progress.nodes[key] = result
        await run_blocking(write_progress, root, payload, progress, config)
        return result

    notes = []
    chapters = []
    for chunk in chunks:
        note = await section(chunk.model_dump())
        notes.append(note)
        chapters.append(SummaryChapter(**note.model_dump(), start=chunk.start, end=chunk.end))

    while len(notes) > 1:
        groups, current = [], []
        for note in notes:
            candidate = current + [note]
            if len(_encoded([item.model_dump() for item in candidate])) > config.SUMMARY_REDUCE_CHARS:
                if not current:
                    raise TaskError('summary_limit', permanent=True)
                groups.append(current)
                current = [note]
            else:
                current = candidate
        if current:
            groups.append(current)
        if len(groups) >= len(notes):
            raise TaskError('summary_limit', permanent=True)
        reduced = []
        for group in groups:
            reduced.append(group[0] if len(group) == 1 else
                           await section([item.model_dump() for item in group], combine=True))
        notes = reduced

    result = LectureSummaryDocument(**notes[0].model_dump(), chapters=chapters,
        transcription_id=payload.transcription_id, transcription_sha256=payload.transcription_sha256,
        profile=payload.profile, language=config.SUMMARY_LANGUAGE, duration_seconds=transcription.duration_seconds)
    return result, progress.requests
