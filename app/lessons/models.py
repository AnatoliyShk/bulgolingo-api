import uuid

from sqlalchemy import BigInteger, Column, DateTime, String, Table, or_, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.models import User
from app.database import Base
from app.learning_paths.models import LearningPath, learning_path_lesson


class Lesson(Base):
    __tablename__ = "lessons"

    pk: Mapped[int] = mapped_column("id", BigInteger, primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column("uuid", UUID(as_uuid=True), unique=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String)
    description: Mapped[str] = mapped_column(String)
    created_at: Mapped[DateTime] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[DateTime] = mapped_column(DateTime, nullable=True)

    @classmethod
    def visible_to(cls, user: User | None):
        """WHERE clause, Laravel's Lesson::scopeVisibleTo(): in a path the user can see, or in no path at all."""
        in_a_path = select(learning_path_lesson.c.lesson_id)
        in_a_visible_path = in_a_path.join(
            LearningPath, LearningPath.pk == learning_path_lesson.c.learning_path_id
        ).where(LearningPath.visible_to(user))
        return or_(cls.pk.in_(in_a_visible_path), cls.pk.not_in(in_a_path))


# One row per exercise a user has finished (bigint pks). Lesson completion is derived from it, as in Laravel.
user_exercise_completions = Table(
    "user_exercise_completions",
    Base.metadata,
    Column("user_id", BigInteger),
    Column("exercise_id", BigInteger),
)
