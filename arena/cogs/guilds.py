"""Servers coming and going: welcome checklist, branding at startup, data kept 30 days after removal.

The bot is private to Topgun. Added to any other server, it DMs config.ALERT_USER_IDS (the Topgun owner
and the bot developer) and leaves straight away, at startup too (for servers added while it was offline).
"""
import logging

import discord
from discord.ext import commands

from .. import brand, config, db, topgun, utils
from ..emojis import E
from ..services import store

log = logging.getLogger("arena.guilds")


def _cmd(client: discord.Client, name: str) -> str:
    ids = getattr(client, "command_ids", {}) or {}
    root = name.split(" ")[0]
    return f"</{name}:{ids[root]}>" if root in ids else f"`/{name}`"


def welcome_embed(client: discord.Client, guild: discord.Guild) -> discord.Embed:
    """The setup checklist a new server gets."""
    embed = discord.Embed(
        title=f"{E('challenge')} Thanks for adding {config.BOT_NAME}!",
        color=config.COLOR_MAIN,
        description=(
            f"Your arena is called **{brand.name(guild.id)}**. Players register with a screenshot of their "
            f"in-game profile, challenge each other 1v1, bet War Coins and climb the ranks. Staff check every "
            f"result in two steps (Judge, then Organizer).\n\n"
            f"**Set it up in 3 steps** (needs **Manage Server**)\n"
            f"**1.** {_cmd(client, 'setup role-setup')}: Judge and Organizer roles, a Player role, 3 to 7 rank "
            f"roles, plus the arena name, logo and timezone.\n"
            f"**2.** {_cmd(client, 'setup channels')}: at least **Result Review** and **Results**, and a "
            f"category for match tickets. Then {_cmd(client, 'setup channel-access')} opens the player channels "
            f"to your verified role.\n"
            f"**3.** {_cmd(client, 'setup view')}: check everything is ✅, then tell players to use "
            f"{_cmd(client, 'register')}.\n\n"
            f"{_cmd(client, 'help')} explains every feature. The bot needs **Manage Roles** (its role above the "
            f"rank roles), **Manage Channels** (match tickets) and **Change Nickname** (it shows your arena name)."
        ),
    )
    brand.thumbnail(embed, guild.id)
    return brand.footer(embed, "this message is only sent once", guild_id=guild.id)


def _welcome_channel(guild: discord.Guild) -> discord.TextChannel | None:
    me = guild.me
    candidates = [guild.system_channel, guild.public_updates_channel] + list(guild.text_channels)
    for channel in candidates:
        if isinstance(channel, discord.TextChannel) and me is not None:
            perms = channel.permissions_for(me)
            if perms.send_messages and perms.embed_links:
                return channel
    return None


async def _added_by(guild: discord.Guild, bot_id: int) -> discord.abc.User | None:
    """Who added the bot, from the audit log (only if the bot was given View Audit Log)."""
    try:
        async for entry in guild.audit_logs(limit=10, action=discord.AuditLogAction.bot_add):
            if entry.target is not None and entry.target.id == bot_id:
                return entry.user
    except (discord.Forbidden, discord.HTTPException):
        pass
    return None


def alert_embed(guild: discord.Guild, adder: discord.abc.User | None, left: bool) -> discord.Embed:
    embed = discord.Embed(
        title=f"{E('dispute')} Bot added to another server",
        color=config.COLOR_BAD,
        description=("The bot is private to Topgun, so "
                     + ("**it left this server.**" if left else "**it tried to leave, but couldn't.** Remove it by hand.")),
    )
    embed.add_field(name="Server", value=f"{guild.name}\n`{guild.id}`", inline=True)
    embed.add_field(name="Members", value=f"{guild.member_count or '?'}", inline=True)
    embed.add_field(name="Server owner", value=f"<@{guild.owner_id}>\n`{guild.owner_id}`", inline=True)
    embed.add_field(name="Added by", inline=False,
                    value=f"{adder.mention} ({adder}) `{adder.id}`" if adder else "Unknown (no audit log access)")
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.timestamp = discord.utils.utcnow()
    return embed


class Guilds(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def refuse(self, guild: discord.Guild) -> None:
        """Not Topgun: tell the server, leave it, then alert the Topgun owner and the developer."""
        log.warning("Added to a server that isn't Topgun: %s (%s). Leaving.", guild.name, guild.id)
        adder = await _added_by(guild, self.bot.user.id)
        channel = _welcome_channel(guild)
        if channel is not None:
            try:
                await channel.send(embed=utils.notice(
                    "This bot is private to the **Topgun** server and doesn't work anywhere else, "
                    "so it's leaving this server now.", "warn"))
            except discord.HTTPException:
                pass
        try:
            await guild.leave()
            left = True
        except discord.HTTPException as exc:
            log.warning("Couldn't leave %s: %s", guild.id, exc)
            left = False
        embed = alert_embed(guild, adder, left)
        for user_id in config.ALERT_USER_IDS:
            await utils.safe_dm(self.bot, user_id, embed=embed)

    async def prepare(self, guild: discord.Guild) -> None:
        """Every server, at startup and on join: settings for Topgun, default name/logo, bot nickname/avatar."""
        brand.use(guild.id)
        db.mark_present(guild.id)
        try:
            topgun.migrate(guild)
            await brand.ensure(guild)
            await brand.apply(guild)
            store.restock_if_new_month(guild.id)
        except Exception:
            log.exception("Preparing guild %s failed", guild.id)

    async def prepare_all(self) -> None:
        present = {g.id for g in self.bot.guilds}
        for guild in list(self.bot.guilds):
            if not topgun.allowed(guild):  # added while the bot was offline
                await self.refuse(guild)
                continue
            await self.prepare(guild)
        # servers that removed the bot while it was offline
        for gid in db.known_guilds() - present:
            db.mark_left(gid)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        log.info("Joined guild %s (%s)", guild.name, guild.id)
        if not topgun.allowed(guild):
            await self.refuse(guild)
            return
        returning = db.get_setting(guild.id, brand.NAME_KEY) is not None
        await self.prepare(guild)
        if returning and db.get_setting(guild.id, "welcome_sent"):
            return
        db.set_setting(guild.id, "welcome_sent", 1)
        embed = welcome_embed(self.bot, guild)
        channel = _welcome_channel(guild)
        if channel is not None:
            try:
                await channel.send(embed=embed)
                return
            except discord.HTTPException:
                pass
        await utils.safe_dm(self.bot, guild.owner_id, embed=embed)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        db.mark_left(guild.id)
        log.info("Removed from guild %s (%s); its data is deleted in %d days unless the bot is added back",
                 guild.name, guild.id, config.LEFT_GUILD_KEEP_DAYS)


async def setup(bot: commands.Bot):
    await bot.add_cog(Guilds(bot))
