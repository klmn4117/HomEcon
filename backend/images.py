import io
import warnings
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError
from starlette.responses import JSONResponse

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class UploadLimitMiddleware:
    """Bound the multipart body before the parser spools an oversized upload to disk."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or scope["path"].rstrip("/") != "/receipts"
        ):
            return await self.app(scope, receive, send)
        maximum = MAX_IMAGE_BYTES + 65536  # multipart field/header overhead
        for key, value in scope["headers"]:
            if key == b"content-length":
                try:
                    length = int(value)
                except ValueError:
                    return await JSONResponse({"detail": "Content-Lengthが不正です"}, 400)(
                        scope, receive, send
                    )
                if length > maximum:
                    return await JSONResponse({"detail": "画像は10MiB以下にしてください"}, 413)(
                        scope, receive, send
                    )
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > maximum:
                raise HTTPException(413, "画像は10MiB以下にしてください")
            return message

        await self.app(scope, limited_receive, send)


def store_image(data: bytes, directory: Path) -> str:
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "画像は10MiB以下にしてください")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=tuple(FORMATS)) as image:
                suffix = FORMATS.get(image.format)
                if not suffix or image.width * image.height > MAX_PIXELS:
                    raise HTTPException(422, "JPEG・PNG・WebP、2000万画素以下にしてください")
                if getattr(image, "n_frames", 1) != 1:
                    raise HTTPException(422, "静止画像を使用してください")
                image.verify()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise HTTPException(422, "有効な画像ファイルではありません") from None
    directory.mkdir(parents=True, exist_ok=True)
    name = uuid4().hex + suffix
    try:
        with (directory / name).open("xb") as output:
            output.write(data)
    except OSError:
        (directory / name).unlink(missing_ok=True)
        raise
    return name


def image_path(directory: Path, name: str | None) -> Path:
    if not name or Path(name).name != name:
        raise HTTPException(404, "画像が見つかりません")
    path = (directory / name).resolve()
    if path.parent != directory.resolve() or not path.is_file():
        raise HTTPException(404, "画像が見つかりません")
    return path
