"""Speech recognition entry point. Executed by the worker, never by an API request."""
import argparse
import json
from pathlib import Path


class TranscriptionFailure(Exception):
    def __init__(self, code):
        self.code = code


class TranscriptionService:
    def transcribe_segments(self, source, *, model_name, language, model_dir, local_only,
                            max_duration, max_segments, max_chars):
        import av
        from faster_whisper import WhisperModel
        import numpy as np

        # Decode incrementally with a duration bound before allocating the complete waveform.
        try:
            with av.open(str(source), metadata_errors='ignore', options={'protocol_whitelist': 'file,pipe'}) as container:
                stream = next((stream for stream in container.streams if stream.type == 'audio'), None)
                if stream is None:
                    raise TranscriptionFailure('invalid_media')
                resampler = av.AudioResampler(format='s16', layout='mono', rate=16000)
                chunks, samples = [], 0
                for frame in container.decode(stream):
                    for converted in resampler.resample(frame):
                        samples += converted.samples
                        if samples > max_duration * 16000:
                            raise TranscriptionFailure('transcription_limit')
                        chunks.append(converted.to_ndarray().reshape(-1))
                for converted in resampler.resample(None):
                    samples += converted.samples
                    if samples > max_duration * 16000:
                        raise TranscriptionFailure('transcription_limit')
                    chunks.append(converted.to_ndarray().reshape(-1))
                if not samples:
                    raise TranscriptionFailure('invalid_media')
                audio = np.concatenate(chunks).astype(np.float32) / 32768.0
        except TranscriptionFailure:
            raise
        except Exception:
            raise TranscriptionFailure('invalid_media') from None
        try:
            model = WhisperModel(model_name, device='cpu', compute_type='int8', cpu_threads=1,
                                 num_workers=1, download_root=str(model_dir), local_files_only=local_only)
        except Exception:
            raise TranscriptionFailure('model_unavailable') from None
        duration = samples / 16000
        segments, info = model.transcribe(audio, language=None if language == 'auto' else language,
                                           vad_filter=True, beam_size=5)
        result, text_length = [], 0
        for segment in segments:
            text = segment.text.replace('\x00', '').strip()
            if not text:
                continue
            text_length += len(text) + 1
            if len(result) >= max_segments or text_length > max_chars:
                raise TranscriptionFailure('transcription_limit')
            start, end = max(0.0, min(segment.start, duration)), max(0.0, min(segment.end, duration))
            result.append({'start': start, 'end': max(start, end), 'text': text})
        return {'schema_version': 1, 'language': info.language, 'duration_seconds': duration, 'segments': result}


transcription_service = TranscriptionService()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--parameters', required=True)
    args = parser.parse_args()
    try:
        result = transcription_service.transcribe_segments(Path(args.input), **json.loads(args.parameters))
    except TranscriptionFailure as error:
        result = {'error_code': error.code}
    except Exception:
        result = {'error_code': 'transcription_failed'}
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    main()
