"""Persistent buttons that keep working after the bot restarts.

Every button has a custom_id like  ta:<action>:<id>  and is routed to a handler
registered with @handler("<action>").
"""
import logging
from typing import Awaitable, Callable

import discord

from . import brand, utils

log = logging.getLogger("arena.buttons")

Handler = Callable[[discord.Interaction, int], Awaitable[None]]
HANDLERS: dict[str, Handler] = {}
SelectHandler = Callable[[discord.Interaction, int, str], Awaitable[None]]
SELECT_HANDLERS: dict[str, SelectHandler] = {}


def handler(action: str):
    def deco(func: Handler) -> Handler:
        HANDLERS[action] = func
        return func
    return deco


class ArenaButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ta:(?P<action>[a-z_]+):(?P<id>\d+)"):
    def __init__(self, action: str, target_id: int, *, label: str | None = None,
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary, emoji=None, disabled: bool = False):
        super().__init__(
            discord.ui.Button(
                label=label, style=style, emoji=emoji or None, disabled=disabled,
                custom_id=f"ta:{action}:{target_id}",
            )
        )
        self.action = action
        self.target_id = target_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["action"], int(match["id"]), label=item.label, style=item.style, emoji=item.emoji)

    async def callback(self, interaction: discord.Interaction) -> None:
        brand.use(interaction.guild_id)
        func = HANDLERS.get(self.action)
        if func is None:
            await utils.say(interaction, "This button is no longer active.", "error")
            return
        try:
            await func(interaction, self.target_id)
        except Exception as exc:
            log.exception("Button %s:%s failed", self.action, self.target_id)
            await utils.log_error(interaction.guild, f"button {self.action} #{self.target_id}", exc)
            await _say_failed(interaction, "Something went wrong. Please try again or contact staff.")


def select_handler(action: str):
    """Register the function that runs when someone picks an option in a  ts:<action>:<id>  dropdown."""
    def deco(func: SelectHandler) -> SelectHandler:
        SELECT_HANDLERS[action] = func
        return func
    return deco


class ArenaSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"ts:(?P<action>[a-z_]+):(?P<id>\d+)"):
    """A dropdown that keeps working after restarts, like ArenaButton (custom_id  ts:<action>:<id>)."""

    def __init__(self, action: str, target_id: int, options: list[discord.SelectOption], *,
                 placeholder: str | None = None):
        super().__init__(
            discord.ui.Select(custom_id=f"ts:{action}:{target_id}", options=options, placeholder=placeholder,
                              min_values=1, max_values=1)
        )
        self.action = action
        self.target_id = target_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match):
        return cls(match["action"], int(match["id"]), item.options, placeholder=item.placeholder)

    async def callback(self, interaction: discord.Interaction) -> None:
        brand.use(interaction.guild_id)
        func = SELECT_HANDLERS.get(self.action)
        values = (interaction.data or {}).get("values") or []
        if func is None or not values:
            await utils.say(interaction, "This menu is no longer active.", "error")
            return
        try:
            await func(interaction, self.target_id, values[0])
        except Exception as exc:
            log.exception("Select %s:%s failed", self.action, self.target_id)
            await utils.log_error(interaction.guild, f"menu {self.action} #{self.target_id}", exc)
            await _say_failed(interaction, "Something went wrong. Please try again or contact staff.")


async def _say_failed(interaction: discord.Interaction, msg: str) -> None:
    """Tell the user a button failed. If even that can't be sent (the click was already answered,
    e.g. by a second copy of the bot, or it timed out), just log it instead of raising again."""
    try:
        await utils.say(interaction, msg, "error")
    except discord.HTTPException as exc:
        log.warning("Couldn't send the error reply: %s", exc)


def make_view(*buttons: discord.ui.Item) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for button in buttons:
        view.add_item(button)
    return view


def btn(action: str, target_id: int, label: str, style=discord.ButtonStyle.secondary, emoji=None) -> ArenaButton:
    return ArenaButton(action, target_id, label=label, style=style, emoji=emoji)


class ReasonModal(discord.ui.Modal):
    """Generic pop-up that asks for a reason and runs a callback with it."""

    def __init__(self, title: str, label: str, on_done: Callable[[discord.Interaction, str], Awaitable[None]],
                 *, required: bool = True, placeholder: str | None = None):
        super().__init__(title=title[:45], timeout=600)
        self.on_done = on_done
        self.reason = discord.ui.TextInput(
            label=label[:45], style=discord.TextStyle.paragraph, required=required,
            max_length=500, placeholder=placeholder,
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        brand.use(interaction.guild_id)
        await self.on_done(interaction, str(self.reason.value).strip())

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Modal failed", exc_info=error)
        await _say_failed(interaction, "Something went wrong. Please try again.")
