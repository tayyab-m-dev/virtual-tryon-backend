import io
import os
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from PIL import Image

from app.core.config import get_settings
from app.utils.file_utils import safe_join

settings = get_settings()


@dataclass
class ProcessingOutcome:
    status: str
    result_path: str | None
    processing_time: Decimal | None
    error: str | None = None


class TryOnProcessor:
    """Replaceable processing interface. Future FASHN module implements this.

    Path arguments are ABSOLUTE private filesystem paths (never exposed via the
    API). File ownership: the processor owns any temp/partial files it creates
    and must remove them on failure; the endpoint owns cleanup of the final
    result file. ``track`` is an optional callback the processor should call with
    the absolute result path the instant the final file exists, so the endpoint
    can clean it up even if processing fails before returning.
    """

    def process(
        self,
        session_id: uuid.UUID,
        person_path: str,
        clothing_path: str,
        track: Callable[[str], None] | None = None,
    ) -> ProcessingOutcome:
        raise NotImplementedError


class MockTryOnProcessor(TryOnProcessor):
    """Mock processor: writes a real placeholder result file. No real AI.

    Writes to a .part temp file and only promotes it to the final result file on
    success, so a failure before returning leaves no orphaned result file.
    """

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
        target = safe_join(settings.RESULTS_DIR, name)
        tmp = target + ".part"
        try:
            with open(tmp, "wb") as fh:
                fh.write(buf.getvalue())
            os.replace(tmp, target)
            # Register the final file for endpoint cleanup as soon as it exists.
            if track is not None:
                track(target)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        elapsed = Decimal(str(round(time.perf_counter() - start, 3)))
        return ProcessingOutcome(
            status="completed", result_path=name, processing_time=elapsed
        )


def get_processor() -> TryOnProcessor:
    # Only "mock" is implemented; the interface lets FASHN drop in later without
    # changing the API contract.
    return MockTryOnProcessor()