import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.database import Page, get_db, utcnow
from app.scripted_dialogues.models import ScriptedDialogue
from app.scripted_dialogues.schemas import (
    ScriptedDialogueCreate,
    ScriptedDialogueOut,
    ScriptedDialoguePatch,
    ScriptedDialogueUpdate,
)
from app.scripted_dialogues.service import UnknownBotError, require_bot

router = APIRouter(prefix="/scripted-dialogues", tags=["scripted-dialogues"])


async def _get_dialogue_or_404(dialogue_id: uuid.UUID, db: AsyncSession, user: User) -> ScriptedDialogue:
    result = await db.execute(
        select(ScriptedDialogue).where(ScriptedDialogue.id == dialogue_id, ScriptedDialogue.visible_to(user))
    )
    dialogue = result.scalar_one_or_none()
    if dialogue is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scripted dialogue not found")
    return dialogue


async def _user_pk_or_404(user_id: uuid.UUID, db: AsyncSession, current_user: User) -> int:
    if not current_user.is_admin and user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot assign a dialogue to another user")
    result = await db.execute(select(User.pk).where(User.id == user_id))
    user_pk = result.scalar_one_or_none()
    if user_pk is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user_pk


async def check_bot_exists(bot_id: int, db: AsyncSession) -> None:
    try:
        await require_bot(db, bot_id)
    except UnknownBotError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/", response_model=list[ScriptedDialogueOut])
async def list_scripted_dialogues(
    bot_id: int | None = Query(None),
    user_id: uuid.UUID | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    page: Page = Depends(),
):
    query = select(ScriptedDialogue).where(ScriptedDialogue.visible_to(current_user))
    if bot_id is not None:
        query = query.where(ScriptedDialogue.bot_id == bot_id)
    if user_id is not None:
        query = query.where(ScriptedDialogue.user_pk == await _user_pk_or_404(user_id, db, current_user))
    result = await db.execute(page.apply(query, ScriptedDialogue.pk))
    return result.scalars().all()


@router.post("/", response_model=ScriptedDialogueOut, status_code=status.HTTP_201_CREATED)
async def create_scripted_dialogue(
    payload: ScriptedDialogueCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await check_bot_exists(payload.bot_id, db)
    dialogue = ScriptedDialogue(
        bot_id=payload.bot_id,
        user_pk=await _user_pk_or_404(payload.user_id, db, current_user),
        created_at=utcnow(),
    )
    db.add(dialogue)
    await db.commit()
    await db.refresh(dialogue)
    return dialogue


@router.get("/{dialogue_id}", response_model=ScriptedDialogueOut)
async def get_scripted_dialogue(
    dialogue_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await _get_dialogue_or_404(dialogue_id, db, current_user)


@router.put("/{dialogue_id}", response_model=ScriptedDialogueOut)
async def replace_scripted_dialogue(
    dialogue_id: uuid.UUID,
    payload: ScriptedDialogueUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    dialogue = await _get_dialogue_or_404(dialogue_id, db, current_user)
    await check_bot_exists(payload.bot_id, db)
    dialogue.bot_id = payload.bot_id
    dialogue.user_pk = await _user_pk_or_404(payload.user_id, db, current_user)
    dialogue.updated_at = utcnow()
    await db.commit()
    await db.refresh(dialogue)
    return dialogue


@router.patch("/{dialogue_id}", response_model=ScriptedDialogueOut)
async def update_scripted_dialogue(
    dialogue_id: uuid.UUID,
    payload: ScriptedDialoguePatch,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    dialogue = await _get_dialogue_or_404(dialogue_id, db, current_user)
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "bot_id" in changes:
        await check_bot_exists(changes["bot_id"], db)
        dialogue.bot_id = changes["bot_id"]
    if "user_id" in changes:
        dialogue.user_pk = await _user_pk_or_404(changes["user_id"], db, current_user)
    dialogue.updated_at = utcnow()
    await db.commit()
    await db.refresh(dialogue)
    return dialogue


@router.delete("/{dialogue_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_scripted_dialogue(
    dialogue_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    dialogue = await _get_dialogue_or_404(dialogue_id, db, current_user)
    await db.delete(dialogue)
    await db.commit()
