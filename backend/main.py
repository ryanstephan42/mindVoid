import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    or_,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, declarative_base, sessionmaker


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


logger = logging.getLogger(__name__)
SQLALCHEMY_DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./mindvoid.db")
AUTH_DISABLED_WARNING = "MindVoid auth is disabled because MINDVOID_PASSWORD is unset or empty."
AUTH_KEY_WARNING = "Token signing key is unset; generated a random key, so tokens will not survive a restart."
_GENERATED_AUTH_SECRET = secrets.token_urlsafe(32)


def get_auth_password() -> Optional[str]:
    password = os.getenv("MINDVOID_PASSWORD")
    if not password:
        return None
    return password


def is_auth_required() -> bool:
    return get_auth_password() is not None


def get_auth_secret() -> str:
    return os.getenv("MINDVOID_SECRET") or _GENERATED_AUTH_SECRET


def get_token_ttl_hours() -> int:
    configured = os.getenv("MINDVOID_TOKEN_TTL_HOURS")
    if configured:
        try:
            return int(configured)
        except ValueError as exc:
            raise HTTPException(status_code=500, detail="Invalid MINDVOID_TOKEN_TTL_HOURS") from exc
    return 720


def encode_token_part(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def get_token_signing_key() -> bytes:
    # Derive the signing key from both the secret and the current password so that
    # changing MINDVOID_PASSWORD immediately invalidates every existing session.
    password = get_auth_password() or ""
    return hashlib.sha256(f"{get_auth_secret()}:{password}".encode("utf-8")).digest()


def password_digest(value: str) -> bytes:
    # Hash before comparing so compare_digest never sees non-ASCII str input.
    return hashlib.sha256(value.encode("utf-8")).digest()


def decode_token_part(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_auth_token(expires_at: datetime) -> str:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    payload = json.dumps(
        {"exp": int(expires_at.timestamp())},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    signature = hmac.new(get_token_signing_key(), payload, hashlib.sha256).digest()
    return f"{encode_token_part(payload)}.{encode_token_part(signature)}"


def verify_auth_token(token: str) -> bool:
    try:
        encoded_payload, encoded_signature = token.split(".", 1)
        payload = decode_token_part(encoded_payload)
        signature = decode_token_part(encoded_signature)
    except (ValueError, TypeError, binascii.Error):
        return False

    expected_signature = hmac.new(get_token_signing_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected_signature):
        return False

    try:
        token_data = json.loads(payload.decode("utf-8"))
        expires_at = datetime.fromtimestamp(token_data["exp"], timezone.utc)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError, OSError):
        return False

    return utc_now() <= expires_at


def require_auth(authorization: Optional[str] = Header(default=None)):
    if not is_auth_required():
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise_auth_error()
    token = authorization.removeprefix("Bearer ").strip()
    if not token or not verify_auth_token(token):
        raise_auth_error()


def raise_auth_error():
    raise HTTPException(
        status_code=401,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


def is_sqlite_database_url(database_url: str) -> bool:
    return database_url.startswith("sqlite:")


def create_database_engine(database_url: str = SQLALCHEMY_DATABASE_URL, **kwargs):
    if is_sqlite_database_url(database_url):
        kwargs.setdefault("connect_args", {"check_same_thread": False})
    db_engine = create_engine(database_url, **kwargs)

    if is_sqlite_database_url(database_url):
        @event.listens_for(db_engine, "connect")
        def enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return db_engine


engine = create_database_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class ThoughtModel(Base):
    __tablename__ = "thoughts"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=True)
    content = Column(String(10000), nullable=False)
    x_pos = Column(Float, default=0.0)
    y_pos = Column(Float, default=0.0)
    width = Column(Float, nullable=True)
    height = Column(Float, nullable=True)
    needs_action = Column(Boolean, default=False)
    is_group = Column(Boolean, default=False)
    is_locked = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utc_now)
    last_seen_at = Column(DateTime(timezone=True), nullable=True)


class LinkModel(Base):
    __tablename__ = "links"
    __table_args__ = (UniqueConstraint("source_id", "target_id", name="uq_links_source_target"),)

    id = Column(Integer, primary_key=True, index=True)
    source_id = Column(Integer, ForeignKey("thoughts.id", ondelete="CASCADE"), nullable=False)
    target_id = Column(Integer, ForeignKey("thoughts.id", ondelete="CASCADE"), nullable=False)


class DrawingModel(Base):
    __tablename__ = "drawings"

    id = Column(Integer, primary_key=True, index=True)
    type = Column(String, nullable=False)
    x = Column(Float, default=0.0)
    y = Column(Float, default=0.0)
    width = Column(Float, nullable=True)
    height = Column(Float, nullable=True)
    points = Column(String(100000), nullable=True)
    text = Column(String(2000), nullable=True)
    color = Column(String, default="#64748b")
    stroke_width = Column(Float, default=2.0)
    created_at = Column(DateTime(timezone=True), default=utc_now)


class SyncIdentityModel(Base):
    __tablename__ = "sync_identity"

    id = Column(Integer, primary_key=True)
    value = Column(String(36), nullable=False)


class SyncReceiptModel(Base):
    __tablename__ = "sync_receipts"

    operation_id = Column(String(36), primary_key=True)
    request_hash = Column(String(64), nullable=False)
    response = Column(Text, nullable=False)


class ProcessingJobModel(Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (UniqueConstraint("thought_id", "source_revision"),)

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    thought_id = Column(Integer, nullable=False, index=True)
    source_revision = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False, default="queued")
    proposal = Column(Text, nullable=True)
    proposal_hash = Column(String(64), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))
    lease_until = Column(DateTime, nullable=True)
    lease_token = Column(String(36), nullable=True)
    error = Column(String(500), nullable=True)
    external_id = Column(String(100), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))


class ScheduledNoticeModel(Base):
    __tablename__ = "scheduled_notices"

    id = Column(String(36), primary_key=True)
    thought_id = Column(Integer, nullable=False, index=True)
    source_revision = Column(String(64), nullable=False)
    proposal = Column(Text, nullable=False)
    due_at = Column(DateTime, nullable=False)
    status = Column(String(20), nullable=False, default="queued")
    external_id = Column(String(250), nullable=True)
    error = Column(String(500), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))
    lease_until = Column(DateTime, nullable=True)
    session_hash = Column(String(64), nullable=True)


class IssueWatchModel(Base):
    __tablename__ = "issue_watches"
    __table_args__ = (UniqueConstraint("repository", "number"),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    repository = Column(String(200), nullable=False)
    number = Column(Integer, nullable=False)
    issue_hash = Column(String(64), nullable=True)
    issue = Column(Text, nullable=True)
    error = Column(String(500), nullable=True)


class AgentPlanModel(Base):
    __tablename__ = "agent_plans"
    __table_args__ = (UniqueConstraint("watch_id", "issue_hash"),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    watch_id = Column(String(36), nullable=False)
    issue_hash = Column(String(64), nullable=False)
    issue = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="queued")
    plan = Column(Text, nullable=True)
    error = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))


class WorkerHealthModel(Base):
    __tablename__ = "worker_health"
    id = Column(Integer, primary_key=True)
    last_seen_at = Column(DateTime, nullable=False)
    status = Column(String(20), nullable=False)
    error = Column(String(500), nullable=True)


def report_worker_health(db, worker_id, status, error=None):
    health = db.get(WorkerHealthModel, worker_id)
    if health is None:
        health = WorkerHealthModel(id=worker_id)
        db.add(health)
    health.last_seen_at, health.status, health.error = utc_now().replace(tzinfo=None), status, error


def ensure_schema(db_engine):
    inspector = inspect(db_engine)
    if not inspector.has_table("thoughts"):
        return
    thought_columns = {column["name"] for column in inspector.get_columns("thoughts")}
    if "last_seen_at" not in thought_columns:
        with db_engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE thoughts ADD COLUMN last_seen_at DATETIME")


Base.metadata.create_all(bind=engine)
ensure_schema(engine)


class TimestampMixin(BaseModel):
    created_at: datetime

    @field_validator("created_at", "last_seen_at", check_fields=False)
    @classmethod
    def ensure_timezone(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    @field_serializer("created_at", "last_seen_at", check_fields=False)
    def serialize_timestamp(self, value: Optional[datetime]) -> Optional[str]:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()


class ThoughtBase(BaseModel):
    content: str = Field(max_length=10000)
    title: Optional[str] = Field(default=None, max_length=200)
    x_pos: float = 0.0
    y_pos: float = 0.0
    width: Optional[float] = None
    height: Optional[float] = None
    needs_action: bool = False
    is_group: bool = False
    is_locked: bool = False

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be empty")
        return value


class ThoughtUpdate(BaseModel):
    content: Optional[str] = Field(default=None, max_length=10000)
    title: Optional[str] = Field(default=None, max_length=200)
    x_pos: Optional[float] = None
    y_pos: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    needs_action: Optional[bool] = None
    is_group: Optional[bool] = None
    is_locked: Optional[bool] = None

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("content must not be empty")
        return value


class Thought(ThoughtBase, TimestampMixin):
    id: int
    last_seen_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class LinkBase(BaseModel):
    source_id: int
    target_id: int


class Link(LinkBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class LoginRequest(BaseModel):
    password: str


class LoginResponse(BaseModel):
    token: str
    expires_at: datetime

    @field_serializer("expires_at")
    def serialize_expires_at(self, value: datetime) -> str:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()


DrawingType = Literal["rectangle", "circle", "triangle", "line", "arrow", "text", "freehand"]
HEX_COLOR_PATTERN = r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$"


class DrawingBase(BaseModel):
    type: DrawingType
    x: float = 0.0
    y: float = 0.0
    width: Optional[float] = None
    height: Optional[float] = None
    points: Optional[str] = Field(default=None, max_length=100000)
    text: Optional[str] = Field(default=None, max_length=2000)
    color: str = Field(default="#64748b", pattern=HEX_COLOR_PATTERN)
    stroke_width: float = 2.0

    @field_validator("points")
    @classmethod
    def points_must_be_json(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            try:
                json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("points must be valid JSON") from exc
        return value


class DrawingUpdate(BaseModel):
    type: Optional[DrawingType] = None
    x: Optional[float] = None
    y: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    points: Optional[str] = Field(default=None, max_length=100000)
    text: Optional[str] = Field(default=None, max_length=2000)
    color: Optional[str] = Field(default=None, pattern=HEX_COLOR_PATTERN)
    stroke_width: Optional[float] = None

    @field_validator("points")
    @classmethod
    def points_must_be_json(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            try:
                json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("points must be valid JSON") from exc
        return value


class Drawing(DrawingBase, TimestampMixin):
    id: int

    model_config = ConfigDict(from_attributes=True)


def get_cors_origins() -> list[str]:
    configured = os.getenv("CORS_ORIGINS")
    if configured:
        return [origin.strip() for origin in configured.split(",") if origin.strip()]
    return ["http://localhost:3003", "http://127.0.0.1:3003"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not is_auth_required():
        logger.warning(AUTH_DISABLED_WARNING)
    if not os.getenv("MINDVOID_SECRET"):
        logger.warning(AUTH_KEY_WARNING)
    yield


app = FastAPI(lifespan=lifespan)

cors_origins = get_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials="*" not in cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/auth/status")
def auth_status():
    return {"auth_required": is_auth_required()}


@app.post("/auth/login", response_model=LoginResponse)
def auth_login(login: LoginRequest):
    configured_password = get_auth_password()
    if configured_password is None:
        raise HTTPException(status_code=400, detail="Auth is disabled because MINDVOID_PASSWORD is unset or empty")
    if not hmac.compare_digest(password_digest(login.password), password_digest(configured_password)):
        raise HTTPException(status_code=401, detail="Invalid password")

    expires_at = utc_now() + timedelta(hours=get_token_ttl_hours())
    return {"token": create_auth_token(expires_at), "expires_at": expires_at}


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@app.post("/thoughts/", response_model=Thought, dependencies=[Depends(require_auth)])
def create_thought(thought: ThoughtBase, db: Session = Depends(get_db)):
    db_thought = ThoughtModel(**thought.model_dump())
    db.add(db_thought)
    db.flush()
    queue_thought(db_thought, db, new=True)
    db.commit()
    db.refresh(db_thought)
    return db_thought


@app.get("/thoughts/", response_model=List[Thought], dependencies=[Depends(require_auth)])
def read_thoughts(
    q: Optional[str] = None,
    needs_action: Optional[bool] = None,
    created_after: Optional[datetime] = None,
    created_before: Optional[datetime] = None,
    limit: Optional[int] = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    query = db.query(ThoughtModel)
    if q is not None:
        pattern = f"%{escape_like(q)}%"
        query = query.filter(
            or_(
                ThoughtModel.title.ilike(pattern, escape="\\"),
                ThoughtModel.content.ilike(pattern, escape="\\"),
            )
        )
    if needs_action is not None:
        query = query.filter(ThoughtModel.needs_action == needs_action)
    if created_after is not None:
        query = query.filter(ThoughtModel.created_at >= created_after)
    if created_before is not None:
        query = query.filter(ThoughtModel.created_at <= created_before)
    if offset:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    return query.all()


@app.get("/thoughts/resurface", response_model=List[Thought], dependencies=[Depends(require_auth)])
def resurface_thoughts(limit: int = Query(default=5, ge=1, le=50), db: Session = Depends(get_db)):
    candidate_limit = min(max(limit * 20, 100), 1000)
    candidates = (
        db.query(ThoughtModel)
        .order_by(ThoughtModel.last_seen_at.asc().nullsfirst(), ThoughtModel.created_at.asc())
        .limit(candidate_limit)
        .all()
    )
    if not candidates:
        return []

    candidate_ids = [thought.id for thought in candidates]
    linked_rows = db.query(LinkModel.source_id, LinkModel.target_id).filter(
        (LinkModel.source_id.in_(candidate_ids)) | (LinkModel.target_id.in_(candidate_ids))
    )
    linked_thought_ids = {thought_id for row in linked_rows for thought_id in row if thought_id in candidate_ids}

    def sortable_timestamp(value: Optional[datetime]) -> datetime:
        if value is None:
            return datetime.min.replace(tzinfo=timezone.utc)
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    def resurface_key(thought: ThoughtModel):
        extra_weight = 0
        if thought.id not in linked_thought_ids:
            extra_weight += 1
        if not thought.title:
            extra_weight += 1
        if thought.needs_action:
            extra_weight += 1
        seen_at = sortable_timestamp(thought.last_seen_at)
        created_at = sortable_timestamp(thought.created_at)
        return (seen_at, -extra_weight, created_at)

    return sorted(candidates, key=resurface_key)[:limit]


@app.post("/thoughts/{thought_id}/seen", response_model=Thought, dependencies=[Depends(require_auth)])
def mark_thought_seen(thought_id: int, db: Session = Depends(get_db)):
    db_thought = db.query(ThoughtModel).filter(ThoughtModel.id == thought_id).first()
    if not db_thought:
        raise HTTPException(status_code=404, detail="Thought not found")
    db_thought.last_seen_at = utc_now()
    db.commit()
    db.refresh(db_thought)
    return db_thought


@app.put("/thoughts/{thought_id}", response_model=Thought, dependencies=[Depends(require_auth)])
def update_thought(thought_id: int, thought_update: ThoughtUpdate, db: Session = Depends(get_db)):
    db_thought = db.query(ThoughtModel).filter(ThoughtModel.id == thought_id).first()
    if not db_thought:
        raise HTTPException(status_code=404, detail="Thought not found")

    update_data = thought_update.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_thought, key, value)

    db.flush()
    queue_thought(db_thought, db)
    db.commit()
    db.refresh(db_thought)
    return db_thought


@app.delete("/thoughts/{thought_id}", dependencies=[Depends(require_auth)])
def delete_thought(thought_id: int, db: Session = Depends(get_db)):
    db_thought = db.query(ThoughtModel).filter(ThoughtModel.id == thought_id).first()
    if not db_thought:
        raise HTTPException(status_code=404, detail="Thought not found")

    db.query(LinkModel).filter(
        (LinkModel.source_id == thought_id) | (LinkModel.target_id == thought_id)
    ).delete()

    invalidate_processing(thought_id, db)
    db.delete(db_thought)
    db.commit()
    return {"message": "Thought deleted successfully"}


@app.post("/links/", response_model=Link, dependencies=[Depends(require_auth)])
def create_link(link: LinkBase, db: Session = Depends(get_db)):
    if link.source_id == link.target_id:
        raise HTTPException(status_code=400, detail="Cannot link a thought to itself")

    thoughts = db.query(ThoughtModel.id).filter(ThoughtModel.id.in_([link.source_id, link.target_id])).all()
    if {thought.id for thought in thoughts} != {link.source_id, link.target_id}:
        raise HTTPException(status_code=404, detail="Thought not found")

    existing_link = db.query(LinkModel).filter(
        or_(
            (LinkModel.source_id == link.source_id) & (LinkModel.target_id == link.target_id),
            (LinkModel.source_id == link.target_id) & (LinkModel.target_id == link.source_id),
        )
    ).first()
    if existing_link:
        return existing_link

    db_link = LinkModel(**link.model_dump())
    db.add(db_link)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_link = db.query(LinkModel).filter(
            (LinkModel.source_id == link.source_id) & (LinkModel.target_id == link.target_id)
        ).first()
        if existing_link:
            return existing_link
        raise
    db.refresh(db_link)
    return db_link


@app.get("/links/", response_model=List[Link], dependencies=[Depends(require_auth)])
def read_links(db: Session = Depends(get_db)):
    return db.query(LinkModel).all()


@app.delete("/links/{link_id}", dependencies=[Depends(require_auth)])
def delete_link(link_id: int, db: Session = Depends(get_db)):
    db_link = db.query(LinkModel).filter(LinkModel.id == link_id).first()
    if not db_link:
        raise HTTPException(status_code=404, detail="Link not found")
    db.delete(db_link)
    db.commit()
    return {"message": "Link deleted successfully"}


@app.post("/drawings/", response_model=Drawing, dependencies=[Depends(require_auth)])
def create_drawing(drawing: DrawingBase, db: Session = Depends(get_db)):
    db_drawing = DrawingModel(**drawing.model_dump())
    db.add(db_drawing)
    db.commit()
    db.refresh(db_drawing)
    return db_drawing


@app.get("/drawings/", response_model=List[Drawing], dependencies=[Depends(require_auth)])
def read_drawings(db: Session = Depends(get_db)):
    return db.query(DrawingModel).all()


@app.put("/drawings/{drawing_id}", response_model=Drawing, dependencies=[Depends(require_auth)])
def update_drawing(drawing_id: int, drawing_update: DrawingUpdate, db: Session = Depends(get_db)):
    db_drawing = db.query(DrawingModel).filter(DrawingModel.id == drawing_id).first()
    if not db_drawing:
        raise HTTPException(status_code=404, detail="Drawing not found")

    update_data = drawing_update.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_drawing, key, value)

    db.commit()
    db.refresh(db_drawing)
    return db_drawing


@app.delete("/drawings/{drawing_id}", dependencies=[Depends(require_auth)])
def delete_drawing(drawing_id: int, db: Session = Depends(get_db)):
    db_drawing = db.query(DrawingModel).filter(DrawingModel.id == drawing_id).first()
    if not db_drawing:
        raise HTTPException(status_code=404, detail="Drawing not found")
    db.delete(db_drawing)
    db.commit()
    return {"message": "Drawing deleted successfully"}


class CaptureFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=10000)
    title: Optional[str] = Field(default=None, max_length=200)
    needs_action: bool = False
    x_pos: Optional[float] = Field(default=None, allow_inf_nan=False)
    y_pos: Optional[float] = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def position_requires_both_coordinates(self):
        if (self.x_pos is None) != (self.y_pos is None):
            raise ValueError("Position requires both x_pos and y_pos")
        return self

    def writable_values(self):
        values = self.model_dump()
        if self.x_pos is None:
            values.pop("x_pos")
            values.pop("y_pos")
        return values

    @field_validator("content")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be empty")
        return value


class SyncOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID
    server_id: uuid.UUID
    kind: Literal["create", "update", "delete"]
    thought_id: Optional[int] = Field(default=None, gt=0)
    base_revision: Optional[str] = Field(default=None, min_length=64, max_length=64)
    fields: Optional[CaptureFields] = None


def begin_sync(db: Session):
    # Serialize comparison, mutation and receipt with legacy SQLite writers too.
    if db.bind.dialect.name != "sqlite":
        raise HTTPException(status_code=503, detail="Native sync currently requires SQLite")
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    identity = db.get(SyncIdentityModel, 1)
    if identity is None:
        identity = SyncIdentityModel(id=1, value=str(uuid.uuid4()))
        db.add(identity)
        db.flush()
    return identity.value


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sync_thought(thought: ThoughtModel, db: Session) -> dict:
    data = Thought.model_validate(thought).model_dump(mode="json")
    links = [
        [link.id, link.source_id, link.target_id]
        for link in db.query(LinkModel).filter(
            (LinkModel.source_id == thought.id) | (LinkModel.target_id == thought.id)
        ).order_by(LinkModel.id).all()
    ]
    data["revision"] = hashlib.sha256(canonical_json([data, links]).encode()).hexdigest()
    return data


@app.get("/sync/snapshot", dependencies=[Depends(require_auth)])
def sync_snapshot(db: Session = Depends(get_db)):
    server_id = begin_sync(db)
    result = {
        "protocol": 1,
        "capabilities": ["thought_positions"] + (
            ["thought_proposals", "action_proposals", "issue_plans"] if processing_enabled() else []),
        "server_id": server_id,
        "thoughts": [sync_thought(thought, db) for thought in db.query(ThoughtModel).all()],
        "links": [Link.model_validate(link).model_dump() for link in db.query(LinkModel).all()],
        "drawings": [
            Drawing.model_validate(drawing).model_dump(mode="json")
            for drawing in db.query(DrawingModel).all()
        ],
    }
    db.commit()
    return result


@app.post("/sync/operations", dependencies=[Depends(require_auth)])
def sync_operation(operation: SyncOperation, db: Session = Depends(get_db)):
    server_id = begin_sync(db)
    if str(operation.server_id) != server_id:
        raise HTTPException(status_code=409, detail={"code": "server_changed"})
    normalized = operation.model_dump(mode="json")
    if operation.fields is not None:
        # Preserve hashes of v1 receipts: newly optional coordinates must not
        # appear as null defaults when replaying an older client's operation.
        normalized["fields"] = operation.fields.writable_values()
    request_hash = hashlib.sha256(canonical_json(normalized).encode()).hexdigest()
    receipt = db.get(SyncReceiptModel, str(operation.operation_id))
    if receipt is not None:
        if receipt.request_hash != request_hash:
            raise HTTPException(status_code=409, detail={"code": "operation_id_reused"})
        result = json.loads(receipt.response)
        db.commit()
        return result

    if operation.kind == "create":
        if operation.thought_id is not None or operation.base_revision is not None or operation.fields is None:
            raise HTTPException(status_code=422, detail="Create requires fields and no thought_id/base_revision")
        thought = ThoughtModel(**operation.fields.writable_values())
        db.add(thought)
        db.flush()
        queue_thought(thought, db, new=True)
        result = {"thought": sync_thought(thought, db)}
    else:
        if operation.thought_id is None or operation.base_revision is None:
            raise HTTPException(status_code=422, detail="Update/delete requires thought_id and base_revision")
        if (operation.kind == "update") != (operation.fields is not None):
            raise HTTPException(status_code=422, detail="Only update requires fields")
        thought = db.get(ThoughtModel, operation.thought_id)
        remote = sync_thought(thought, db) if thought is not None else None
        if remote is None or remote["revision"] != operation.base_revision:
            raise HTTPException(status_code=409, detail={"code": "conflict", "remote": remote})
        if operation.kind == "delete":
            db.query(LinkModel).filter(
                (LinkModel.source_id == thought.id) | (LinkModel.target_id == thought.id)
            ).delete()
            invalidate_processing(thought.id, db)
            db.delete(thought)
            db.flush()
            queue_thought(thought, db)
            result = {"thought": None}
        else:
            values = operation.fields.writable_values()
            if thought.is_locked and "x_pos" in values:
                raise HTTPException(status_code=423, detail="Thought position is locked")
            for key, value in values.items():
                setattr(thought, key, value)
            db.flush()
            result = {"thought": sync_thought(thought, db)}
    db.add(SyncReceiptModel(
        operation_id=str(operation.operation_id),
        request_hash=request_hash,
        response=canonical_json(result),
    ))
    db.commit()
    return result


def processing_enabled() -> bool:
    return os.getenv("MINDVOID_PROCESSING_ENABLED", "0") == "1"


def require_processing_actions():
    if not processing_enabled() or not is_auth_required():
        raise HTTPException(503, detail="External actions require enabled processing and server authentication")


def processing_revision(thought: ThoughtModel) -> str:
    data = Thought.model_validate(thought).model_dump(mode="json")
    # Spatial movement and resurfacing do not alter the task being considered.
    fields = {key: data[key] for key in ("id", "created_at", "title", "content", "needs_action")}
    return hashlib.sha256(canonical_json(fields).encode()).hexdigest()


def invalidate_processing(thought_id: int, db: Session, current_revision: Optional[str] = None):
    query = db.query(ProcessingJobModel).filter(
        ProcessingJobModel.thought_id == thought_id,
        ProcessingJobModel.status.in_(["queued", "classifying", "proposed", "approved", "preparing", "failed"]),
    )
    if current_revision is not None:
        query = query.filter(ProcessingJobModel.source_revision != current_revision)
    query.update({"status": "stale", "lease_token": None, "lease_until": None}, synchronize_session=False)
    notices = db.query(ScheduledNoticeModel).filter(
        ScheduledNoticeModel.thought_id == thought_id, ScheduledNoticeModel.status == "queued")
    if current_revision is not None:
        notices = notices.filter(ScheduledNoticeModel.source_revision != current_revision)
    notices.update({"status": "stale"}, synchronize_session=False)


def queue_thought(thought: ThoughtModel, db: Session, *, new: bool = False):
    revision = processing_revision(thought)
    existing = db.query(ProcessingJobModel).filter(ProcessingJobModel.thought_id == thought.id).first()
    invalidate_processing(thought.id, db, revision)
    if not processing_enabled() or (not new and existing is None):
        return
    if db.query(ProcessingJobModel).filter_by(thought_id=thought.id, source_revision=revision).first() is None:
        db.add(ProcessingJobModel(thought_id=thought.id, source_revision=revision))


def current_processing_thought(job: ProcessingJobModel, db: Session):
    thought = db.get(ThoughtModel, job.thought_id)
    if thought is None or processing_revision(thought) != job.source_revision:
        return None
    return thought


def proposal_view(job: ProcessingJobModel, db: Session):
    from action_proposals import public_action
    thought = current_processing_thought(job, db)
    notice = db.get(ScheduledNoticeModel, job.id)
    return {
        "id": job.id, "thought_id": job.thought_id, "source_revision": job.source_revision,
        "status": job.status, "proposal_hash": job.proposal_hash,
        "proposal": json.loads(job.proposal) if job.proposal else None,
        "task": family_task_payload(json.loads(job.proposal)) if job.proposal else None,
        "action": public_action(json.loads(job.proposal)) if job.proposal else None,
        "source": {
            "title": thought.title, "content": thought.content, "needs_action": thought.needs_action,
            "created_at": Thought.model_validate(thought).model_dump(mode="json")["created_at"],
        } if thought else None,
        "error": job.error, "external_id": job.external_id,
        "notice_status": notice.status if notice else None,
        "notice_error": notice.error if notice else None,
    }


def family_task_payload(proposal: dict):
    if proposal["kind"] != "family_task":
        return None
    return {
        "title": proposal["title"], "description": proposal["description"],
        "type": "FAMILY", "priority": "MEDIUM", "dueDate": proposal["due_at"],
        "isRepeating": False,
    }


class ProposalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_revision: str = Field(min_length=64, max_length=64)
    proposal_hash: str = Field(min_length=64, max_length=64)
    kind: Optional[str] = Field(default=None, min_length=3, max_length=40)


@app.get("/processing/proposals", dependencies=[Depends(require_auth)])
def list_proposals(db: Session = Depends(get_db)):
    jobs = db.query(ProcessingJobModel).filter(
        ProcessingJobModel.status.notin_(["stale", "dismissed", "none"])
    ).order_by(ProcessingJobModel.created_at.desc()).limit(100).all()
    return {"proposals": [proposal_view(job, db) for job in jobs], "enabled": processing_enabled()}


@app.get("/processing/status", dependencies=[Depends(require_auth)])
def processing_status(db: Session = Depends(get_db)):
    from database_backup import backup_health
    health = db.get(WorkerHealthModel, 1)
    recent = health is not None and health.last_seen_at >= utc_now().replace(tzinfo=None) - timedelta(minutes=10)
    result = {"worker": {"status": health.status if health else "missing", "recent": recent,
                       "error": health.error if health else "Processing worker has not reported a heartbeat"},
            "backup": backup_health(os.getenv("MINDVOID_BACKUP_STATUS_FILE"))}
    if os.getenv("MINDVOID_SEPARATE_NOTICES") == "1":
        notices = db.get(WorkerHealthModel, 2)
        result["notices"] = {
            "status": notices.status if notices else "missing",
            "recent": notices is not None and notices.last_seen_at >= utc_now().replace(tzinfo=None) - timedelta(minutes=2),
            "error": notices.error if notices else "Scheduled notice worker has not reported a heartbeat"}
    return result


def decide_proposal(job_id: str, decision: ProposalDecision, db: Session, approve: bool):
    if not processing_enabled() or not is_auth_required():
        raise HTTPException(status_code=503, detail="Proposal decisions require enabled processing and server authentication")
    begin_sync(db)
    job = db.get(ProcessingJobModel, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    if (job.source_revision != decision.source_revision or job.proposal_hash != decision.proposal_hash
            or current_processing_thought(job, db) is None):
        raise HTTPException(status_code=409, detail="Thought or proposal changed; refresh before deciding")
    proposal = json.loads(job.proposal) if job.proposal else None
    if approve and proposal is not None:
        kind = proposal["kind"]
        if decision.kind != kind and (kind != "family_task" or decision.kind is not None):
            raise HTTPException(409, detail="Update the review client to acknowledge this action kind before approving")
    if proposal and proposal.get("destination"):
        from action_proposals import configuration, destination, ProposalInvalid
        try:
            if proposal["destination"] != destination(proposal, configuration()):
                raise HTTPException(409, detail="Action destination changed; a new approval is required")
        except (ProposalInvalid, OSError, ValueError, KeyError) as error:
            raise HTTPException(503, detail="Action configuration needs attention") from error
    desired = "approved" if approve else "dismissed"
    if job.status == desired or (approve and job.status in ("preparing", "sending", "done", "uncertain")):
        result = proposal_view(job, db)
        db.commit()
        return result
    if job.status != "proposed":
        raise HTTPException(status_code=409, detail="Proposal is no longer awaiting approval")
    job.status = desired
    if approve:
        job.approved_at = utc_now().replace(tzinfo=None)
        job.available_at = job.approved_at
    result = proposal_view(job, db)
    db.commit()
    return result


@app.post("/processing/proposals/{job_id}/approve", dependencies=[Depends(require_auth)])
def approve_proposal(job_id: str, decision: ProposalDecision, db: Session = Depends(get_db)):
    return decide_proposal(job_id, decision, db, True)


@app.post("/processing/proposals/{job_id}/dismiss", dependencies=[Depends(require_auth)])
def dismiss_proposal(job_id: str, decision: ProposalDecision, db: Session = Depends(get_db)):
    return decide_proposal(job_id, decision, db, False)


class RecoveryDecision(ProposalDecision):
    reference: str = Field(min_length=1, max_length=250)


class RetryDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_revision: str = Field(min_length=64, max_length=64)
    proposal_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)


@app.post("/processing/proposals/{job_id}/retry",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def retry_processing(job_id: str, decision: RetryDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    job = db.get(ProcessingJobModel, job_id)
    if (job is None or job.status != "failed" or job.source_revision != decision.source_revision
            or job.proposal_hash != decision.proposal_hash or current_processing_thought(job, db) is None):
        raise HTTPException(409, detail="Only the exact current failed pre-send job may be retried")
    job.status = "approved" if job.approved_at else "queued"
    job.attempts, job.available_at, job.lease_token, job.lease_until = 0, utc_now().replace(tzinfo=None), None, None
    result = proposal_view(job, db)
    db.commit()
    return result


@app.post("/processing/proposals/{job_id}/retry-notice",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def retry_notice(job_id: str, decision: RetryDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    job, notice = db.get(ProcessingJobModel, job_id), db.get(ScheduledNoticeModel, job_id)
    if (job is None or notice is None or notice.status != "failed" or notice.session_hash is not None
            or job.source_revision != decision.source_revision or job.proposal_hash != decision.proposal_hash
            or current_processing_thought(job, db) is None):
        raise HTTPException(409, detail="Only a current reminder that failed before any send can be retried")
    notice.status, notice.attempts, notice.available_at = "queued", 0, utc_now().replace(tzinfo=None)
    result = proposal_view(job, db)
    db.commit()
    return result


@app.post("/processing/proposals/{job_id}/verify-delivered",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def verify_delivered(job_id: str, decision: RecoveryDecision, db: Session = Depends(get_db)):
    from action_integrations import ActionRouter, IntegrationUnavailable, ApprovalChanged
    from action_proposals import configuration
    job = db.get(ProcessingJobModel, job_id)
    notice = db.get(ScheduledNoticeModel, job_id)
    if (job is None or (job.status != "uncertain" and (notice is None or notice.status != "uncertain"))
            or job.source_revision != decision.source_revision or job.proposal_hash != decision.proposal_hash):
        raise HTTPException(409, detail="Only the exact uncertain action can be reconciled")
    proposal = json.loads(job.proposal)
    if proposal["kind"] == "calendar_event" and decision.reference != job.id:
        raise HTTPException(409, detail="Calendar recovery must use this action's exact UID")
    try:
        matches = ActionRouter(configuration()).verify_delivery(proposal, decision.reference)
    except (IntegrationUnavailable, ApprovalChanged, OSError, ValueError, KeyError) as error:
        raise HTTPException(503, detail="Destination could not be verified; no write or retry occurred") from error
    if not matches:
        raise HTTPException(409, detail="Destination record does not exactly match; no write or retry occurred")
    begin_sync(db)
    db.refresh(job)
    if job.source_revision != decision.source_revision or job.proposal_hash != decision.proposal_hash:
        raise HTTPException(409, detail="Action changed during verification")
    if notice is not None:
        notice.status, notice.external_id, notice.error = "done", decision.reference, None
    else:
        job.status, job.external_id, job.error = "done", decision.reference, None
    result = proposal_view(job, db)
    db.commit()
    return result


import issue_plans
