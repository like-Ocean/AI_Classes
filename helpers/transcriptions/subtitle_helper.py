from decimal import Decimal, ROUND_HALF_UP
from html import escape
import re


def _milliseconds(seconds):
    return int((Decimal(str(seconds)) * 1000).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def _timestamp(milliseconds, separator):
    hours, remainder = divmod(milliseconds, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    seconds, fraction = divmod(remainder, 1000)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{fraction:03d}'


def _cue_text(text):
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufeff]', '', text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return escape('\n'.join(lines), quote=False)


def render_subtitles(document, subtitle_format):
    if subtitle_format not in ('srt', 'vtt'):
        raise ValueError('Unsupported subtitle format')
    separator = ',' if subtitle_format == 'srt' else '.'
    cues = []
    for segment in document.segments:
        start = _milliseconds(min(segment.start, document.duration_seconds))
        end = _milliseconds(min(segment.end, document.duration_seconds))
        text = _cue_text(segment.text)
        if end <= start or not text:
            continue
        number = len(cues) + 1
        cues.append(f'{number}\n{_timestamp(start, separator)} --> {_timestamp(end, separator)}\n{text}\n\n')
    prefix = 'WEBVTT\n\n' if subtitle_format == 'vtt' else ''
    return prefix + ''.join(cues)
