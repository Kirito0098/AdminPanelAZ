from __future__ import annotations

from html import escape

from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_commands import build_commands
from app.services.telegram_bot_handlers.base import BotContext, is_admin
from app.services.telegram_bot_handlers.ui import nav_footer_keyboard, send_or_edit


def _help_text(ctx: BotContext) -> str:
    if ctx.user is None:
        entries = i18n.BOT_COMMANDS_PUBLIC
    elif is_admin(ctx.user):
        entries = i18n.BOT_COMMANDS_ADMIN
    else:
        entries = i18n.BOT_COMMANDS_USER
    lines = [i18n.HELP_TITLE, ""]
    for entry in build_commands(entries):
        name = entry["command"]
        arguments = i18n.HELP_ARGUMENTS.get(name, "")
        lines.append(f"/{name}{arguments} — {escape(entry['description'])}")
    hint = i18n.HELP_LINK_HINT if ctx.user is None else i18n.HELP_INLINE_HINT
    lines.extend(["", hint, i18n.HELP_FOOTER])
    return "\n".join(lines)


async def handle_help(ctx: BotContext, *, message_id: int | None = None) -> None:
    text = _help_text(ctx)
    markup = nav_footer_keyboard(refresh=None, include_help=False, include_home=True)
    await send_or_edit(ctx, text, markup=markup, message_id=message_id)
