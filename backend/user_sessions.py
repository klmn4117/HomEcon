from uuid import uuid4

from sqlalchemy.orm import Session

from backend.models import Setting


def session_version(db: Session, user_id: int) -> str:
    setting = db.get(Setting, f"user_session:{user_id}")
    return setting.value_json["version"] if setting else "0"


def revoke_sessions(db: Session, user_id: int):
    key = f"user_session:{user_id}"
    setting = db.get(Setting, key)
    value = {"version": uuid4().hex}
    if setting is None:
        db.add(Setting(key=key, value_json=value))
    else:
        setting.value_json = value
