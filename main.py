from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.router import router as auth_router
from app.database import get_db
from app.learning_paths.router import router as learning_paths_router
from app.exercises.router import router as exercises_router
from app.lessons.router import router as lessons_router
from app.lexemas.router import router as lexemas_router
from app.scripted_dialogues.router import router as scripted_dialogues_router
from app.scripted_lines.router import router as scripted_lines_router
from app.gemini.rag import GEMINI_ERRORS
from app.gemini.router import router as gemini_router
from app.rag.router import router as rag_router
from app.mcp.server import mcp_app, mcp_server


@asynccontextmanager
async def lifespan(app: FastAPI):
    # a mounted sub-app's own lifespan never runs, so start the MCP session manager here
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(title="Bot API", version="0.9.5", lifespan=lifespan)

app.include_router(auth_router)
app.include_router(learning_paths_router)
app.include_router(lessons_router)
app.include_router(exercises_router)
app.include_router(lexemas_router)
app.include_router(scripted_dialogues_router)
app.include_router(scripted_lines_router)
app.include_router(gemini_router)
app.include_router(rag_router)
app.mount("/mcp", mcp_app)  # MCP clients connect to http://localhost:8000/mcp/


async def gemini_unavailable(request: Request, exc: Exception):
    # Gemini failing (quota, outage, bad key) is an upstream fault, not a bug here: 502, not 500
    return JSONResponse(status_code=status.HTTP_502_BAD_GATEWAY, content={"detail": f"Gemini request failed: {exc}"})


for gemini_error in GEMINI_ERRORS:
    app.add_exception_handler(gemini_error, gemini_unavailable)


@app.get("/")
async def root(db: AsyncSession = Depends(get_db)):
    """Health check: 200 when the database answers, 503 when it does not."""
    try:
        await db.execute(text("select 1"))
    except Exception:  # any database failure means the same thing here: not healthy
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"status": "database unavailable"})
    return {"status": "ok"}
