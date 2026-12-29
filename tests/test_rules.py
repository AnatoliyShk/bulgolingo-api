"""Rules that break silently: the dialogue-tree validator, dialogue ownership, the exercise clause shape,
word normalization, the MCP login check, and the per-user Gemini budget."""

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx2
import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.genai import errors, types
from pydantic import ValidationError
from sqlalchemy import create_engine, insert, select
from sqlalchemy.dialects import postgresql

from app.auth import limits as login_limits
from app.auth import router as auth_router
from app.auth.dependencies import get_current_user
from app.auth.models import ADMIN_ROLE_ID, User, types as account_types
from app.auth.security import create_access_token
from app.config import settings
from app.database import get_db
from app.exercises.models import Exercise, ExerciseOption, ExerciseWordPair, exercise_lesson
from app.gemini.limits import BudgetExceeded, spend
from app.gemini.rag import client
from app.learning_paths.models import LearningPath, learning_path_lesson
from app.lessons.models import Lesson
from app.lexemas.models import Lexema
from app.lexemas.schemas import LexemaCreate
from app.lexemas.service import LexemaRagService
from app.mcp.server import LoginTokenVerifier
from app.rag.schemas import DialogueTreeRequest
from app.scripted_dialogues.models import ScriptedDialogue
from app.scripted_dialogues.service import DialogueTreeService, TreeGenerationError, _GeneratedNode, _GeneratedTree
from main import app


def _node(node_id: str, parent_id: str = "") -> _GeneratedNode:
    return _GeneratedNode(
        id=node_id, parent_id=parent_id, option_bg="", option_en="", line_bg="Здравей", line_en="Hi", lexemas=[]
    )


def _full_tree() -> list[_GeneratedNode]:
    """depth 3, branching 2: n1 -> n1.1, n1.2 -> four leaves."""
    nodes = [_node("n1")]
    for child in ("n1.1", "n1.2"):
        nodes.append(_node(child, "n1"))
        nodes += [_node(f"{child}.{i}", child) for i in (1, 2)]
    return nodes


class FakeSession:
    """Holds a connection from its first query until commit, like AsyncSession; the table has one word."""

    holds_connection = True  # looking up the logged-in user already ran a query

    async def execute(self, query):
        self.holds_connection = True
        return self

    async def commit(self):
        self.holds_connection = False

    def one(self):
        return 1, 1, None

    def scalars(self):
        return SimpleNamespace(all=lambda: [Lexema(pk=1, id=uuid.uuid4(), word="кафе")])

    def all(self):
        return []


REQUEST = DialogueTreeRequest(topic="кафе", depth=3, branching=2)


def test_validate_accepts_a_complete_tree():
    DialogueTreeService._validate(_GeneratedTree(title_bg="", title_en="", nodes=_full_tree()), REQUEST)


@pytest.mark.parametrize(
    "nodes, fault",
    [
        ([n for n in _full_tree() if n.id != "n1.2.2"], "has 1 children, expected 2"),
        (_full_tree() + [_node("n2")], "expected exactly 1 root"),
        (_full_tree() + [_node("n1.1.1.1", "n1.1.1")], "has 1 children, expected 0"),
        (_full_tree() + [_node("n9", "nope")], "unknown parent"),
    ],
    ids=["missing child", "two roots", "too deep", "orphan"],
)
def test_validate_rejects_a_broken_tree(nodes, fault):
    with pytest.raises(TreeGenerationError, match=fault):
        DialogueTreeService._validate(_GeneratedTree(title_bg="", title_en="", nodes=nodes), REQUEST)


def _where(user: User) -> str:
    clause = ScriptedDialogue.visible_to(user)
    return str(clause.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_students_only_see_their_own_dialogues():
    assert _where(User(pk=5, role_id=1)) == "scripted_dialogues.user_id = 5"


def test_admins_see_every_dialogue():
    assert _where(User(pk=5, role_id=ADMIN_ROLE_ID)) == "true"


def _options(texts: list[str], correct: int) -> list[ExerciseOption]:
    return [ExerciseOption(position=i, text=t, is_correct=i == correct) for i, t in enumerate(texts)]


# Expected shapes are copied from rows of Laravel's legacy `clause` column, which match its storedClause().
@pytest.mark.parametrize(
    "exercise, expected",
    [
        (
            Exercise(
                decision_type="fill_in_the_blank",
                prompt="Цената __ ДДС.",
                explanation="The price includes VAT.",
                options=_options(["включена", "включи", "включва"], 2),
            ),
            {
                "sentence": "Цената __ ДДС.",
                "options": ["включена", "включи", "включва"],
                "correct_option": 2,
                "explanation": "The price includes VAT.",
            },
        ),
        (
            Exercise(
                decision_type="image_matching",
                prompt=None,
                explanation="Зелен is green.",
                options=_options(["Розовото прасе.", "Зеленият огър."], 1),
            ),
            {"options": ["Розовото прасе.", "Зеленият огър."], "correct_option": 1, "explanation": "Зелен is green."},
        ),
        (
            Exercise(
                decision_type="true_false",
                prompt="Vitosha is next to Sofia.",
                statement_is_true=True,
                explanation="Correct.",
            ),
            {"sentence": "Vitosha is next to Sofia.", "correct_option": True, "explanation": "Correct."},
        ),
        (
            Exercise(
                decision_type="multiple_choice",
                explanation="Match the adjectives.",
                word_pairs=[
                    ExerciseWordPair(position=0, term="тих", translation="Quiet"),
                    ExerciseWordPair(position=1, term="скъп", translation="Expensive"),
                ],
            ),
            {"pairs": [["Quiet", "тих"], ["Expensive", "скъп"]], "explanation": "Match the adjectives."},
        ),
        (
            Exercise(
                decision_type="multiple_choice",
                explanation="",
                word_pairs=[
                    ExerciseWordPair(position=0, term="тих", translation="Quiet", left_position=1, right_position=0),
                    ExerciseWordPair(position=1, term="скъп", translation="Expensive", left_position=0, right_position=1),
                ],
            ),
            {
                "pairs": [["Quiet", "тих"], ["Expensive", "скъп"]],
                "order": {"left": [1, 0], "right": [0, 1]},
                "explanation": "",
            },
        ),
    ],
    ids=["fill_in_the_blank", "image_matching", "true_false", "multiple_choice", "multiple_choice with board order"],
)
def test_exercise_clause_matches_laravel(exercise, expected):
    assert exercise.clause == expected


@pytest.mark.parametrize(
    "sent, stored",
    [("Утро", "утро"), ("  ДОБРО утро. ", "добро утро"), ("т.е.", "те")],
)
def test_words_are_stored_as_laravel_normalizes_them(sent, stored):
    assert LexemaCreate(word=sent).word == stored


@pytest.mark.parametrize("sent", ["", "   ", "..."])
def test_empty_words_are_rejected(sent):
    with pytest.raises(ValidationError):
        LexemaCreate(word=sent)


USER_ID = uuid.uuid4()


def _signed(claims: dict, key: str | None = None, algorithm: str = "HS256") -> str:
    return jwt.encode(claims, settings.jwt_secret_key if key is None else key, algorithm=algorithm)


def test_mcp_accepts_a_login_token_as_its_user():
    token = asyncio.run(LoginTokenVerifier().verify_token(create_access_token(USER_ID)))
    assert token is not None and token.subject == str(USER_ID)


@pytest.mark.parametrize(
    "token",
    [
        _signed({"sub": str(USER_ID), "exp": datetime(2020, 1, 1, tzinfo=timezone.utc)}),
        _signed({"sub": str(USER_ID), "exp": 9999999999}, key="not-the-server-secret-" + "x" * 10),
        jwt.encode({"sub": str(USER_ID), "exp": 9999999999}, None, algorithm="none"),
        "not-a-jwt",
    ],
    ids=["expired", "wrong secret", "unsigned (alg none)", "garbage"],
)
def test_mcp_refuses_any_other_token(token):
    assert asyncio.run(LoginTokenVerifier().verify_token(token)) is None


def test_gemini_budget_refuses_over_the_limit_until_the_hour_passes(monkeypatch):
    monkeypatch.setattr(settings, "gemini_requests_per_hour", 2)
    student, other = 10_001, 10_002  # pks no other test uses: the budget is shared module state
    spend(student, now=0)
    spend(student, now=600)
    with pytest.raises(BudgetExceeded) as refused:
        spend(student, now=1200)
    assert refused.value.retry_after == 2400  # until the first request is an hour old
    spend(other, now=1200)  # budgets are per user
    spend(student, now=3600)  # the first request aged out, so there is room for one more
    with pytest.raises(BudgetExceeded):
        spend(student, now=3601)


@pytest.mark.parametrize(
    "failure",
    [errors.ServerError(503, {"error": {"message": "overloaded"}}), httpx2.ConnectError("refused"), httpx2.ReadTimeout("timed out")],
)
def test_gemini_failures_are_reported_as_gemini_failures(monkeypatch, failure):
    def fail(**kwargs):
        raise failure

    monkeypatch.setattr(client.models, "generate_content", fail)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: User(pk=10_003))
    monkeypatch.setitem(app.dependency_overrides, get_db, FakeSession)
    response = TestClient(app).post("/ask", json={"prompt": "Здравей"})
    assert response.status_code == 502
    assert response.json()["detail"].startswith("Gemini request failed")

    with pytest.raises(TreeGenerationError, match="Gemini request failed"):
        asyncio.run(DialogueTreeService()._generate_tree("prompt", REQUEST))


@pytest.mark.parametrize(
    "blocked",
    [
        {"prompt_feedback": {"block_reason": "SAFETY"}},  # the prompt was refused
        {"candidates": [{"finish_reason": "SAFETY"}]},  # the answer was refused
    ],
)
def test_ask_says_so_when_gemini_declines(monkeypatch, blocked):
    answer = types.GenerateContentResponse.model_validate(blocked)
    monkeypatch.setattr(client.models, "generate_content", lambda **kwargs: answer)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: User(pk=10_004))
    monkeypatch.setitem(app.dependency_overrides, get_db, FakeSession)
    response = TestClient(app).post("/ask", json={"prompt": "Здравей"})
    assert response.status_code == 422
    assert "no answer" in response.json()["detail"]


def test_login_is_refused_after_five_failures_and_a_success_starts_over(monkeypatch):
    class FakeDb:
        async def execute(self, query):
            return self

        def scalar_one_or_none(self):
            return User(id=uuid.uuid4(), password="right")

    monkeypatch.setattr(login_limits, "_attempts", {})
    monkeypatch.setattr(auth_router, "verify_password", lambda plain, stored: plain == stored)  # skip slow bcrypt
    monkeypatch.setitem(app.dependency_overrides, get_db, FakeDb)
    http = TestClient(app)

    def login(password, email="ana@example.com"):
        return http.post("/login", json={"email": email, "password": password})

    assert [login("wrong").status_code for _ in range(4)] == [401] * 4
    assert login("right").status_code == 200
    assert [login("wrong").status_code for _ in range(5)] == [401] * 5
    refused = login("right", email="ANA@example.com")  # even the right password waits, whatever the case
    assert refused.status_code == 429
    assert 0 < int(refused.headers["Retry-After"]) <= 60
    assert login("right", email="other@example.com").status_code == 200


def test_login_throttle_ends_after_a_minute_and_forgets_old_emails(monkeypatch):
    attempts = {}
    monkeypatch.setattr(login_limits, "_attempts", attempts)
    for second in range(5):
        login_limits.attempt_or_429("ana@example.com", "1.1.1.1", now=second)
    with pytest.raises(HTTPException) as refused:
        login_limits.attempt_or_429("ana@example.com", "1.1.1.1", now=50)
    assert refused.value.headers == {"Retry-After": "10"}
    login_limits.attempt_or_429("ana@example.com", "2.2.2.2", now=50)  # another address has its own count
    login_limits.attempt_or_429("ana@example.com", "1.1.1.1", now=60)
    login_limits.attempt_or_429("bob@example.com", "1.1.1.1", now=200)
    assert list(attempts) == [("bob@example.com", "1.1.1.1")]


@pytest.mark.parametrize(
    "user, paths, lessons",
    [
        (None, {"regular"}, {"regular", "shared", "loose"}),
        (User(role_id=1, type_id=1), {"regular"}, {"regular", "shared", "loose"}),
        (User(role_id=1, type_id=4), {"regular", "premium"}, {"regular", "premium", "shared", "loose"}),
        (
            User(role_id=ADMIN_ROLE_ID, type_id=1),
            {"regular", "premium", "test"},
            {"regular", "premium", "test", "shared", "loose"},
        ),
    ],
    ids=["guest", "student", "premium", "admin"],
)
def test_content_visibility_matches_laravel(user, paths, lessons):
    path_names = ["regular", "premium", "test"]
    lesson_names = ["regular", "premium", "test", "shared", "loose"]  # shared: premium + regular paths; loose: no path
    tables = [LearningPath.__table__, Lesson.__table__, Exercise.__table__]
    links = [account_types, learning_path_lesson, exercise_lesson]
    with create_engine("sqlite://").begin() as db:
        for table in tables + links:
            table.create(db)
        db.execute(insert(account_types), [{"id": 1, "name": "regular"}, {"id": 4, "name": "premium"}])
        for pk, name in enumerate(path_names):
            db.execute(insert(LearningPath).values(pk=pk, name=name, language="BG", type=name))
        for pk, name in enumerate(lesson_names):  # one exercise per lesson, with the same pk and name
            db.execute(insert(Lesson).values(pk=pk, name=name, description=""))
            db.execute(insert(Exercise).values(pk=pk, name=name, decision_type="true_false", explanation=""))
            db.execute(insert(exercise_lesson).values(lesson_id=pk, exercise_id=pk, order=0))
        db.execute(insert(Exercise).values(pk=9, name="no lesson", decision_type="true_false", explanation=""))
        for path_pk, lesson_pk in [(0, 0), (1, 1), (2, 2), (0, 3), (1, 3)]:
            db.execute(insert(learning_path_lesson).values(learning_path_id=path_pk, lesson_id=lesson_pk))

        def visible(model):
            return set(db.scalars(select(model.name).where(model.visible_to(user))))

        assert visible(LearningPath) == paths
        assert visible(Lesson) == lessons
        assert visible(Exercise) == lessons | {"no lesson"}


def test_no_database_connection_is_held_while_gemini_answers(monkeypatch):
    db = FakeSession()
    held = []

    def generate(**kwargs):
        held.append(db.holds_connection)
        return SimpleNamespace(text="Здравей")

    def embed(model, contents, config):
        held.append(db.holds_connection)
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[1.0]) for _ in contents])

    monkeypatch.setattr(client.models, "generate_content", generate)
    monkeypatch.setattr(client.models, "embed_content", embed)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: User(pk=10_005))
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    assert TestClient(app).post("/ask", json={"prompt": "Здравей"}).status_code == 200

    db.holds_connection = True
    found = asyncio.run(LexemaRagService().retrieve(db, "кафе", 1))  # builds the index, then embeds the query
    assert [lexema.word for lexema in found] == ["кафе"]
    assert held == [False, False, False]
