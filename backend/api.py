import hashlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr, computed_field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.db import database_url, make_engine
from backend.login_limit import LoginLimiter
from backend.models import Category, User
from backend.security import DUMMY_HASH, decode_token, issue_token, passwords
from backend.storage_lock import storage_lock
from backend.user_sessions import session_version
from backend.web import NoStoreMiddleware, is_ui_path, mount_ui


def session_dependency(request: Request):
    engine = request.app.state.engine
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        engine = engine.execution_options(sqlite_write=True)
    with Session(engine) as session:
        yield session


DB = Annotated[Session, Depends(session_dependency)]
bearer = HTTPBearer(auto_error=False)


def current_user(
    request: Request,
    db: DB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    unauthorized = HTTPException(
        401, "ログインしてください", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None:
        raise unauthorized
    try:
        user_id, version = decode_token(credentials.credentials, request.app.state.secret)
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise unauthorized from None
    user = db.get(User, user_id)
    if not user or not user.is_active or version != session_version(db, user_id):
        raise unauthorized
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def admin_user(user: CurrentUser):
    if not user.is_admin:
        raise HTTPException(403, "管理者権限が必要です")
    return user


Admin = Annotated[User, Depends(admin_user)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Login(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    @field_validator("username", mode="before")
    @classmethod
    def trim_username(cls, value):
        return value.strip() if isinstance(value, str) else value

    username: str = Field(min_length=1, max_length=80)
    password: SecretStr = Field(min_length=1, max_length=256)


class UserCreate(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    @field_validator("username", "display_name", mode="before")
    @classmethod
    def trim_names(cls, value):
        return value.strip() if isinstance(value, str) else value

    username: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=100)
    password: SecretStr = Field(min_length=12, max_length=256)
    is_admin: bool = Field(default=False, strict=True)


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    display_name: str
    is_admin: bool
    is_active: bool

    @computed_field
    @property
    def revision(self) -> str:
        fields = [self.id, self.username, self.display_name, self.is_admin, self.is_active]
        return hashlib.sha256(json.dumps(fields, ensure_ascii=True).encode()).hexdigest()


class CategoryCreate(Input):
    name: str = Field(min_length=1, max_length=100)
    sort_order: int | None = Field(default=None, strict=True, ge=-1000000, le=1000000)
    include_in_settlement: bool = Field(default=True, strict=True)


class CategoryPatch(Input):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    sort_order: int | None = Field(default=None, strict=True, ge=-1000000, le=1000000)
    is_active: bool | None = Field(default=None, strict=True)
    include_in_settlement: bool | None = Field(default=None, strict=True)
    expected_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class CategoryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    sort_order: int
    is_active: bool
    include_in_settlement: bool

    @computed_field
    @property
    def revision(self) -> str:
        fields = [self.id, self.name, self.sort_order, self.is_active, self.include_in_settlement]
        return hashlib.sha256(json.dumps(fields, ensure_ascii=True).encode()).hexdigest()


def commit(db: Session):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "同じ名前が登録済み、またはデータの制約に違反しています") from None


def create_app(
    url: str | None = None,
    secret: str | None = None,
    *,
    image_directory: Path | None = None,
    ocr_provider=None,
) -> FastAPI:
    secret = secret or os.environ.get("AUTH_SECRET", "")
    if len(secret.encode()) < 32:
        raise RuntimeError("AUTH_SECRET must contain at least 32 bytes")
    from backend.images import UploadLimitMiddleware
    from backend.ocr import PaddleProvider
    from backend.password_routes import router as password_router
    from backend.receipt_routes import recover_interrupted, router
    from backend.reports import router as report_router
    from backend.settlement_routes import router as settlement_router
    from backend.user_routes import router as user_router
    from backend.wallet_routes import router as wallet_router

    @asynccontextmanager
    async def lifespan(app):
        with storage_lock(str(app.state.engine.url), app.state.image_directory):
            try:
                recover_interrupted(app.state.engine)
                yield
            finally:
                app.state.engine.dispose()

    app = FastAPI(title="うち勘定", version="1.4.0", lifespan=lifespan)

    @app.exception_handler(500)
    async def internal_error(request: Request, _error: Exception):
        # Starlette generates this response outside user middleware.
        headers = None if is_ui_path(request.scope["path"]) else {"Cache-Control": "no-store"}
        return PlainTextResponse("Internal Server Error", status_code=500, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        # Never echo credentials or other submitted values in validation responses.
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {"loc": item["loc"], "msg": item["msg"], "type": item["type"]}
                    for item in error.errors()
                ]
            },
        )

    app.state.image_directory = Path(
        image_directory or os.environ.get("IMAGE_DIRECTORY", "data/receipts")
    ).resolve()
    app.state.ocr_provider = ocr_provider or PaddleProvider()
    app.add_middleware(UploadLimitMiddleware)
    app.add_middleware(NoStoreMiddleware)
    app.include_router(router)
    app.include_router(report_router)
    app.include_router(wallet_router)
    app.include_router(user_router)
    app.include_router(password_router)
    app.include_router(settlement_router)
    app.state.engine = make_engine(url or database_url())
    app.state.secret = secret
    login_limiter = LoginLimiter()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/auth/login")
    def login(body: Login, request: Request, db: DB):
        client = request.client.host if request.client else "unknown"
        if (retry := login_limiter.retry_after(client)) is not None:
            raise HTTPException(
                429,
                "ログインの試行回数が上限に達しました。少し待ってから再度お試しください",
                headers={"Retry-After": str(retry)},
            )
        user = db.scalar(select(User).where(User.username == body.username))
        valid = passwords.verify(
            body.password.get_secret_value(), user.password_hash if user else DUMMY_HASH
        )
        if not user or not valid or not user.is_active:
            raise HTTPException(401, "ユーザー名またはパスワードが違います")
        return {
            "access_token": issue_token(
                user.id, request.app.state.secret, session_version(db, user.id)
            ),
            "token_type": "bearer",
            "expires_in": 28800,
        }

    @app.get("/auth/me", response_model=UserView)
    def me(user: CurrentUser):
        return user

    @app.get("/users", response_model=list[UserView])
    def users(db: DB, user: CurrentUser):
        return db.scalars(select(User).order_by(User.id)).all()

    @app.post("/users", response_model=UserView, status_code=201)
    def add_user(body: UserCreate, db: DB, admin: Admin):
        user = User(
            username=body.username,
            display_name=body.display_name,
            password_hash=passwords.hash(body.password.get_secret_value()),
            is_admin=body.is_admin,
        )
        db.add(user)
        commit(db)
        db.refresh(user)
        return user

    @app.get("/categories", response_model=list[CategoryView])
    def categories(db: DB, user: CurrentUser, include_inactive: bool = False):
        query = select(Category).order_by(Category.sort_order < 0, Category.sort_order, Category.id)
        if not include_inactive:
            query = query.where(Category.is_active.is_(True))
        return db.scalars(query).all()

    @app.post("/categories", response_model=CategoryView, status_code=201)
    def add_category(body: CategoryCreate, db: DB, admin: Admin):
        values = body.model_dump()
        if body.sort_order is None:
            last = db.scalar(select(func.max(Category.sort_order)).where(Category.sort_order >= 0))
            values["sort_order"] = 0 if last is None else min(last + 1, 1_000_000)
        category = Category(**values)
        db.add(category)
        commit(db)
        db.refresh(category)
        return category

    @app.patch("/categories/{category_id}", response_model=CategoryView)
    def edit_category(category_id: int, body: CategoryPatch, db: DB, admin: Admin):
        category = db.get(Category, category_id)
        if not category:
            raise HTTPException(404, "カテゴリが見つかりません")
        if (
            body.expected_revision is not None
            and body.expected_revision != CategoryView.model_validate(category).revision
        ):
            raise HTTPException(
                409, "カテゴリ設定が他の画面で変更されています。再読み込みしてください"
            )
        for key, value in body.model_dump(
            exclude_unset=True, exclude={"expected_revision"}
        ).items():
            if value is None:
                raise HTTPException(422, "nullは指定できません")
            setattr(category, key, value)
        commit(db)
        db.refresh(category)
        return category

    mount_ui(app)
    return app
