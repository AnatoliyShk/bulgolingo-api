import uuid

from sqlalchemy import BigInteger, Column, DateTime, String, Table, and_, or_, select, true
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.models import User, types
from app.database import Base


class LearningPath(Base):
    __tablename__ = "learning_paths"

    pk: Mapped[int] = mapped_column("id", BigInteger, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column("uuid", UUID(as_uuid=True), unique=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String)
    language: Mapped[str] = mapped_column(String)
    type: Mapped[str] = mapped_column(String)
    level: Mapped[str | None] = mapped_column(String(2), nullable=True)
    created_at: Mapped[DateTime] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[DateTime] = mapped_column(DateTime, nullable=True)

    @classmethod
    def visible_to(cls, user: User | None):
        """WHERE clause, Laravel's LearningPathType::visibleTo(): admins see every type, premium accounts
        regular and premium, everyone else (None is a guest) only regular."""
        if user is None:
            return cls.type == "regular"
        if user.is_admin:
            return true()
        is_premium = select(types.c.id).where(types.c.id == user.type_id, types.c.name == "premium").exists()
        return or_(cls.type == "regular", and_(cls.type == "premium", is_premium))


# Laravel's many-to-many link between learning paths and lessons (bigint pks).
learning_path_lesson = Table(
    "learning_path_lesson",
    Base.metadata,
    Column("learning_path_id", BigInteger),
    Column("lesson_id", BigInteger),
)
