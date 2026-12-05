from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict


def normalize_word(word: str) -> str:
    """Laravel's Exercise::normalizeWord (no dots, lowercase, trimmed), which every stored word follows,
    so one word never becomes two rows under the case-sensitive unique (language_id, word) index."""
    return word.replace(".", "").lower().strip()


def _word(word: str) -> str:
    word = normalize_word(word)
    if not word:
        raise ValueError("word is empty once dots and spaces are removed")
    return word


Word = Annotated[str, AfterValidator(_word)]


class LexemaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    word: str
    created_at: datetime | None
    updated_at: datetime | None


class LexemaCreate(BaseModel):
    word: Word


class LexemaUpdate(BaseModel):
    word: Word


class LexemaPatch(BaseModel):
    word: Word | None = None
