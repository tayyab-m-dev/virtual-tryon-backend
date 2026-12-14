import io
import os
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from PIL import Image

from app.core.config import get_settings
from app.services.storage import upload_file
from app.utils.file_utils import safe_join

settings = get_settings()


@dataclass
class ProcessingOutcome:
    status: str
    result_path: str | None
    processing_time: Decimal | None
    error: str | None = None


class TryOnProcessor:
    """Replaceable processing interface. Future FASHN module implements this."""

    def process(
        self,
        session_id: uuid.UUID,
        person_path: str,
        clothing_path: str,
        track: Callable[[str], None] | None = None,
    ) -> ProcessingOutcome:
        raise NotImplementedError


class MockTryOnProcessor(TryOnProcessor):
    """Mock processor: writes a grey placeholder result. No real AI."""

    def process(
        self,
        session_id: uuid.UUID,
        person_path: str,
        clothing_path: str,
        track: Callable[[str], None] | None = None,
    ) -> ProcessingOutcome:
        start = time.perf_counter()
        buf = io.BytesIO()
        Image.new("RGB", (512, 512), (210, 210, 210)).save(buf, format="PNG")
        name = f"{uuid.uuid4().hex}.png"
        os.makedirs(settings.RESULTS_DIR, exist_ok=True)
        target = safe_join(settings.RESULTS_DIR, name)
        tmp = target + ".part"
        try:
            with open(tmp, "wb") as fh:
                fh.write(buf.getvalue())
            os.replace(tmp, target)
            if track is not None:
                track(target)
            upload_file(target, f"results/{name}")
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        elapsed = Decimal(str(round(time.perf_counter() - start, 3)))
        return ProcessingOutcome(
            status="completed", result_path=name, processing_time=elapsed
        )


def get_processor() -> TryOnProcessor:
    # Only "mock" is implemented.
    return MockTryOnProcessor()