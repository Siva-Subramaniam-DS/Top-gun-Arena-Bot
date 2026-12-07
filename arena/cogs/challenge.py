"""/challenge (with match rules + War Coin bet) and the Accept / Decline / Cancel buttons."""
import random

import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, ui, utils
from ..buttons import btn, handler, make_view
from ..emojis import E, rank_label
from ..services import bets
from ..services.players import can_challenge
from . import rooms

OPEN_STATUSES = ("pending", "accepted", "submitted", "judged")


def _choices(values) -> list[app_commands.Choice]:
    return [app_commands.Choice(name=str(v), value=str(v)) for v in values]


def _plus_choices(values) -> list[app_commands.Choice]:
    return [app_commands.Choice(name=f"+{v}", value=v) for v in values]


def busy_match(guild_id: int, user_id: int, exclude: int | None = None):
    """A player's match that is waiting to be accepted or being played, if any.
    Matches waiting for staff review (submitted/judged) don't block new ones."""
    return db.one(
        "SELECT id FROM matches WHERE guild_id=? AND status IN ('pending','accepted') "
        "AND (challenger_id=? OR opponent_id=?) AND id!=? ORDER BY id LIMIT 1",
        (guild_id, user_id, user_id, exclude or 0),
    )


def accept_decline_view(match_id: int) -> discord.ui.View:
    return make_view(
        btn("ch_accept", match_id, "Accept", discord.ButtonStyle.success, E("accept")),
        btn("ch_decline", match_id, "Decline", discord.ButtonStyle.danger, E("decline")),
    )


def cancel_view(match_id: int) -> discord.ui.View:
    return make_view(btn("ch_cancel", match_id, "Cancel challenge", discord.ButtonStyle.secondary, E("decline")))


async def refresh_match_card(client: discord.Client, match_id: int, *, view=None) -> None:
    """Re-render the card in the channel where the challenge was made."""
    m = db.get_match(match_id)
    if m is None:
        return
    await utils.edit_message(client, m["origin_channel_id"], m["origin_message_id"],
                             embed=ui.match_card(m), view=view)


async def close_dm(client: discord.Client, m, text: str) -> None:
    await utils.edit_message(client, m["dm_channel_id"], m["dm_message_id"],
                             embed=ui.challenge_dm_closed(m, text), view=None)


class Challenge(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="challenge", description="Challenge a player to a 1v1 (same rank or higher)")
    @app_commands.guild_only()
    @app_commands.rename(ship_class="class", map_name="map", best_of="best-of", tour_name="tour-name",
                         additional_rules="additional-rules")
    @app_commands.describe(
        opponent="The player you want to fight",
        tier="Tier",
        ship_class="Class",
        ship="Ship Category (if choose any item that item + above item is included)",
        equipment="Equipment Category (if choose any item that item + above item is included)",
        map_name="Map (Random lets the bot pick)",
        betting="War Coins each player bets. The winner takes both stakes",
        best_of="Number of rounds",
        tour_name="Tournament name",
        additional_rules="Any extra rules",
    )
    @app_commands.choices(
        tier=_choices(config.TIERS),
        ship_class=_choices(config.SHIP_CLASSES),
        ship=_plus_choices(config.SHIP_CATEGORIES),
        equipment=_plus_choices(config.EQUIPMENT_CATEGORIES),
        map_name=_choices([config.RANDOM_MAP] + config.MAPS),
        best_of=[app_commands.Choice(name=f"Best of {n}", value=n) for n in config.BEST_OF],
    )
    async def challenge(self, interaction: discord.Interaction, opponent: discord.Member,
                        tier: app_commands.Choice[str], ship_class: app_commands.Choice[str],
                        ship: app_commands.Choice[str] | None = None,
                        equipment: app_commands.Choice[str] | None = None,
                        map_name: app_commands.Choice[str] | None = None,
                        betting: app_commands.Range[int, 1, 10_000_000] | None = None,
                        best_of: app_commands.Choice[int] | None = None,
                        tour_name: app_commands.Range[str, 1, 80] | None = None,
                        additional_rules: app_commands.Range[str, 1, 500] | None = None):
        guild = interaction.guild
        me, gid = interaction.user, guild.id

        if err := utils.wrong_channel(interaction, "ch_arena"):
            await utils.say(interaction, err, "error")
            return
        if not db.get_id(gid, "ch_review") or not db.get_id(gid, "ch_results"):
            await utils.say(interaction, "The arena isn't set up yet. Ask an admin to run `/setup channels`.", "error")
            return
        if opponent.bot or opponent.id == me.id:
            await utils.say(interaction, "Pick a real opponent.", "error")
            return
        err = utils.verification_error(me, gid) or utils.verification_error(opponent, gid, you=False)
        if err:
            await utils.say(interaction, err, "error")
            return

        a = db.get_player(gid, me.id)
        b = db.get_player(gid, opponent.id)
        if a is None or a["status"] != "active":
            await utils.say(interaction, "You need to be registered and approved first. Use `/register`.", "error")
            return
        if a["banned"]:
            await utils.say(interaction, "You're banned from the arena.", "error")
            return
        if b is None or b["status"] != "active" or b["banned"]:
            await utils.say(interaction, f"{opponent.mention} isn't an active arena player.", "error")
            return
        if not can_challenge(a["rank"], b["rank"]):
            await utils.say(interaction, f"{E('decline')} **Challenge up, never down.** You're {rank_label(a['rank'])} and "
                f"{opponent.mention} is {rank_label(b['rank'])}. You can only challenge your rank or higher.", "error")
            return

        open_match = db.one(
            f"SELECT id FROM matches WHERE guild_id=? AND status IN ({','.join('?' * len(OPEN_STATUSES))}) "
            "AND ((challenger_id=? AND opponent_id=?) OR (challenger_id=? AND opponent_id=?))",
            (gid, *OPEN_STATUSES, me.id, opponent.id, opponent.id, me.id),
        )
        if open_match:
            await utils.say(interaction, f"You already have an open match with {opponent.mention} (**#{open_match['id']}**). Finish it first.", "error")
            return

        for who, member in (("You", me), (opponent.mention, opponent)):
            busy = busy_match(gid, member.id)
            if busy:
                verb = "have" if who == "You" else "has"
                await utils.say(interaction, f"{E('pending')} {who} already {verb} a match coming up or in progress "
                                             f"(**#{busy['id']}**). One match at a time: finish or cancel it first.", "error")
                return

        limit = db.get_int(gid, "pair_daily_limit")
        if limit > 0:
            played = db.one(
                "SELECT COUNT(*) AS n FROM matches WHERE guild_id=? AND created_at>? "
                "AND status IN ('accepted','submitted','judged','approved') "
                "AND ((challenger_id=? AND opponent_id=?) OR (challenger_id=? AND opponent_id=?))",
                (gid, db.now() - 86400, me.id, opponent.id, opponent.id, me.id),
            )["n"]
            if played >= limit:
                await utils.say(interaction, f"You've already played {opponent.mention} {played} time(s) in the last 24h (limit {limit}). "
                    "Try someone else.", "error")
                return

        bet = betting or 0
        if bet:
            max_bet = db.get_int(gid, "max_bet")
            if max_bet and bet > max_bet:
                await utils.say(interaction, f"The most you can bet is **{max_bet:,} WC**.", "error")
                return
            if a["coins"] < bet:
                await utils.say(interaction, f"You only have **{a['coins']:,} WC**, not enough to bet {bet:,} WC.", "error")
                return
            if b["coins"] < bet:
                await utils.say(interaction, f"{opponent.mention} only has **{b['coins']:,} WC**, not enough for a {bet:,} WC bet.", "error")
                return

        chosen_map = map_name.value if map_name else None
        if chosen_map == config.RANDOM_MAP:
            chosen_map = f"{random.choice(config.MAPS)} (random)"

        expires = db.now() + db.get_int(gid, "challenge_expiry_minutes") * 60
        cur = db.run(
            "INSERT INTO matches (guild_id, challenger_id, opponent_id, challenger_rank, opponent_rank, status, "
            "origin_channel_id, created_at, expires_at, tier, ship_class, ship_cat, equip_cat, map, best_of, "
            "tour_name, rules, bet) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (gid, me.id, opponent.id, a["rank"], b["rank"], interaction.channel_id, db.now(), expires,
             tier.value, ship_class.value, ship.value if ship else None, equipment.value if equipment else None,
             chosen_map, best_of.value if best_of else None, tour_name, additional_rules, bet),
        )
        match_id = cur.lastrowid
        m = db.get_match(match_id)
        db.add_event(match_id, me.id, "created", f"{me.id} challenged {opponent.id} · "
                     + "; ".join(f"{k}: {v}" for k, v in ui.rules_rows(m, md=False)))

        await interaction.response.send_message(
            content=f"{me.mention} ⚔️ {opponent.mention}",
            embed=ui.match_card(m), view=cancel_view(match_id),
            allowed_mentions=discord.AllowedMentions(users=[opponent]),
        )
        origin = await interaction.original_response()
        db.run("UPDATE matches SET origin_message_id=? WHERE id=?", (origin.id, match_id))

        dm = await utils.safe_dm(self.bot, opponent.id, embed=ui.challenge_dm(m, guild), view=accept_decline_view(match_id))
        if dm is not None:
            db.run("UPDATE matches SET dm_channel_id=?, dm_message_id=? WHERE id=?", (dm.channel.id, dm.id, match_id))
            await utils.say(interaction, f"{E('accept')} Challenge sent to {opponent.mention}'s DMs.", "ok")
        else:
            # DMs closed: let them answer right here instead
            view = accept_decline_view(match_id)
            view.add_item(btn("ch_cancel", match_id, "Cancel challenge", discord.ButtonStyle.secondary, E("decline")))
            await origin.edit(view=view)
            await utils.say(interaction, f"{opponent.mention} has DMs closed, so they can accept or decline from the challenge card in this channel.", "warn")


# ---------------------------------------------------------------- buttons
@handler("ch_accept")
async def accept(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or interaction.user.id != m["opponent_id"]:
        await utils.say(interaction, "Only the challenged player can accept.", "error")
        return
    if m["status"] == "pending" and m["expires_at"] < db.now():
        await utils.say(interaction, "This challenge has expired.", "error")
        return
    p = db.get_player(m["guild_id"], m["opponent_id"])
    if p is None or p["banned"]:
        await utils.say(interaction, "You can't join arena matches right now.", "error")
        return
    for uid in (m["challenger_id"], m["opponent_id"]):
        other = db.one("SELECT id FROM matches WHERE guild_id=? AND status='accepted' AND id!=? "
                       "AND (challenger_id=? OR opponent_id=?)", (m["guild_id"], match_id, uid, uid))
        if other:
            await utils.say(interaction, f"<@{uid}> is already playing match **#{other['id']}**. "
                                         "One match at a time: finish that one first.", "error")
            return

    # status change + taking both bet stakes happen together, or not at all
    try:
        with db.transaction() as c:
            changed = c.execute("UPDATE matches SET status='accepted', accepted_at=? WHERE id=? AND status='pending'",
                                (db.now(), match_id)).rowcount
            if changed:
                bets.hold(c, m)
    except bets.BetError as exc:
        await utils.say(interaction, f"{E('war_coin')} {exc}\nThe challenge stays open until it expires.", "error")
        return
    if not changed:
        await utils.say(interaction, "This challenge is no longer open.", "error")
        return

    await interaction.response.defer()  # opening the room can take a moment
    db.add_event(match_id, interaction.user.id, "accepted",
                 f"Both players staked {m['bet']:,} WC" if m["bet"] else None)
    room = await rooms.open_room(interaction.client, m)
    m = db.get_match(match_id)
    where = room.mention if room else "the server"

    if interaction.guild is None:  # answered in DMs
        await interaction.edit_original_response(embed=ui.challenge_dm_closed(
            m, f"{E('accept')} You accepted. Good luck!\nGo to {where}. The winner submits with `/result` there."), view=None)
        await refresh_match_card(interaction.client, match_id, view=None)
    else:
        await interaction.edit_original_response(embed=ui.match_card(m), view=None)
        await close_dm(interaction.client, m, f"{E('accept')} Accepted. Go to {where}.")

    bet_line = f"\n{E('war_coin')} {m['bet']:,} WC taken from each of you. Winner gets {m['bet'] * 2:,} WC." if m["bet"] else ""
    await utils.safe_dm(interaction.client, m["challenger_id"], embed=discord.Embed(
        title=f"{E('challenge')} Challenge accepted!", color=config.COLOR_OK,
        description=f"<@{m['opponent_id']}> accepted Match **#{match_id}**. Go play in {where}!\n"
                    f"Winner submits the result with `/result` and 1–5 screenshots.{bet_line}"))
    if room is None and interaction.guild is not None:
        await utils.say(interaction, "I couldn't open a match ticket (I need **Manage Channels** and **Manage Roles**). "
                                     "Play as normal and submit with `/result` in the Arena channel.", "warn")


@handler("ch_decline")
async def decline(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or interaction.user.id != m["opponent_id"]:
        await utils.say(interaction, "Only the challenged player can decline.", "error")
        return
    cur = db.run("UPDATE matches SET status='declined' WHERE id=? AND status='pending'", (match_id,))
    if cur.rowcount == 0:
        await utils.say(interaction, "This challenge is no longer open.", "error")
        return
    db.add_event(match_id, interaction.user.id, "declined")
    m = db.get_match(match_id)
    if interaction.guild is None:
        await interaction.response.edit_message(embed=ui.challenge_dm_closed(m, f"{E('decline')} You declined this challenge."), view=None)
        await refresh_match_card(interaction.client, match_id, view=None)
    else:
        await interaction.response.edit_message(embed=ui.match_card(m), view=None)
        await close_dm(interaction.client, m, f"{E('decline')} Declined.")
    await utils.safe_dm(interaction.client, m["challenger_id"],
                        embed=utils.notice(f"{E('decline')} <@{m['opponent_id']}> declined your challenge (Match #{match_id}).", "warn"))


@handler("ch_cancel")
async def cancel(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None:
        await utils.say(interaction, "Match not found.", "error")
        return
    if interaction.user.id != m["challenger_id"] and not utils.is_staff(interaction.user, m["guild_id"]):
        await utils.say(interaction, "Only the challenger can cancel.", "error")
        return
    cur = db.run("UPDATE matches SET status='cancelled' WHERE id=? AND status='pending'", (match_id,))
    if cur.rowcount == 0:
        await utils.say(interaction, "This challenge is no longer open.", "error")
        return
    db.add_event(match_id, interaction.user.id, "cancelled")
    m = db.get_match(match_id)
    await interaction.response.edit_message(embed=ui.match_card(m), view=None)
    await close_dm(interaction.client, m, f"{E('decline')} The challenger cancelled this challenge.")


async def setup(bot: commands.Bot):
    await bot.add_cog(Challenge(bot))
