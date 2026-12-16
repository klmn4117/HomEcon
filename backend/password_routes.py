from fastapi import APIRouter, HTTPException, Response
from pydantic import ConfigDict, Field, SecretStr

from backend.api import DB, Admin, CurrentUser, Input, UserView, commit
from backend.models import User
from backend.security import passwords
from backend.user_sessions import revoke_sessions

router = APIRouter(tags=["passwords"])


class PasswordChange(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    current_password: SecretStr = Field(min_length=1, max_length=256)
    new_password: SecretStr = Field(min_length=12, max_length=256)


class PasswordReset(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    admin_password: SecretStr = Field(min_length=1, max_length=256)
    new_password: SecretStr = Field(min_length=12, max_length=256)
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


def replace_password(db, user, new_password):
    value = new_password.get_secret_value()
    if passwords.verify(value, user.password_hash):
        raise HTTPException(409, "現在とは異なる新しいパスワードを指定してください")
    user.password_hash = passwords.hash(value)
    revoke_sessions(db, user.id)
    commit(db)
    return Response(status_code=204)


@router.post("/auth/password", status_code=204)
def change_password(body: PasswordChange, db: DB, user: CurrentUser):
    if not passwords.verify(body.current_password.get_secret_value(), user.password_hash):
        raise HTTPException(400, "現在のパスワードが違います")
    return replace_password(db, user, body.new_password)


@router.post("/users/{user_id}/password", status_code=204)
def reset_password(user_id: int, body: PasswordReset, db: DB, admin: Admin):
    if not passwords.verify(body.admin_password.get_secret_value(), admin.password_hash):
        raise HTTPException(403, "管理者本人の現在のパスワードが違います")
    if user_id == admin.id:
        raise HTTPException(409, "自分のパスワードはアカウント画面から変更してください")
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "ユーザーが見つかりません")
    if body.expected_revision != UserView.model_validate(target).revision:
        raise HTTPException(409, "ユーザー設定が更新されています。再読み込みしてください")
    return replace_password(db, target, body.new_password)
