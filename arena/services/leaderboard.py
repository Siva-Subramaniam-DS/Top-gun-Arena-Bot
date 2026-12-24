"""The two always-on Top 10 boards in the leaderboard channel."""
import logging

import discord

from .. import brand, config, db, utils
from ..emojis import E, rank_label

log = logging.getLogger("arena.leaderboard")

MEDALS = ["🥇", "🥈", "🥉"]


def _place(i: int) -> str:
    return MEDALS[i] if i < 3 else f"`#{i + 1:>2}`"


def coins_embed(guild: discord.Guild) -> discord.Embed:
    rows = db.all_(
        "SELECT user_id, total_earned, rank FROM players WHERE guild_id=? AND status='active' AND banned=0 "
        "AND total_earned > 0 ORDER BY total_earned DESC, wins DESC, user_id LIMIT 10",
        (guild.id,),
    )
    lines = [f"{_place(i)} <@{r['user_id']}> · {E('war_coin')} **{r['total_earned']:,}** WC · {rank_label(guild.id, r['rank'])}"
             for i, r in enumerate(rows)]
    embed = discord.Embed(
        title=f"{E('war_coin')} Top 10 · War Coins Earned",
        description=("*Total War Coins earned from wins. Spending in the store doesn't lower your spot.*\n\n"
                     + ("\n".join(lines) or "*No coins earned yet. Be the first!*")),
        color=config.COLOR_MAIN,
    )
    brand.footer(embed, "updates after every approved result", guild_id=guild.id)
    embed.timestamp = discord.utils.utcnow()
    return embed


def wins_embed(guild: discord.Guild) -> discord.Embed:
    rows = db.all_(
        "SELECT user_id, wins, losses, rank FROM players WHERE guild_id=? AND status='active' AND banned=0 "
        "AND wins > 0 ORDER BY wins DESC, losses ASC, user_id LIMIT 10",
        (guild.id,),
    )
    lines = [f"{_place(i)} <@{r['user_id']}> · **{r['wins']}W** / {r['losses']}L · {rank_label(guild.id, r['rank'])}"
             for i, r in enumerate(rows)]
    embed = discord.Embed(
        title=f"{E('trophy')} Top 10 · Most Wins",
        description="\n".join(lines) or "*No wins recorded yet.*",
        color=config.COLOR_MAIN,
    )
    brand.footer(embed, "updates after every approved result", guild_id=guild.id)
    embed.timestamp = discord.utils.utcnow()
    return embed


async def _upsert(guild: discord.Guild, channel: discord.TextChannel, key: str, embed: discord.Embed) -> None:
    message_id = db.get_id(guild.id, key)
    if message_id:
        try:
            msg = await channel.fetch_message(message_id)
            await msg.edit(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return
        except discord.NotFound:
            pass
        except discord.HTTPException as exc:
            log.warning("Leaderboard edit failed: %s", exc)
            return
    msg = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    db.set_setting(guild.id, key, msg.id)


async def refresh(guild: discord.Guild) -> None:
    channel = utils.guild_channel(guild, "ch_leaderboard")
    if channel is None:
        return
    try:
        await _upsert(guild, channel, "lb_coins_msg", coins_embed(guild))
        await _upsert(guild, channel, "lb_wins_msg", wins_embed(guild))
    except discord.HTTPException as exc:
        log.warning("Leaderboard refresh failed in %s: %s", guild.id, exc)
