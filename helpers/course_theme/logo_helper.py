from pathlib import Path
from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError


def verify_logo(path: str) -> str:
    media_types = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}
    try:
        if not 0 < Path(path).stat().st_size <= 5 * 1024 * 1024:
            raise ValueError("Logo exceeds size limit")
        with Image.open(path) as image:
            media_type = media_types.get(image.format)
            if media_type is None or max(image.size) > 4096:
                raise ValueError("Unsupported logo format or dimensions")
            image.verify()
        return media_type
    except (OSError, ValueError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(422, "Logo must be a valid PNG, JPEG, WebP or GIF up to 5 MiB and 4096x4096 pixels") from None
