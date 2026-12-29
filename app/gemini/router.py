from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.config import settings
from app.database import get_db
from app.gemini.limits import spend_or_429
from app.gemini.rag import client, run_gemini

router = APIRouter(tags=["gemini"])


class Query(BaseModel):
    # any logged-in user can call this on our Gemini key, so cap what one request can cost
    prompt: str = Field(min_length=1, max_length=4000)


class Answer(BaseModel):
    response: str


@router.post("/ask", response_model=Answer)
async def ask_gemini(
    query: Query, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    spend_or_429(current_user)
    await db.commit()  # give the connection back while Gemini answers
    result = await run_gemini(client.models.generate_content, model=settings.gemini_model, contents=query.prompt)
    if not result.text:  # None when the safety filter blocks the prompt or the answer
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Gemini gave no answer to this prompt; try rewording it"
        )
    return Answer(response=result.text)
