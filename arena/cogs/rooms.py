"""Private match rooms.

  challenge accepted  ->  bot opens #match-12-alpha-vs-bravo (only the 2 players + staff can see it)
  players chat, the winner uses /result in the room
  result approved  ->  the room closes itself after auto_close_minutes (transcript first; tasks.py)
  match voided / timed out  ->  the room asks an Organizer to close it
  "Cancel match" confirmed by a Judge/Organizer  ->  the room is closed right away (transcript first)
  Organizer: /close  ->  HTML transcript (rules, screenshots, timeline, whole chat) posted in
                         Transcripts, then the room is deleted
"""
import asyncio
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

from .. import brand, config, db, ui, utils
from ..buttons import btn, make_view
from ..emojis import E, rank_label
from ..services import transcript

log = logging.getLogger("arena.rooms")
DELETE_DELAY_SECONDS = 10


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20] or "player"


def match_for_room(channel_id: int | None):
    """The match whose private room is this channel, if any."""
    if not channel_id:
        return None
    return db.one("SELECT * FROM matches WHERE room_channel_id=? AND closed_at IS NULL", (channel_id,))


def room_of(guild: discord.Guild | None, m) -> discord.TextChannel | None:
    if guild is None or not m["room_channel_id"] or m["closed_at"]:
        return None
    ch = guild.get_channel(m["room_channel_id"])
    return ch if isinstance(ch, discord.TextChannel) else None


async def post(client: discord.Client, m, **kwargs) -> discord.Message | None:
    """Send something into the match room (quietly does nothing if there is no room)."""
    room = room_of(client.get_guild(m["guild_id"]), m)
    if room is None:
        return None
    kwargs.setdefault("allowed_mentions", discord.AllowedMentions.none())
    try:
        return await room.send(**kwargs)
    except discord.HTTPException as exc:
        log.info("Post to room %s failed: %s", room.id, exc)
        return None


def judge_ping(guild: discord.Guild) -> tuple[str | None, discord.AllowedMentions]:
    """Ping the Judge role (cancel requests). Organizers aren't pinged in tickets."""
    rid = utils.guild_role_id(guild, "role_judge")
    if not rid:
        return None, discord.AllowedMentions.none()
    return f"<@&{rid}>", discord.AllowedMentions(roles=[discord.Object(rid)], users=False)


async def ask_to_close(client: discord.Client, m, text: str) -> None:
    """Match finished: tell the room how it gets closed (no ping: the Organizer who approved
    the result already knows). Approved matches close themselves after auto_close_minutes (see tasks.py)."""
    guild = client.get_guild(m["guild_id"])
    if room_of(guild, m) is None:
        return
    at = auto_close_at(m)
    how = (f"This ticket closes by itself <t:{at}:R> and the transcript is saved. "
           "An **Organizer** can use `/close` to close it sooner." if at else
           "An **Organizer** can now use `/close` here to save the transcript and delete this ticket.")
    await post(client, m, allowed_mentions=discord.AllowedMentions.none(), embed=utils.notice(
        f"{text}\n\n{how}", "info", title=f"{E('stats')} Match #{m['id']} finished"))


def auto_close_at(m) -> int | None:
    """When an approved match's ticket closes itself (None = it doesn't: not approved, or auto close is off)."""
    minutes = db.get_int(m["guild_id"], "auto_close_minutes")
    if m["status"] != "approved" or minutes <= 0 or not m["approved_at"]:
        return None
    return m["approved_at"] + minutes * 60


async def close_cancel_note(client: discord.Client, m, text: str) -> None:
    """The cancel request is over (confirmed, kept, taken back, a result came in...): take the buttons
    off the "a Judge must confirm" message and say what happened."""
    if not m["cancel_note_message_id"]:
        return
    await utils.edit_message(client, m["cancel_note_channel_id"], m["cancel_note_message_id"], view=None,
                             embed=utils.notice(text, "info", title=f"{E('decline')} Cancel request · Match #{m['id']}"))


# ---------------------------------------------------------------- open
def welcome_embed(m) -> discord.Embed:
    embed = discord.Embed(
        title=f"{E('challenge')} Match #{m['id']} · Match Ticket",
        color=config.COLOR_MAIN,
        description=(f"<@{m['challenger_id']}> {rank_label(m['guild_id'], m['challenger_rank'])}\n**VS**\n"
                     f"<@{m['opponent_id']}> {rank_label(m['guild_id'], m['opponent_rank'])}\n\n"
                     "Only you two and staff can see this ticket. Sort out the lobby here, play, then the "
                     f"**winner** submits the result **in this ticket**:\n`/result` with 1–10 screenshots."),
    )
    embed.add_field(name=f"{E('stats')} Match rules", value=ui.rules_text(m)[:1024], inline=False)
    if m["no_coins"]:
        embed.add_field(name=f"{E('dispute')} No coins", inline=False,
                        value="Your ranks are more than one apart: this match counts for ranks, but nobody earns coins.")
    hours = db.get_int(m["guild_id"], "result_timeout_hours")
    if hours > 0 and m["accepted_at"]:
        due = m["accepted_at"] + hours * 3600
        embed.add_field(name=f"{E('pending')} Result deadline", value=f"{utils.ts(due, 'f')} ({utils.ts(due)})", inline=False)
    else:
        embed.add_field(name=f"{E('pending')} No time limit", inline=False,
                        value="Can't play, or don't want to play this opponent? Press **Cancel match** below and "
                              "say why. A **Judge** confirms it: bets are refunded, this ticket closes and the "
                              "challenge is posted again for the other player.")
    brand.footer(embed, "everything here is saved in the transcript")
    return embed


async def open_room(client: discord.Client, m) -> discord.TextChannel | None:
    """Create the private room for an accepted match. Returns None if the bot can't."""
    guild = client.get_guild(m["guild_id"])
    if guild is None:
        return None
    a = await utils.get_member(guild, m["challenger_id"])
    b = await utils.get_member(guild, m["opponent_id"])

    category = None
    cat_id = db.get_id(guild.id, config.MATCH_CATEGORY_KEY)
    if cat_id and isinstance(guild.get_channel(cat_id), discord.CategoryChannel):
        category = guild.get_channel(cat_id)
    else:  # no category set: put it next to the arena channel
        arena = utils.guild_channel(guild, "ch_arena", fallback=False)
        category = getattr(arena, "category", None)

    can_talk = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                           attach_files=True, embed_links=True, add_reactions=True,
                                           use_application_commands=True)
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                              attach_files=True, embed_links=True, manage_channels=True),
    }
    for key in ("role_judge", "role_org", "role_owner"):
        rid = utils.guild_role_id(guild, key)
        if rid:
            overwrites[guild.get_role(rid)] = can_talk
    for member in (a, b):
        if member is not None:
            overwrites[member] = can_talk

    name = f"match-{m['id']}-{_slug(a.display_name if a else 'p1')}-vs-{_slug(b.display_name if b else 'p2')}"
    try:
        room = await guild.create_text_channel(
            name[:100], category=category, overwrites=overwrites,
            topic=f"{brand.name()} · Match #{m['id']} · private room for the two players and staff",
            reason=f"Match #{m['id']} accepted")
    except discord.HTTPException as exc:
        log.warning("Couldn't create room for match %s: %s", m["id"], exc)
        await utils.log_error(guild, f"opening the ticket for Match #{m['id']} (I need Manage Channels + Manage Roles)", exc)
        return None

    db.run("UPDATE matches SET room_channel_id=? WHERE id=?", (room.id, m["id"]))
    db.add_event(m["id"], None, "room_opened", f"#{room.name}")
    m = db.get_match(m["id"])
    # ping both players + the Judge role (Organizers can see the ticket, but aren't pinged)
    role_ids = [rid for rid in (utils.guild_role_id(guild, "role_judge"),) if rid]
    ping = " ".join([f"<@{m['challenger_id']}>", f"<@{m['opponent_id']}>"] + [f"<@&{rid}>" for rid in role_ids])
    try:
        await room.send(content=ping, embed=welcome_embed(m), allowed_mentions=discord.AllowedMentions(
            users=True, roles=[discord.Object(rid) for rid in role_ids], everyone=False),
            view=make_view(btn("mc_cancel", m["id"], "Cancel match", discord.ButtonStyle.secondary, E("decline"))))
    except discord.HTTPException:
        pass
    return room


# ---------------------------------------------------------------- close (transcript + delete)
async def close_room(client: discord.Client, guild: discord.Guild, m, closer: discord.abc.User, *, wait: bool = False,
                     on_saved=None) -> str | None:
    """Save the HTML transcript of a finished match in Transcripts, then delete its ticket.
    `on_saved(message, size_text)` runs once the transcript is posted (before the delete);
    `wait` gives people in the ticket a few seconds first. Returns an error message, or None."""
    if utils.guild_channel(guild, "ch_transcript", fallback=False) is None:
        return "Set a **Transcripts** channel first: `/setup channels transcripts:`"
    room = room_of(guild, m)
    try:
        chat = await transcript.collect_chat(room) if room else []
    except discord.HTTPException as exc:
        return f"I couldn't read the ticket's messages ({exc.text or exc}). I need **Read Message History** there."
    proofs = await transcript.collect_proofs(client, m)

    if not db.run("UPDATE matches SET closed_at=?, closed_by=? WHERE id=? AND closed_at IS NULL",
                  (db.now(), closer.id, m["id"])).rowcount:
        return f"Match #{m['id']} is already closed."
    db.add_event(m["id"], closer.id, "room_closed")
    m = dict(db.get_match(m["id"]))
    events = transcript.load_events(m["id"])
    page = await asyncio.to_thread(transcript.build_fitting, guild, m, events, chat, proofs,
                                   closer.id, guild.filesize_limit, transcript.page_info(m))
    msg = await transcript.post(guild, m, page, closer.id)
    if msg is None:
        db.run("UPDATE matches SET closed_at=NULL, closed_by=NULL WHERE id=?", (m["id"],))
        return ("I couldn't post the transcript (check my permissions in the Transcripts channel). "
                "The room was **not** deleted.")
    await utils.log_event(guild, f"📜 {getattr(closer, 'mention', closer.id)} closed Match #{m['id']} · transcript {msg.jump_url}")
    if on_saved is not None:
        await on_saved(msg, f"{len(page) / 1024 / 1024:.1f} MB")
    if room is not None:
        if wait:
            await asyncio.sleep(DELETE_DELAY_SECONDS)
        try:
            await room.delete(reason=f"Match #{m['id']} closed by {closer}")
        except discord.HTTPException as exc:
            await utils.log_error(guild, f"deleting the ticket for Match #{m['id']}", exc)
    return None


# ---------------------------------------------------------------- /close
class Rooms(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="close", description="Organizer: close a finished match ticket and save its HTML transcript")
    @app_commands.guild_only()
    @app_commands.describe(match="Match number (leave empty when you're inside the match ticket)")
    async def close(self, interaction: discord.Interaction, match: int | None = None):
        guild = interaction.guild
        if not utils.is_org(interaction.user, guild.id):
            await utils.say(interaction, "Only **Organizers** can close match tickets.", "error")
            return
        m = db.get_match(match) if match else match_for_room(interaction.channel_id)
        if m is None or m["guild_id"] != guild.id:
            await utils.say(interaction, "Use `/close` inside a match ticket, or give the match number.", "error")
            return
        if m["closed_at"]:
            await utils.say(interaction, f"Match #{m['id']} is already closed.", "error")
            return
        if m["status"] not in db.FINAL_STATUSES:
            await utils.say(interaction, f"Match #{m['id']} isn't finished yet (**{transcript.STATUS_TEXT.get(m['status'], m['status'])}**).\n"
                                         "Approve the result first, or cancel it with `/admin void`.", "error")
            return
        if utils.guild_channel(guild, "ch_transcript", fallback=False) is None:
            await utils.say(interaction, "Set a **Transcripts** channel first: `/setup channels transcripts:`", "error")
            return

        await interaction.response.defer(thinking=True)
        room = room_of(guild, m)
        here = room is not None and interaction.channel_id == room.id

        async def saved(msg, size):
            if room is None:
                await utils.say(interaction, f"Match #{m['id']} closed. Transcript ({size}): {msg.jump_url}", "ok",
                                title="📜 Transcript saved")
            else:
                await utils.say(interaction, f"Transcript ({size}) saved: {msg.jump_url}\n"
                                             + (f"This ticket will be deleted in **{DELETE_DELAY_SECONDS} seconds**." if here
                                                else f"Deleting {room.mention} now."), "ok", title="📜 Transcript saved")

        err = await close_room(self.bot, guild, m, interaction.user, wait=here, on_saved=saved)
        if err:
            await utils.say(interaction, err, "error")

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        """Someone deleted a room by hand: keep the database in step."""
        m = db.one("SELECT * FROM matches WHERE room_channel_id=? AND closed_at IS NULL", (channel.id,))
        if m is None:
            return
        if m["status"] in db.FINAL_STATUSES:
            db.run("UPDATE matches SET closed_at=? WHERE id=?", (db.now(), m["id"]))
            db.add_event(m["id"], None, "room_closed", "Channel deleted by hand (no transcript)")
        else:  # match still running: it carries on in the Arena channel
            db.run("UPDATE matches SET room_channel_id=NULL WHERE id=?", (m["id"],))
            db.add_event(m["id"], None, "room_closed", "Channel deleted by hand while the match was running")


async def setup(bot: commands.Bot):
    await bot.add_cog(Rooms(bot))
