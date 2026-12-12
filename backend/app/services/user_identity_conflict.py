"""HTTP conflicts when a username or base name is held by a user still being deleted."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import User
from app.services.user_provisioning import enqueue_user_delete_cleanup


TELEGRAM_ID_TAKEN_DETAIL = "Этот Telegram ID уже привязан к другому пользователю"


def assert_telegram_id_available(db: Session, telegram_id: str | None) -> None:
    """400 when the Telegram ID belongs to an active account.

    ``users.telegram_id`` is unique. An account in ``pending_deletion`` keeps the ID
    until its final cleanup, so the ID is released here the same way ``telegram_link``
    does; otherwise re-creating a subscriber with his Telegram fails on the constraint.
    """
    tg_id = (telegram_id or "").strip()
    if not tg_id:
        return
    taken = db.query(User).filter(User.telegram_id == tg_id).first()
    if taken is None:
        return
    if taken.provision_state != "pending_deletion":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=TELEGRAM_ID_TAKEN_DETAIL)
    from app.services.telegram_link import release_telegram_of_pending_deletion

    release_telegram_of_pending_deletion(db, tg_id)


def pending_deletion_conflict(
    user: User, actor: User, *, what: str
) -> HTTPException:
    """User row still deleting: re-enqueue cleanup instead of «already exists»."""
    enqueue_user_delete_cleanup(user_id=user.id, actor_username=actor.username)
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "user_deletion_pending",
            "message": (
                f"{what} занято пользователем {user.username}, который ещё удаляется — "
                "очистка перезапущена, повторите через несколько секунд"
            ),
        },
    )
