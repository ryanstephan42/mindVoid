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
from action_proposals import family_task_payload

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
    case,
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


class ProcessingFields:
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


class ProcessingJobModel(ProcessingFields, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (UniqueConstraint("thought_id", "source_revision"),)


class ProcessingActionModel(ProcessingFields, Base):
    __tablename__ = "processing_actions"
    __table_args__ = (UniqueConstraint("parent_id", "ordinal"),)
    parent_id = Column(String(36), nullable=False, index=True)
    ordinal = Column(Integer, nullable=False)


class ProcessingSourceModel(Base):
    __tablename__ = "processing_sources"
    job_id = Column(String(36), primary_key=True)
    source = Column(Text, nullable=False)


class DuplicateReviewModel(Base):
    __tablename__ = "duplicate_reviews"
    job_id = Column(String(36), primary_key=True)
    evidence = Column(Text, nullable=False)
    evidence_hash = Column(String(64), nullable=False)
    override_hash = Column(String(64), nullable=True)
    decision = Column(String(20), nullable=True)


class DuplicateDecisionAuditModel(Base):
    __tablename__ = "duplicate_decision_audit"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    job_id = Column(String(36), nullable=False, index=True)
    source_revision = Column(String(64), nullable=False)
    proposal_hash = Column(String(64), nullable=False)
    evidence_hash = Column(String(64), nullable=False)
    evidence = Column(Text, nullable=False)
    decision = Column(String(20), nullable=False)
    created_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))


class AutoApprovalSelectionModel(Base):
    __tablename__ = "auto_approval_selections"
    id = Column(Integer, primary_key=True)
    kinds = Column(Text, nullable=False)


def processing_job(db, identifier):
    return db.get(ProcessingActionModel, identifier) or db.get(ProcessingJobModel, identifier)


def processing_records(db):
    return db.query(ProcessingJobModel).all() + db.query(ProcessingActionModel).all()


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


class ProcessingReviewHistoryModel(Base):
    __tablename__ = "processing_review_history"
    id = Column(String(36), primary_key=True)
    thought_id = Column(Integer, nullable=False, index=True)
    source_revision = Column(String(64), nullable=False)
    record = Column(Text, nullable=False)
    archived_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))


class AutoApprovalPolicyModel(Base):
    __tablename__ = "auto_approval_policy"
    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    revision = Column(Integer, nullable=False, default=0)
    configuration_hash = Column(String(64), nullable=True)


class ProcessingInterpretationModel(Base):
    __tablename__ = "processing_interpretations"
    job_id = Column(String(36), primary_key=True)
    forced = Column(Boolean, nullable=False, default=False)


class ProcessingRecoveryArchiveModel(Base):
    __tablename__ = "processing_recovery_archives"
    job_id = Column(String(36), primary_key=True)
    source_revision = Column(String(64), nullable=False)
    proposal_hash = Column(String(64), nullable=False)
    archived_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))


class AutoApprovalEnrollmentModel(Base):
    __tablename__ = "auto_approval_enrollments"
    job_id = Column(String(36), primary_key=True)
    policy_revision = Column(Integer, nullable=False)


class ActionApprovalAuditModel(Base):
    __tablename__ = "action_approval_audit"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    job_id = Column(String(36), nullable=False, index=True)
    mode = Column(String(20), nullable=False)
    policy_revision = Column(Integer, nullable=True)
    configuration_hash = Column(String(64), nullable=True)
    source_revision = Column(String(64), nullable=False)
    proposal_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=lambda: utc_now().replace(tzinfo=None))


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
    approval_policy_revision: Optional[int] = Field(default=None, gt=0, strict=True)

    @model_validator(mode="after")
    def policy_only_for_capture(self):
        if self.approval_policy_revision is not None and self.kind != "create":
            raise ValueError("Automatic approval enrollment is only valid for a new capture")
        return self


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
            ["thought_proposals", "action_proposals", "issue_plans", "auto_approval"] if processing_enabled() else []),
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
    if operation.approval_policy_revision is None:
        normalized.pop("approval_policy_revision")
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
        queue_thought(thought, db, new=True, approval_policy_revision=operation.approval_policy_revision)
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
    for model in (ProcessingJobModel, ProcessingActionModel):
        query = db.query(model).filter(
            model.thought_id == thought_id,
            model.status.in_(["queued", "classifying", "proposed", "held", "approved", "preparing", "failed", "needs_details"]),
        )
        if current_revision is not None:
            query = query.filter(model.source_revision != current_revision)
        query.update({"status": "stale", "lease_token": None, "lease_until": None}, synchronize_session=False)
    notices = db.query(ScheduledNoticeModel).filter(
        ScheduledNoticeModel.thought_id == thought_id, ScheduledNoticeModel.status == "queued")
    if current_revision is not None:
        notices = notices.filter(ScheduledNoticeModel.source_revision != current_revision)
    notices.update({"status": "stale"}, synchronize_session=False)


def queue_thought(thought: ThoughtModel, db: Session, *, new: bool = False,
                 approval_policy_revision: Optional[int] = None):
    revision = processing_revision(thought)
    existing = db.query(ProcessingJobModel).filter(ProcessingJobModel.thought_id == thought.id).first()
    invalidate_processing(thought.id, db, revision)
    if not processing_enabled() or (not new and existing is None):
        return
    if db.query(ProcessingJobModel).filter_by(thought_id=thought.id, source_revision=revision).first() is None:
        job = ProcessingJobModel(thought_id=thought.id, source_revision=revision)
        db.add(job)
        db.flush()
        db.add(ProcessingSourceModel(job_id=job.id, source=canonical_json(
            Thought.model_validate(thought).model_dump(mode="json"))))
        if new and approval_policy_revision is not None:
            policy = auto_approval_status(db)
            if policy["effective"] and policy["revision"] == approval_policy_revision:
                db.flush()
                db.add(AutoApprovalEnrollmentModel(job_id=job.id, policy_revision=approval_policy_revision))


def current_processing_thought(job: ProcessingJobModel, db: Session):
    thought = db.get(ThoughtModel, job.thought_id)
    if thought is None or processing_revision(thought) != job.source_revision:
        return None
    return thought


def proposal_view(job: ProcessingJobModel, db: Session):
    from action_proposals import public_action
    thought = current_processing_thought(job, db)
    notice = db.get(ScheduledNoticeModel, job.id)
    approval = latest_approval(job, db)
    parent_id = job.parent_id if isinstance(job, ProcessingActionModel) else job.id
    captured = db.get(ProcessingSourceModel, parent_id)
    duplicate = db.get(DuplicateReviewModel, job.id)
    from action_proposals import receipt_link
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
        "approval_mode": approval.mode if approval else None,
        "completed": processing_action_completed(job, db),
        "forced": bool((mode := db.get(ProcessingInterpretationModel, job.id)) and mode.forced),
        "parent_id": parent_id, "historical_source": json.loads(captured.source) if captured else None,
        "duplicate": ({"evidence": json.loads(duplicate.evidence), "hash": duplicate.evidence_hash,
                       "decision": duplicate.decision} if duplicate else None),
        "receipt_link": receipt_link(json.loads(job.proposal), job.external_id) if job.proposal else None,
        "notice_external_id": notice.external_id if notice else None,
    }


def processing_action_completed(job: ProcessingJobModel, db: Session):
    if (job.status != "done" or not job.external_id or not job.proposal
            or current_processing_thought(job, db) is None):
        return False
    kind = json.loads(job.proposal)["kind"]
    if kind not in AUTO_APPROVAL_KINDS:
        return False
    if kind == "reminder":
        notice = db.get(ScheduledNoticeModel, job.id)
        return notice is not None and notice.status == "done" and bool(notice.external_id)
    return True


def thought_completed(thought: ThoughtModel, db: Session):
    for record in processing_records(db):
        if record.thought_id != thought.id or record.status != "uncertain":
            continue
        parent = record.parent_id if isinstance(record, ProcessingActionModel) else record.id
        captured = db.get(ProcessingSourceModel, parent)
        if captured is None or datetime.fromisoformat(json.loads(captured.source)["created_at"]).replace(
                tzinfo=None) == thought.created_at:
            return False
    jobs = [job for job in processing_records(db) if job.thought_id == thought.id
            and job.source_revision == processing_revision(thought) and job.status != "expanded"]
    return bool(jobs) and all(processing_action_completed(job, db) for job in jobs)


class ProposalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_revision: str = Field(min_length=64, max_length=64)
    proposal_hash: str = Field(min_length=64, max_length=64)
    kind: Optional[str] = Field(default=None, min_length=3, max_length=40)
    list_type: Optional[str] = Field(default=None, min_length=3, max_length=40)
    duplicate_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)
    duplicate_decision: Optional[str] = Field(default=None, pattern="^(create_anyway|keep_existing|deny)$")


@app.get("/processing/proposals", dependencies=[Depends(require_auth)])
def list_proposals(db: Session = Depends(get_db)):
    jobs = sorted([job for job in processing_records(db) if job.status != "expanded"],
                  key=lambda job: job.created_at, reverse=True)
    records = [proposal_view(job, db) for job in jobs]
    for archived_review in db.query(ProcessingReviewHistoryModel).all():
        archived_record = json.loads(archived_review.record).get("view")
        if archived_record:
            archived_record["historical_source"] = archived_record.get("historical_source") or archived_record["source"]
            archived_record["source"] = None
            records.append(archived_record)
    current = [record for record in records if record["source"] is not None]
    archived = {row.job_id for row in db.query(ProcessingRecoveryArchiveModel.job_id).all()}
    history = [record for record in records if record["source"] is None
               and record["status"] in ("done", "uncertain", "dismissed", "kept", "stale")
               and record["id"] not in archived]
    states = []
    for thought in db.query(ThoughtModel).all():
        revision = processing_revision(thought)
        siblings = [job for job in jobs if job.thought_id == thought.id and job.source_revision == revision]
        statuses = {job.status for job in siblings}
        status = next((value for value in ("uncertain", "held", "failed", "needs_details", "proposed",
                      "sending", "preparing", "approved", "classifying", "queued", "done", "kept",
                      "dismissed", "none", "stale") if value in statuses), "unconsidered")
        job = next((job for job in siblings if job.status == status), None)
        states.append({
            "thought_id": thought.id, "source_revision": revision,
            "source": {"title": thought.title, "content": thought.content,
                       "needs_action": thought.needs_action,
                       "created_at": Thought.model_validate(thought).model_dump(mode="json")["created_at"]},
            "job_id": job.id if job else None, "status": status, "action_count": len(siblings),
            "receipt_count": sum(record["action"] is not None and record["thought_id"] == thought.id and
                (record["source"] is not None or (
                    record.get("historical_source") is not None and datetime.fromisoformat(
                        record["historical_source"]["created_at"]).replace(tzinfo=None) == thought.created_at))
                for record in records),
            "completed": thought_completed(thought, db),
        })
    return {"proposals": current + history, "enabled": processing_enabled(),
            "thought_states": states, "capabilities": ["reconsider", "thought_actions", "multi_actions", "duplicates"],
            "auto_approval": auto_approval_status(db)}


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
    job = processing_job(db, job_id)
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
        if (kind == "family_task" and proposal.get("details")
                and decision.list_type != proposal["details"]["list_type"]):
            raise HTTPException(409, detail="Review and acknowledge the exact named task list before approving")
    if proposal and proposal.get("destination"):
        from action_proposals import configuration, destination, ProposalInvalid
        try:
            if proposal["destination"] != destination(proposal, configuration()):
                raise HTTPException(409, detail="Action destination changed; a new approval is required")
        except (ProposalInvalid, OSError, ValueError, KeyError) as error:
            raise HTTPException(503, detail="Action configuration needs attention") from error
    gate = db.get(DuplicateReviewModel, job.id)
    if job.status != "held" and (decision.duplicate_hash is not None or decision.duplicate_decision is not None):
        terminal = ("approved", "preparing", "sending", "done", "uncertain") if approve else (
            ("kept",) if decision.duplicate_decision == "keep_existing" else ("dismissed",))
        if (gate is not None and decision.duplicate_hash == gate.evidence_hash
                and decision.duplicate_decision == gate.decision
                and gate.decision == ("create_anyway" if approve else decision.duplicate_decision)
                and job.status in terminal):
            result = proposal_view(job, db)
            db.commit()
            return result
        raise HTTPException(409, detail="Duplicate decision is only valid for a held action")
    if job.status == "held":
        if (gate is None or decision.duplicate_hash != gate.evidence_hash
                or decision.duplicate_decision != ("create_anyway" if approve else decision.duplicate_decision)
                or (not approve and decision.duplicate_decision not in ("deny", "keep_existing"))):
            raise HTTPException(409, detail="Review the exact duplicate evidence and make an explicit decision")
        if approve and json.loads(gate.evidence).get("error"):
            raise HTTPException(409, detail="Duplicate check failed; refresh the check before creating")
        if decision.duplicate_decision == "keep_existing" and not json.loads(gate.evidence)["candidates"]:
            raise HTTPException(409, detail="No existing candidate was identified; refresh or deny this action")
        gate.decision = decision.duplicate_decision
        gate.override_hash = gate.evidence_hash if approve else None
        db.add(DuplicateDecisionAuditModel(job_id=job.id, source_revision=job.source_revision,
            proposal_hash=job.proposal_hash, evidence_hash=gate.evidence_hash,
            evidence=gate.evidence, decision=decision.duplicate_decision))
    desired = "approved" if approve else ("kept" if decision.duplicate_decision == "keep_existing" else "dismissed")
    if job.status == desired or (approve and job.status in ("preparing", "sending", "done", "uncertain")):
        result = proposal_view(job, db)
        db.commit()
        return result
    if job.status not in ("proposed", "held"):
        raise HTTPException(status_code=409, detail="Proposal is no longer awaiting approval")
    job.status = desired
    job.error = None
    if approve:
        job.approved_at = utc_now().replace(tzinfo=None)
        job.available_at = job.approved_at
        db.add(ActionApprovalAuditModel(job_id=job.id, mode="manual", source_revision=job.source_revision,
                                        proposal_hash=job.proposal_hash))
    else:
        db.add(ActionApprovalAuditModel(job_id=job.id, mode="denied", source_revision=job.source_revision,
                                        proposal_hash=job.proposal_hash))
    db.flush()
    result = proposal_view(job, db)
    db.commit()
    return result


@app.post("/processing/proposals/{job_id}/approve", dependencies=[Depends(require_auth)])
def approve_proposal(job_id: str, decision: ProposalDecision, db: Session = Depends(get_db)):
    return decide_proposal(job_id, decision, db, True)


@app.post("/processing/proposals/{job_id}/dismiss", dependencies=[Depends(require_auth)])
def dismiss_proposal(job_id: str, decision: ProposalDecision, db: Session = Depends(get_db)):
    return decide_proposal(job_id, decision, db, False)


@app.post("/processing/proposals/{job_id}/archive", dependencies=[Depends(require_auth)])
def archive_recovery(job_id: str, decision: ProposalDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    job = processing_job(db, job_id)
    if (job is None or job.status != "uncertain" or current_processing_thought(job, db) is not None
            or job.source_revision != decision.source_revision or job.proposal_hash != decision.proposal_hash):
        raise HTTPException(409, detail="Only the exact orphaned uncertain recovery record may be hidden")
    if db.get(ProcessingRecoveryArchiveModel, job_id) is None:
        db.add(ProcessingRecoveryArchiveModel(job_id=job_id, source_revision=job.source_revision,
                                            proposal_hash=job.proposal_hash))
    db.commit()
    return {"id": job_id, "archived": True, "status": job.status}


class RecoveryDecision(ProposalDecision):
    reference: str = Field(min_length=1, max_length=250)


class RetryDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_revision: str = Field(min_length=64, max_length=64)
    proposal_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)


@app.post("/processing/proposals/{job_id}/reconsider",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def reconsider_processing(job_id: str, decision: RetryDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    job = db.get(ProcessingJobModel, job_id)
    if (job is None or job.status not in ("none", "dismissed") or job.approved_at is not None
            or job.external_id is not None or job.source_revision != decision.source_revision
            or job.proposal_hash != decision.proposal_hash or current_processing_thought(job, db) is None):
        raise HTTPException(409, detail="Only the exact current unapproved consideration may be reconsidered")
    replacement = replace_consideration(job, db)
    result = proposal_view(replacement, db)
    db.commit()
    return result


def replace_consideration(job: ProcessingJobModel, db: Session):
    if isinstance(job, ProcessingActionModel) or job.status == "expanded":
        raise HTTPException(409, detail="Edit the complete thought for new interpretation; sibling outcomes are retained")
    record = {column.name: getattr(job, column.name) for column in ProcessingJobModel.__table__.columns}
    record = {key: value.isoformat() if isinstance(value, datetime) else value for key, value in record.items()}
    mode = db.get(ProcessingInterpretationModel, job.id)
    record["forced"] = bool(mode and mode.forced)
    record["view"] = proposal_view(job, db)
    if mode is not None:
        db.delete(mode)
    db.add(ProcessingReviewHistoryModel(id=job.id, thought_id=job.thought_id,
                                       source_revision=job.source_revision, record=canonical_json(record)))
    replacement = ProcessingJobModel(thought_id=job.thought_id, source_revision=job.source_revision,
                                     created_at=job.created_at)
    db.delete(job)
    db.flush()
    db.add(replacement)
    db.flush()
    return replacement


class ThoughtActionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_revision: str = Field(min_length=64, max_length=64)


@app.post("/processing/thoughts/{thought_id}/force",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def force_thought_action(thought_id: int, decision: ThoughtActionDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    thought = db.get(ThoughtModel, thought_id)
    if thought is None or processing_revision(thought) != decision.source_revision:
        raise HTTPException(409, detail="Thought changed; force only the exact current thought")
    job = db.query(ProcessingJobModel).filter_by(
        thought_id=thought_id, source_revision=decision.source_revision).first()
    if job is not None:
        if (job.status not in ("queued", "classifying", "proposed", "none", "needs_details", "dismissed", "failed", "stale")
                or job.approved_at is not None or job.external_id is not None):
            raise HTTPException(409, detail="Approved, delivered or uncertain actions cannot be forced or replayed")
        job = replace_consideration(job, db)
    else:
        job = ProcessingJobModel(thought_id=thought_id, source_revision=decision.source_revision)
        db.add(job)
        db.flush()
    db.add(ProcessingInterpretationModel(job_id=job.id, forced=True))
    db.flush()
    result = proposal_view(job, db)
    db.commit()
    return result


class CompletedThoughtSelection(ThoughtActionDecision):
    thought_id: int = Field(gt=0, strict=True)
    base_revision: str = Field(min_length=64, max_length=64)


class CompletedThoughtCleanup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: uuid.UUID
    server_id: uuid.UUID
    selections: list[CompletedThoughtSelection] = Field(min_length=1)


@app.post("/processing/completed/cleanup", dependencies=[Depends(require_auth)])
def cleanup_completed_thoughts(request: CompletedThoughtCleanup, db: Session = Depends(get_db)):
    identity = begin_sync(db)
    if str(request.server_id) != identity:
        raise HTTPException(409, detail={"code": "server_changed"})
    normalized = {"kind": "completed_cleanup", **request.model_dump(mode="json")}
    request_hash = hashlib.sha256(canonical_json(normalized).encode()).hexdigest()
    receipt = db.get(SyncReceiptModel, str(request.operation_id))
    if receipt is not None:
        if receipt.request_hash != request_hash:
            raise HTTPException(409, detail={"code": "operation_id_reused"})
        result = json.loads(receipt.response)
        db.commit()
        return result
    if len({entry.thought_id for entry in request.selections}) != len(request.selections):
        raise HTTPException(422, detail="Completed selection contains duplicate thoughts")
    selected = []
    for entry in request.selections:
        thought = db.get(ThoughtModel, entry.thought_id)
        if (thought is None or processing_revision(thought) != entry.source_revision
                or sync_thought(thought, db)["revision"] != entry.base_revision
                or not thought_completed(thought, db)):
            raise HTTPException(409, detail={"code": "cleanup_changed",
                                           "message": "Completed thoughts changed; nothing was removed"})
        selected.append(thought)
    for thought in selected:
        db.query(LinkModel).filter(
            (LinkModel.source_id == thought.id) | (LinkModel.target_id == thought.id)).delete()
        invalidate_processing(thought.id, db)
        db.delete(thought)
    db.flush()
    result = {"deleted_ids": [entry.thought_id for entry in request.selections]}
    db.add(SyncReceiptModel(operation_id=str(request.operation_id), request_hash=request_hash,
                            response=canonical_json(result)))
    db.commit()
    return result


AUTO_APPROVAL_KINDS = {"family_task", "grocery_item", "calendar_event", "budget_entry", "github_issue", "reminder"}


def auto_approval_status(db: Session):
    from action_proposals import configuration
    policy = db.get(AutoApprovalPolicyModel, 1)
    warning, fingerprint, kinds, destinations = None, None, [], []
    try:
        config = configuration()
        public = {"timezone": config.get("timezone")}
        for kind in sorted(AUTO_APPROVAL_KINDS & set(config)):
            settings = config[kind]
            values = {key: settings[key] for key in
                      ("url", "calendar", "currency", "room_id", "user_id", "username") if key in settings}
            for key in ("categories", "repositories", "accounts"):
                if key in settings:
                    values[key] = sorted(settings[key])
            public[kind] = values
            if kind == "family_task" and "default_assignee" in settings:
                from action_proposals import destination
                values["default_assignee"] = destination({"kind": kind}, config)["assignee"]
            if kind == "family_task" and "list_types" in settings:
                from action_proposals import task_list_types
                values["list_types"] = task_list_types(settings)
            kinds.append(kind)
            if kind == "github_issue":
                destinations.append("GitHub issues: " + ", ".join(settings["repositories"]))
            elif kind == "calendar_event":
                destinations.append(f"Nextcloud: {settings['calendar']}, {len(settings['accounts'])} calendars")
            else:
                destinations.append({"family_task": "Family task board", "grocery_item": "Shared Grocery List (no assignee)",
                                     "budget_entry": "Shared USD expense ledger",
                                     "reminder": "Configured Matrix family inbox"}[kind])
                if kind == "family_task" and "default_assignee" in values:
                    destinations[-1] += " - assigned to " + values["default_assignee"]["name"]
                if kind == "family_task" and values.get("list_types"):
                    from action_proposals import TASK_LISTS
                    destinations[-1] += "; named lists: " + ", ".join(TASK_LISTS[key] for key in values["list_types"])
        fingerprint = hashlib.sha256(canonical_json(public).encode()).hexdigest()
    except (OSError, ValueError, KeyError) as error:
        warning = "Action configuration needs attention; automatic approvals are inactive"
    enabled = bool(policy and policy.enabled)
    selection = db.get(AutoApprovalSelectionModel, 1)
    selected = (json.loads(selection.kinds) if selection else
                sorted(set(kinds) & {"family_task", "grocery_item", "calendar_event",
                                             "budget_entry", "github_issue", "reminder"}))
    effective = bool(enabled and fingerprint and kinds and policy.configuration_hash == fingerprint
                     and processing_enabled() and is_auth_required())
    if enabled and not effective and warning is None:
        warning = "Destinations or processing settings changed; review and enable the policy again"
    return {"enabled": enabled, "effective": effective, "revision": policy.revision if policy else 0,
            "configuration_hash": fingerprint, "configured_kinds": kinds,
            "selected_kinds": selected,
            "scope": sorted(AUTO_APPROVAL_KINDS), "destinations": destinations, "warning": warning}


class AutoApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    revision: int = Field(ge=0, strict=True)
    configuration_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)
    selected_kinds: Optional[list[str]] = Field(default=None, max_length=6)


@app.get("/processing/auto-approval", dependencies=[Depends(require_auth)])
def read_auto_approval(db: Session = Depends(get_db)):
    return auto_approval_status(db)


@app.post("/processing/auto-approval",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def set_auto_approval(decision: AutoApprovalDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    status = auto_approval_status(db)
    if decision.revision != status["revision"]:
        raise HTTPException(409, detail="Automatic approval policy changed; refresh before deciding")
    if decision.enabled and (not status["configured_kinds"] or not status["configuration_hash"]
                             or decision.configuration_hash != status["configuration_hash"]):
        raise HTTPException(409, detail="Review the current configured destinations before enabling")
    selected = decision.selected_kinds if decision.selected_kinds is not None else status["selected_kinds"]
    if (len(selected) != len(set(selected)) or not set(selected) <= AUTO_APPROVAL_KINDS
            or (decision.enabled and (not selected or not set(selected) <= set(status["configured_kinds"])))):
        raise HTTPException(422, detail="Select distinct configured action kinds for future automatic approval")
    policy = db.get(AutoApprovalPolicyModel, 1)
    if policy is None:
        policy = AutoApprovalPolicyModel(id=1, revision=0)
        db.add(policy)
    policy.enabled = decision.enabled
    policy.revision += 1
    policy.configuration_hash = status["configuration_hash"] if decision.enabled else None
    selection = db.get(AutoApprovalSelectionModel, 1)
    if selection is None:
        selection = AutoApprovalSelectionModel(id=1)
        db.add(selection)
    selection.kinds = canonical_json(sorted(selected))
    db.flush()
    result = auto_approval_status(db)
    db.commit()
    return result


def latest_approval(job: ProcessingJobModel, db: Session):
    return db.query(ActionApprovalAuditModel).filter_by(job_id=job.id).order_by(
        ActionApprovalAuditModel.created_at.desc()).first()


def maybe_auto_approve(job: ProcessingJobModel, db: Session):
    from action_proposals import configuration, destination
    enrollment = db.get(AutoApprovalEnrollmentModel, job.id)
    if (enrollment is None or job.status != "proposed" or current_processing_thought(job, db) is None
            or (db.get(DuplicateReviewModel, job.id) is not None and
                json.loads(db.get(DuplicateReviewModel, job.id).evidence).get("held"))):
        return
    policy = auto_approval_status(db)
    proposal = json.loads(job.proposal)
    if (not policy["effective"] or enrollment.policy_revision != policy["revision"]
            or proposal["kind"] not in set(policy["configured_kinds"]) & set(policy["selected_kinds"])
            or proposal.get("destination") != destination(proposal, configuration())):
        return
    job.status, job.approved_at = "approved", utc_now().replace(tzinfo=None)
    job.available_at = job.approved_at
    db.add(ActionApprovalAuditModel(job_id=job.id, mode="automatic", policy_revision=policy["revision"],
                                    configuration_hash=policy["configuration_hash"],
                                    source_revision=job.source_revision, proposal_hash=job.proposal_hash))


def automatic_configuration_current(job: ProcessingJobModel, db: Session):
    approval = latest_approval(job, db)
    if approval is None or approval.mode != "automatic":
        return True
    from action_proposals import configuration, destination
    policy = auto_approval_status(db)
    proposal = json.loads(job.proposal)
    return bool(approval.configuration_hash and policy["configuration_hash"] == approval.configuration_hash
            and proposal["kind"] in policy["configured_kinds"]
            and proposal.get("destination") == destination(proposal, configuration()))


def automatic_approval_current(job: ProcessingJobModel, db: Session):
    if automatic_configuration_current(job, db):
        return True
    job.status, job.approved_at = "proposed", None
    job.error = "Approved destinations changed; explicit review is required"
    job.lease_token, job.lease_until = None, None
    db.add(ActionApprovalAuditModel(job_id=job.id, mode="revoked", source_revision=job.source_revision,
                                    proposal_hash=job.proposal_hash))
    return False


@app.post("/processing/proposals/{job_id}/retry",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def retry_processing(job_id: str, decision: RetryDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    job = processing_job(db, job_id)
    if (job is None or job.status != "failed" or job.source_revision != decision.source_revision
            or job.proposal_hash != decision.proposal_hash or current_processing_thought(job, db) is None):
        raise HTTPException(409, detail="Only the exact current failed pre-send job may be retried")
    job.status = "approved" if job.approved_at else "queued"
    job.attempts, job.available_at, job.lease_token, job.lease_until = 0, utc_now().replace(tzinfo=None), None, None
    result = proposal_view(job, db)
    db.commit()
    return result


@app.post("/processing/proposals/{job_id}/duplicate-refresh",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def refresh_duplicate_check(job_id: str, decision: RetryDecision, db: Session = Depends(get_db)):
    from action_integrations import ActionRouter
    from action_proposals import configuration
    from duplicate_checks import assess
    begin_sync(db)
    job = processing_job(db, job_id)
    if (job is None or job.status != "held" or current_processing_thought(job, db) is None
            or job.source_revision != decision.source_revision or job.proposal_hash != decision.proposal_hash):
        raise HTTPException(409, detail="Refresh only the exact current held action")
    if not assess(db, job, ActionRouter(configuration())):
        job.status, job.error = "proposed", None
    result = proposal_view(job, db)
    db.commit()
    return result


@app.post("/processing/proposals/{job_id}/retry-notice",
          dependencies=[Depends(require_auth), Depends(require_processing_actions)])
def retry_notice(job_id: str, decision: RetryDecision, db: Session = Depends(get_db)):
    begin_sync(db)
    job, notice = processing_job(db, job_id), db.get(ScheduledNoticeModel, job_id)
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
    job = processing_job(db, job_id)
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
