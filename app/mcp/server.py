"""MCP server: lets an AI client (Claude Code, Claude Desktop, ...) generate dialogue trees.

Mounted by main.py at `/mcp/`. Clients authenticate with the same bearer token `POST /login` returns,
so a tool runs as that user, exactly like the REST route `POST /rag/dialogue-trees`.
"""

import uuid

import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import ValidationError
from sqlalchemy import select

from app.auth.models import User
from app.auth.security import decode_access_token
from app.database import AsyncSessionLocal
from app.gemini.limits import BudgetExceeded, spend
from app.gemini.rag import GEMINI_ERRORS
from app.rag.schemas import DialogueTreeOut, DialogueTreeRequest
from app.scripted_dialogues.service import DialogueTreeService, TreeGenerationError, UnknownBotError


class LoginTokenVerifier:
    """Accepts the JWTs issued by `POST /login`; the user's uuid becomes the token's subject."""

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            user_id = decode_access_token(token)
        except jwt.PyJWTError:
            return None
        return AccessToken(token=token, client_id=str(user_id), subject=str(user_id), scopes=[], expires_at=None)


mcp_server = MCPServer(
    name="BalkanBuddy AI",
    instructions=(
        "Generates fully scripted Bulgarian dialogue trees grounded in the course vocabulary. "
        "Course content (learning paths, lessons, exercises) is served by the separate BalkanBuddy Content server."
    ),
    token_verifier=LoginTokenVerifier(),
    # AuthSettings is what switches the bearer check on. issuer_url is required by the model but only
    # advertised in OAuth metadata, which this server does not publish: tokens come from POST /login.
    auth=AuthSettings(issuer_url="http://localhost:8000", resource_server_url=None),
)

dialogue_tree_service = DialogueTreeService()


async def _current_user(db) -> User:
    token = get_access_token()
    user = (await db.execute(select(User).where(User.id == uuid.UUID(token.subject)))).scalar_one_or_none()
    if user is None:
        raise ToolError("The user behind this token no longer exists; log in again.")
    return user


@mcp_server.tool(
    annotations=ToolAnnotations(
        title="Generate dialogue tree",
        readOnlyHint=False,  # saves a scripted dialogue when bot_id is given
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,  # calls Gemini
    )
)
async def generate_dialogue_tree(
    topic: str,
    level: str = "A1",
    depth: int = 3,
    branching: int = 2,
    lexemas: int = 12,
    bot_id: int | None = None,
) -> DialogueTreeOut:
    """Generate a fully scripted Bulgarian dialogue tree for a learner, grounded in stored vocabulary.

    Args:
        topic: What the conversation is about, e.g. "ordering coffee". At most 200 characters.
        level: CEFR level, A1-C2.
        depth: Levels in the tree, 1-5.
        branching: Replies the learner can pick at each node, 1-4. depth and branching together
            may need at most 40 nodes.
        lexemas: How many stored words to retrieve as context, 1-50.
        bot_id: When set, the tree is also saved as a scripted dialogue for that bot,
            and dialogue_id in the result is filled in. Leave empty to only preview.

    Each node has Bulgarian and English lines, the words it uses, and the replies leading to its children.
    One call costs up to two Gemini requests; review the tree before saving it with a bot_id.
    """
    try:
        request = DialogueTreeRequest(
            topic=topic, level=level, depth=depth, branching=branching, lexemas=lexemas, bot_id=bot_id
        )
    except ValidationError as exc:
        raise ToolError(f"Invalid arguments: {exc}") from exc

    async with AsyncSessionLocal() as db:
        user = await _current_user(db)
        try:
            spend(user.pk)
        except BudgetExceeded as exc:
            raise ToolError(str(exc)) from exc
        try:
            return await dialogue_tree_service.generate(db, request, user)
        except (UnknownBotError, TreeGenerationError) as exc:
            raise ToolError(str(exc)) from exc
        except GEMINI_ERRORS as exc:
            raise ToolError(f"Gemini request failed: {exc}") from exc


# streamable_http_path="/" because main.py mounts this app at /mcp; stateless: every call stands alone
mcp_app = mcp_server.streamable_http_app(streamable_http_path="/", stateless_http=True, json_response=True)
