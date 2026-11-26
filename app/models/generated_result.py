import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, Numeric, String, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import TimestampMixin
from app.database.connection import Base


class GeneratedResult(TimestampMixin, Base):
    __tablename__ = "generated_results"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tryon_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    result_path: Mapped[str] = mapped_column(String(500), nullable=False)
    processing_time: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="pending",
        server_default="pending",
        index=True,
    )

    session: Mapped["TryOnSession"] = relationship(back_populates="generated_results")