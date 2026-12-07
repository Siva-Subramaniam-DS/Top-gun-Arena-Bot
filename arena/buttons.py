"""Persistent buttons that keep working after the bot restarts.

Every button has a custom_id like  ta:<action>:<id>  and is routed to a handler
registered with @handler("<action>").
"""
import logging
from typing import Awaitable, Callable

import discord

from . import utils

log = logging.getLogger("arena.buttons")

Handler = Callable[[discord.Interaction, int], Awaitable[None]]
HANDLERS: dict[str, Handler] = {}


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
        func = HANDLERS.get(self.action)
        if func is None:
            await utils.say(interaction, "This button is no longer active.", "error")
            return
        try:
            await func(interaction, self.target_id)
        except Exception as exc:
            log.exception("Button %s:%s failed", self.action, self.target_id)
            await utils.log_error(interaction.guild, f"button {self.action} #{self.target_id}", exc)
            msg = "Something went wrong. Please try again or contact staff."
            if interaction.response.is_done():
                await utils.say(interaction, msg, "error")
            else:
                await utils.say(interaction, msg, "error")


def make_view(*buttons: ArenaButton) -> discord.ui.View:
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
        await self.on_done(interaction, str(self.reason.value).strip())

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Modal failed", exc_info=error)
        msg = "Something went wrong. Please try again."
        if interaction.response.is_done():
            await utils.say(interaction, msg, "error")
        else:
            await utils.say(interaction, msg, "error")
