"""Topgun Arena: start the bot with `python main.py`."""
import logging
import sys

import discord
from discord import app_commands
from discord.ext import commands

from arena import config, db, emojis, utils
from arena.buttons import ArenaButton

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("arena")

COGS = [
    "arena.cogs.setup_cog",
    "arena.cogs.register",
    "arena.cogs.challenge",
    "arena.cogs.results",
    "arena.cogs.rooms",
    "arena.cogs.profile",
    "arena.cogs.store_cog",
    "arena.cogs.admin",
    "arena.cogs.tasks",
    "arena.cogs.help_cog",
]


class ArenaBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()  # no privileged intents needed
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, help_command=None,
                         activity=discord.Game(name="/challenge · Topgun Arena"))

    async def setup_hook(self):
        db.connect()
        self.add_dynamic_items(ArenaButton)  # buttons keep working after restarts
        for cog in COGS:
            await self.load_extension(cog)
        self.tree.on_error = self.on_app_command_error
        synced = await self.tree.sync()
        self.command_ids = {c.name: c.id for c in synced}  # makes /help command names clickable
        log.info("Synced %d slash commands", len(synced))

    async def on_ready(self):
        await emojis.load(self)
        log.info("Logged in as %s (%s) in %d server(s)", self.user, self.user.id, len(self.guilds))

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CheckFailure):
            return  # already answered by the check
        name = interaction.command.qualified_name if interaction.command else "?"
        log.exception("Command %s failed", name, exc_info=error)
        await utils.log_error(interaction.guild, f"/{name}", getattr(error, "original", error))
        msg = "Something went wrong. Please try again or contact staff."
        try:
            if interaction.response.is_done():
                await utils.say(interaction, msg, "error")
            else:
                await utils.say(interaction, msg, "error")
        except discord.HTTPException:
            pass


def main():
    if not config.TOKEN:
        print("DISCORD_TOKEN is missing. Copy .env.example to .env and put your bot token in it.")
        sys.exit(1)
    ArenaBot().run(config.TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
