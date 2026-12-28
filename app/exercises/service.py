import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exercises.models import Exercise


class ExerciseService:
    @staticmethod
    async def get_exercise(db: AsyncSession, exercise_id: uuid.UUID) -> Exercise | None:
        result = await db.execute(select(Exercise).where(Exercise.id == exercise_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_random_fill_in_the_blank_exercise(db: AsyncSession) -> Exercise | None:
        result = await db.execute(
            select(Exercise)
            # the Telegram chat is not a user, so it gets what a guest may see: no premium or test content
            .where(Exercise.decision_type == "fill_in_the_blank", Exercise.visible_to(None))
            .order_by(func.random())
            .limit(1)
        )
        return result.scalars().first()
