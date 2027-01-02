from __future__ import annotations


def reset_user_flows(telegram_user_id: str, *, keep: str | None = None) -> None:
    """Reset pending text-input flows; keep one flow whose step is still awaiting its input."""
    from app.services.telegram_bot_handlers import settings_fsm, unlock_codes_fsm
    from app.services.telegram_bot_handlers.user_renew import cancel_redeem_prompt
    from app.services.shared_state import delete_state
    from app.services.telegram_bot_handlers.operator_menu import clear_extension, clear_search

    clear_search(telegram_user_id)
    if keep != "extend":
        clear_extension(telegram_user_id)
    if keep != "receipt":
        delete_state("tg_receipt", str(telegram_user_id))
    if keep != "settings":
        settings_fsm.clear_pending(telegram_user_id)
    if keep != "unlock":
        unlock_codes_fsm.clear_pending(telegram_user_id)
    if keep != "redeem":
        cancel_redeem_prompt(telegram_user_id)
