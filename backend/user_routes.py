from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import func, select

from backend.api import DB, Admin, Input, UserView, commit
from backend.models import User
from backend.user_sessions import revoke_sessions

router = APIRouter(tags=["users"])


class UserPatch(Input):
    expected_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    is_admin: bool | None = Field(default=None, strict=True)
    is_active: bool | None = Field(default=None, strict=True)


@router.patch("/users/{user_id}", response_model=UserView)
def update_user(user_id: int, body: UserPatch, db: DB, admin: Admin):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "ユーザーが見つかりません")
    if (
        body.expected_revision is not None
        and body.expected_revision != UserView.model_validate(user).revision
    ):
        raise HTTPException(409, "ユーザー設定が更新されています。再読み込みして確認してください")
    values = body.model_dump(exclude_unset=True, exclude={"expected_revision"})
    if any(value is None for value in values.values()):
        raise HTTPException(422, "nullは指定できません")
    active, manager = values.get("is_active", user.is_active), values.get("is_admin", user.is_admin)
    if user_id == admin.id and (not active or not manager):
        raise HTTPException(409, "自分自身の利用停止・管理者解除はできません")
    others = db.scalar(
        select(func.count(User.id)).where(
            User.id != user_id, User.is_active.is_(True), User.is_admin.is_(True)
        )
    )
    if not (active and manager) and not others:
        raise HTTPException(409, "有効な管理者を1人以上残してください")
    if active != user.is_active:
        revoke_sessions(db, user_id)
    for key, value in values.items():
        setattr(user, key, value)
    commit(db)
    db.refresh(user)
    return user
