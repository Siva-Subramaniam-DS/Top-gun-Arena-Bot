"""/challenge (with match rules + War Coin bet), its buttons, open-challenge requests and "Cancel match".

Direct challenge:  /challenge ... opponent:@player   ->  they Accept or Decline (Decline deletes it)
Open challenge:    /challenge ... (no opponent)       ->  anyone presses "Request to fight", the poster
                   Approves one (the match starts) or Rejects (the challenge stays open for others)
Coins:             only between players at most one rank apart. Further apart the match still counts
                   for ranks, but nobody earns coins and there's no bet (both sides are warned first).
Waiting challenges never expire. Live matches have no deadline either: a player who can't play presses
"Cancel match"; the other player agrees, or submits /result if they already won, or after
cancel_wait_hours it's cancelled anyway.
"""
import random

import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, ui, utils
from ..buttons import ReasonModal, btn, handler, make_view
from ..emojis import E, rank_label
<<<<<<< Updated upstream
from ..services import bets
from ..services.players import accept_ranks, can_challenge
=======
from ..services import bets, economy, leaderboard
from ..services.players import coin_ranks, coins_allowed
>>>>>>> Stashed changes
from . import rooms

OPEN_STATUSES = ("pending", "accepted", "submitted", "judged")
_DEFAULT = object()


def _choices(values) -> list[app_commands.Choice]:
    return [app_commands.Choice(name=str(v), value=str(v)) for v in values]


def _plus_choices(values) -> list[app_commands.Choice]:
    return [app_commands.Choice(name=f"+{v}", value=v) for v in values]


def busy_match(guild_id: int, user_id: int, exclude: int | None = None):
    """A player's match that is being played right now, if any. Challenges still waiting to be
    accepted and results waiting for staff review don't block new ones."""
    return db.one(
        "SELECT id FROM matches WHERE guild_id=? AND status='accepted' "
        "AND (challenger_id=? OR opponent_id=?) AND id!=? ORDER BY id LIMIT 1",
        (guild_id, user_id, user_id, exclude or 0),
    )


def waiting_challenge(guild_id: int, user_id: int, exclude: int | None = None):
    """The challenge this player sent that nobody has accepted yet (one at a time)."""
    return db.one(
        "SELECT id FROM matches WHERE guild_id=? AND status='pending' AND challenger_id=? AND id!=? "
        "ORDER BY id LIMIT 1", (guild_id, user_id, exclude or 0))


def pair_error(guild_id: int, a: int, b: int, *, exclude: int | None = None, include_pending: bool = True) -> str | None:
    """Same two players: one unfinished match at a time, and the daily limit."""
    statuses = OPEN_STATUSES if include_pending else OPEN_STATUSES[1:]
    open_match = db.one(
        f"SELECT id FROM matches WHERE guild_id=? AND status IN ({','.join('?' * len(statuses))}) AND id!=? "
        "AND ((challenger_id=? AND opponent_id=?) OR (challenger_id=? AND opponent_id=?))",
        (guild_id, *statuses, exclude or 0, a, b, b, a),
    )
    if open_match:
        return f"<@{a}> and <@{b}> already have an open match (**#{open_match['id']}**). Finish it first."
    limit = db.get_int(guild_id, "pair_daily_limit")
    if limit > 0:
        played = db.one(
            "SELECT COUNT(*) AS n FROM matches WHERE guild_id=? AND created_at>? "
            "AND status IN ('accepted','submitted','judged','approved') "
            "AND ((challenger_id=? AND opponent_id=?) OR (challenger_id=? AND opponent_id=?))",
            (guild_id, db.now() - 86400, a, b, b, a),
        )["n"]
        if played >= limit:
            return (f"<@{a}> and <@{b}> already played {played} time(s) in the last 24h (limit {limit}). "
                    "Try someone else.")
    return None


<<<<<<< Updated upstream
def open_ping(guild: discord.Guild, poster_rank: int) -> tuple[str | None, discord.AllowedMentions]:
    """Mention the rank roles that may accept an open challenge (or the player role if
    rank roles aren't set up)."""
    role_ids = [utils.guild_role_id(guild, config.RANK_ROLE_KEYS[t]) for t in accept_ranks(poster_rank)]
=======
def coins_short(guild_id: int, user_id: int, need: int, *, you: bool = True) -> str | None:
    """Not enough coins for a bet? Tops a broke player up first (bailout), then checks again."""
    p = db.get_player(guild_id, user_id)
    if p is None:
        return "Player not found."
    if p["coins"] < need:
        economy.bailout_now(guild_id, user_id)
        p = db.get_player(guild_id, user_id)
    if p["coins"] >= need:
        return None
    who = "You only have" if you else f"<@{user_id}> only has"
    text = f"{E('war_coin')} {who} **{p['coins']:,} WC**, not enough for a **{need:,} WC** bet."
    if (due := economy.next_bailout_at(guild_id, user_id)) and p["coins"] < db.get_int(guild_id, "min_bet"):
        text += f"\nThe next free top-up to {db.get_int(guild_id, 'min_bet'):,} WC comes {utils.ts(due)}."
    return text


def open_ping(guild: discord.Guild, poster_rank: int) -> tuple[str | None, discord.AllowedMentions]:
    """Mention the rank roles that play this poster for coins (or the player role if rank
    roles aren't set up)."""
    role_ids = [utils.guild_role_id(guild, config.RANK_ROLE_KEYS[t]) for t in coin_ranks(poster_rank)]
>>>>>>> Stashed changes
    role_ids = [r for r in role_ids if r]
    if not role_ids and (pr := utils.guild_role_id(guild, "role_player")):
        role_ids = [pr]
    if not role_ids:
        return None, discord.AllowedMentions.none()
    return (" ".join(f"<@&{r}>" for r in role_ids),
            discord.AllowedMentions(roles=[discord.Object(r) for r in role_ids], users=False, everyone=False))


<<<<<<< Updated upstream
async def withdraw_waiting(client: discord.Client, guild_id: int, user_id: int, joined: int) -> None:
    """A player joined a match: take back the challenge they were still waiting on, so nobody
    accepts it while they're busy."""
    rows = db.all_("SELECT id FROM matches WHERE guild_id=? AND status='pending' AND challenger_id=? AND id!=?",
                   (guild_id, user_id, joined))
    for r in rows:
        cur = db.run("UPDATE matches SET status='cancelled', reject_reason=? WHERE id=? AND status='pending'",
                     (f"Withdrawn: the challenger joined Match #{joined}", r["id"]))
        if not cur.rowcount:
            continue
        db.add_event(r["id"], None, "cancelled", f"Withdrawn: challenger joined Match #{joined}")
        m = db.get_match(r["id"])
        await refresh_match_card(client, m["id"], view=None)
        await close_dm(client, m, f"{E('decline')} Withdrawn: <@{user_id}> joined another match.")


=======
# ---------------------------------------------------------------- views
>>>>>>> Stashed changes
def accept_decline_view(match_id: int) -> discord.ui.View:
    return make_view(
        btn("ch_accept", match_id, "Accept", discord.ButtonStyle.success, E("accept")),
        btn("ch_decline", match_id, "Decline", discord.ButtonStyle.danger, E("decline")),
    )


def cancel_view(match_id: int) -> discord.ui.View:
    return make_view(btn("ch_cancel", match_id, "Cancel challenge", discord.ButtonStyle.secondary, E("decline")))


def open_call_view(match_id: int) -> discord.ui.View:
    return make_view(
<<<<<<< Updated upstream
        btn("ch_accept", match_id, "Accept", discord.ButtonStyle.success, E("accept")),
=======
        btn("ch_req", match_id, "Request to fight", discord.ButtonStyle.success, E("challenge")),
>>>>>>> Stashed changes
        btn("ch_cancel", match_id, "Cancel", discord.ButtonStyle.secondary, E("decline")),
    )


<<<<<<< Updated upstream
async def refresh_match_card(client: discord.Client, match_id: int, *, view=None) -> None:
=======
def request_view(request_id: int) -> discord.ui.View:
    return make_view(
        btn("rq_ok", request_id, "Approve", discord.ButtonStyle.success, E("accept")),
        btn("rq_no", request_id, "Reject", discord.ButtonStyle.danger, E("decline")),
    )


def withdraw_view(request_id: int) -> discord.ui.View:
    return make_view(btn("rq_wd", request_id, "Withdraw request", discord.ButtonStyle.secondary, E("decline")))


def live_view(match_id: int) -> discord.ui.View:
    return make_view(btn("mc_cancel", match_id, "Cancel match", discord.ButtonStyle.secondary, E("decline")))


def cancel_answer_view(match_id: int) -> discord.ui.View:
    return make_view(
        btn("mc_yes", match_id, "Agree to cancel", discord.ButtonStyle.danger, E("accept")),
        btn("mc_back", match_id, "Keep playing (take it back)", discord.ButtonStyle.secondary, E("challenge")),
    )


def card_view(m) -> discord.ui.View | None:
    """The buttons the challenge card should show for this match status."""
    if m["status"] == "pending":
        if ui.is_open_call(m):
            return open_call_view(m["id"])
        if not m["dm_message_id"]:  # opponent's DMs were closed: they answer on the card
            view = accept_decline_view(m["id"])
            view.add_item(btn("ch_cancel", m["id"], "Cancel challenge", discord.ButtonStyle.secondary, E("decline")))
            return view
        return cancel_view(m["id"])
    if m["status"] == "accepted":
        return live_view(m["id"])
    return None


async def refresh_match_card(client: discord.Client, match_id: int, *, view=_DEFAULT) -> None:
>>>>>>> Stashed changes
    """Re-render the card in the channel where the challenge was made."""
    m = db.get_match(match_id)
    if m is None:
        return
    await utils.edit_message(client, m["origin_channel_id"], m["origin_message_id"],
                             embed=ui.match_card(m), view=card_view(m) if view is _DEFAULT else view)


async def close_dm(client: discord.Client, m, text: str) -> None:
    await utils.edit_message(client, m["dm_channel_id"], m["dm_message_id"],
                             embed=ui.challenge_dm_closed(m, text), view=None)


# ---------------------------------------------------------------- open-challenge requests
def _request(request_id: int):
    return db.one("SELECT * FROM match_requests WHERE id=?", (request_id,))


async def _set_note(client: discord.Client, r, m, status: str) -> None:
    """Close the request card the poster sees, with a final status line."""
    p = db.get_player(r["guild_id"], r["user_id"])
    if p is not None:
        await utils.edit_message(client, r["note_channel_id"], r["note_message_id"],
                                 embed=ui.request_card(m, p, status), view=None)


async def close_requests(client: discord.Client, match_id: int, text: str) -> None:
    """The open challenge is gone (taken, cancelled, voided...): close every request still waiting."""
    rows = db.all_("SELECT * FROM match_requests WHERE match_id=? AND status='pending'", (match_id,))
    m = db.get_match(match_id)
    for r in rows:
        if not db.run("UPDATE match_requests SET status='closed' WHERE id=? AND status='pending'", (r["id"],)).rowcount:
            continue
        await _set_note(client, r, m, f"{E('decline')} Closed: {text}")
        await utils.safe_dm(client, r["user_id"], embed=utils.notice(
            f"{E('decline')} Your request to fight <@{m['challenger_id']}> (Match #{match_id}) is closed: {text}", "warn"))


async def drop_player_requests(client: discord.Client, guild_id: int, user_id: int, text: str,
                               *, keep_match: int | None = None) -> None:
    """Withdraw this player's requests on other people's open challenges."""
    rows = db.all_("SELECT * FROM match_requests WHERE guild_id=? AND user_id=? AND status='pending' AND match_id!=?",
                   (guild_id, user_id, keep_match or 0))
    for r in rows:
        if not db.run("UPDATE match_requests SET status='withdrawn' WHERE id=? AND status='pending'", (r["id"],)).rowcount:
            continue
        m = db.get_match(r["match_id"])
        if m is not None:
            await _set_note(client, r, m, f"{E('decline')} {text}")
            await refresh_match_card(client, m["id"])


async def withdraw_waiting(client: discord.Client, guild_id: int, user_id: int, joined: int) -> None:
    """A player joined a match: take back the challenge they were still waiting on and the requests
    they sent, so nobody picks them while they're busy."""
    rows = db.all_("SELECT id FROM matches WHERE guild_id=? AND status='pending' AND challenger_id=? AND id!=?",
                   (guild_id, user_id, joined))
    for r in rows:
        cur = db.run("UPDATE matches SET status='cancelled', reject_reason=? WHERE id=? AND status='pending'",
                     (f"Withdrawn: the challenger joined Match #{joined}", r["id"]))
        if not cur.rowcount:
            continue
        db.add_event(r["id"], None, "cancelled", f"Withdrawn: challenger joined Match #{joined}")
        m = db.get_match(r["id"])
        await refresh_match_card(client, m["id"])
        await close_dm(client, m, f"{E('decline')} Withdrawn: <@{user_id}> joined another match.")
        await close_requests(client, m["id"], f"<@{user_id}> joined another match.")
    await drop_player_requests(client, guild_id, user_id, f"<@{user_id}> joined another match (#{joined}).",
                               keep_match=joined)


def _taker_error(member: discord.abc.Snowflake, m, *, new_request: bool) -> str | None:
    """Can this player play the poster of an open challenge right now?"""
    gid = m["guild_id"]
    if member.id == m["challenger_id"]:
        return "That's your own challenge. Use **Cancel** to take it back."
    if err := utils.verification_error(member, gid):
        return err
    p = db.get_player(gid, member.id)
    if p is None or p["status"] != "active":
        return "You need to be registered and approved first. Use `/register`."
    if p["banned"]:
        return "You're banned from the arena."
    poster = db.get_player(gid, m["challenger_id"])
    if poster is None or poster["status"] != "active" or poster["banned"]:
        return "The player who posted this challenge can't play right now."
    for uid in (member.id, m["challenger_id"]):
        if busy := busy_match(gid, uid, exclude=m["id"]):
            who = "You're" if uid == member.id else f"<@{uid}> is"
            return f"{E('pending')} {who} playing match **#{busy['id']}** right now. One match at a time."
    if new_request:
        old = db.one("SELECT status FROM match_requests WHERE match_id=? AND user_id=? AND status IN ('pending','rejected') "
                     "ORDER BY status='pending' DESC LIMIT 1", (m["id"], member.id))
        if old is not None and old["status"] == "pending":
            return f"You already asked. Waiting for <@{m['challenger_id']}> to answer."
        if old is not None:
            return f"<@{m['challenger_id']}> turned down your request for this challenge. Try another one."
    if (m["bet"] or 0) and coins_allowed(p["rank"], poster["rank"]):
        if err := coins_short(gid, member.id, m["bet"], you=new_request):
            return f"{err}\nThis challenge has a **{m['bet']:,} WC** bet."
    return pair_error(gid, m["challenger_id"], member.id, exclude=m["id"], include_pending=False)


async def _start(client: discord.Client, match_id: int, actor_id: int):
    """Shared by Accept (direct) and Approve (open): open the room, tidy everything the two
    players had waiting. Returns (match, room)."""
    m = db.get_match(match_id)
    stake = (f"Both players staked {m['bet']:,} WC" if m["bet"] else
             "No coins: ranks more than one apart" if m["no_coins"] else None)
    db.add_event(match_id, actor_id, "accepted", stake)
    room = await rooms.open_room(client, m)
    m = db.get_match(match_id)
    for uid in (m["challenger_id"], m["opponent_id"]):
        await withdraw_waiting(client, m["guild_id"], uid, joined=match_id)
    await close_requests(client, match_id, f"<@{m['challenger_id']}> picked another player.")
    return m, room


def stake_line(m) -> str:
    if m["no_coins"]:
        return f"\n{E('dispute')} No coins in this match (ranks more than one apart). Ranks still move."
    if m["bet"]:
        return f"\n{E('war_coin')} {m['bet']:,} WC taken from each of you. Winner gets {m['bet'] * 2:,} WC."
    return ""


def _lock_in(c, m, opponent_id: int) -> None:
    """Inside a transaction: set ranks as they are now, decide coins / no coins, hold the bets."""
    ranks = {r["user_id"]: r["rank"] for r in c.execute(
        "SELECT user_id, rank FROM players WHERE guild_id=? AND user_id IN (?, ?)",
        (m["guild_id"], m["challenger_id"], opponent_id))}
    a_rank = ranks.get(m["challenger_id"], m["challenger_rank"])
    b_rank = ranks.get(opponent_id, m["opponent_rank"])
    no_coins = 0 if coins_allowed(a_rank, b_rank) else 1
    c.execute("UPDATE matches SET challenger_rank=?, opponent_rank=?, no_coins=?, bet=CASE WHEN ?=1 THEN 0 ELSE bet END "
              "WHERE id=?", (a_rank, b_rank, no_coins, no_coins, m["id"]))
    bets.hold(c, c.execute("SELECT * FROM matches WHERE id=?", (m["id"],)).fetchone())


# ---------------------------------------------------------------- /challenge
class NoCoinsConfirm(discord.ui.View):
    """'Levels not compatible for earning coins. Do you wish to continue?' before a direct challenge."""

    def __init__(self, owner_id: int, go):
        super().__init__(timeout=300)
        self.owner_id, self.go = owner_id, go
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await utils.say(interaction, "Only the player who used `/challenge` can answer this.", "error")
            return False
        return True

    @discord.ui.button(label="Continue (no coins)", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await self.go(interaction)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content=None, view=None, embed=utils.notice(
            f"{E('decline')} Challenge not sent.", "info"))

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.edit(view=None, embed=utils.notice(f"{E('pending')} No answer: challenge not sent.", "info"))
            except discord.HTTPException:
                pass


class Challenge(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

<<<<<<< Updated upstream
    @app_commands.command(name="challenge",
                          description="Challenge a player, or leave opponent empty for an open challenge anyone can accept")
=======
    def _check(self, member: discord.Member, opponent: discord.Member | None, betting: int | None):
        """Everything /challenge must pass. Returns (error, None) or (None, (player, opponent_player, bet, coin_match, note))."""
        gid = member.guild.id
        err = utils.verification_error(member, gid) or (
            utils.verification_error(opponent, gid, you=False) if opponent is not None else None)
        if err:
            return err, None
        a = db.get_player(gid, member.id)
        if a is None or a["status"] != "active":
            return "You need to be registered and approved first. Use `/register`.", None
        if a["banned"]:
            return "You're banned from the arena.", None
        if busy := busy_match(gid, member.id):
            return (f"{E('pending')} You're playing match **#{busy['id']}** right now. "
                    "One match at a time: finish it (or cancel it) first."), None
        if waiting := waiting_challenge(gid, member.id):
            return (f"{E('pending')} Your challenge **#{waiting['id']}** is still waiting. "
                    "Cancel it from its card first: one challenge at a time."), None

        b = None
        if opponent is not None:
            b = db.get_player(gid, opponent.id)
            if b is None or b["status"] != "active" or b["banned"]:
                return f"{opponent.mention} isn't an active arena player.", None
            if err := pair_error(gid, member.id, opponent.id):
                return err, None
            if busy := busy_match(gid, opponent.id):
                return (f"{E('pending')} {opponent.mention} is playing match **#{busy['id']}** right now. "
                        "Challenge them when it's over."), None
        coin_match = b is None or coins_allowed(a["rank"], b["rank"])

        note = ""
        min_bet, max_bet = db.get_int(gid, "min_bet"), db.get_int(gid, "max_bet")
        if not coin_match:
            bet = 0
            if betting:
                note = f"\n{E('war_coin')} Your {betting:,} WC bet was dropped: no bets in a no-coins match."
        else:
            bet = betting or (min_bet if min_bet > 0 else 0)
            if bet and bet < min_bet:
                return f"{E('war_coin')} The smallest bet is **{min_bet:,} WC**.", None
            if bet and max_bet and bet > max_bet:
                return f"{E('war_coin')} The most you can bet is **{max_bet:,} WC**.", None
            if bet:
                before = a["coins"]
                if err := coins_short(gid, member.id, bet):
                    return err, None
                a = db.get_player(gid, member.id)
                if a["coins"] > before:
                    note = f"\n{E('war_coin')} You were topped up to **{a['coins']:,} WC** so you can play."
                if b is not None and (err := coins_short(gid, opponent.id, bet, you=False)):
                    return err, None
        return None, (a, b, bet, coin_match, note)

    @app_commands.command(name="challenge",
                          description="Challenge a player, or leave opponent empty for an open challenge")
>>>>>>> Stashed changes
    @app_commands.guild_only()
    @app_commands.rename(ship_class="class", map_name="map", best_of="best-of", tour_name="tour-name",
                         additional_rules="additional-rules")
    @app_commands.describe(
        tier="Tier",
        ship_class="Class",
<<<<<<< Updated upstream
        opponent="The player you want to fight. Leave empty: open challenge, anyone your rank or lower can accept",
=======
        opponent="The player you want to fight. Leave empty: open challenge, you pick who takes it",
>>>>>>> Stashed changes
        ship="Ship Category (if choose any item that item + above item is included)",
        equipment="Equipment Category (if choose any item that item + above item is included)",
        map_name="Map (Random lets the bot pick)",
        betting="War Coins each player bets (empty = the minimum bet). The winner takes both stakes",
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
    async def challenge(self, interaction: discord.Interaction,
                        tier: app_commands.Choice[str], ship_class: app_commands.Choice[str],
                        opponent: discord.Member | None = None,
                        ship: app_commands.Choice[str] | None = None,
                        equipment: app_commands.Choice[str] | None = None,
                        map_name: app_commands.Choice[str] | None = None,
                        betting: app_commands.Range[int, 1, 10_000_000] | None = None,
                        best_of: app_commands.Choice[int] | None = None,
                        tour_name: app_commands.Range[str, 1, 80] | None = None,
                        additional_rules: app_commands.Range[str, 1, 500] | None = None):
        me = interaction.user
        if err := utils.wrong_channel(interaction, "ch_arena"):
            await utils.say(interaction, err, "error")
            return
        if not db.get_id(interaction.guild_id, "ch_review") or not db.get_id(interaction.guild_id, "ch_results"):
            await utils.say(interaction, "The arena isn't set up yet. Ask an admin to run `/setup channels`.", "error")
            return
        if opponent is not None and (opponent.bot or opponent.id == me.id):
            await utils.say(interaction, "Pick a real opponent, or leave `opponent` empty for an open challenge.", "error")
            return
<<<<<<< Updated upstream
        err = utils.verification_error(me, gid) or (
            utils.verification_error(opponent, gid, you=False) if opponent is not None else None)
=======
        err, ok = self._check(me, opponent, betting)
>>>>>>> Stashed changes
        if err:
            await utils.say(interaction, err, "error")
            return

<<<<<<< Updated upstream
        a = db.get_player(gid, me.id)
        if a is None or a["status"] != "active":
            await utils.say(interaction, "You need to be registered and approved first. Use `/register`.", "error")
            return
        if a["banned"]:
            await utils.say(interaction, "You're banned from the arena.", "error")
            return
        if busy := busy_match(gid, me.id):
            await utils.say(interaction, f"{E('pending')} You're playing match **#{busy['id']}** right now. "
                                         "One match at a time: finish it first.", "error")
            return
        if waiting := waiting_challenge(gid, me.id):
            await utils.say(interaction, f"{E('pending')} Your challenge **#{waiting['id']}** is still waiting to be "
                                         "accepted. Cancel it from its card first: one challenge at a time.", "error")
            return

        b = None
        if opponent is not None:
            b = db.get_player(gid, opponent.id)
            if b is None or b["status"] != "active" or b["banned"]:
                await utils.say(interaction, f"{opponent.mention} isn't an active arena player.", "error")
                return
            if not can_challenge(a["rank"], b["rank"]):
                await utils.say(interaction, f"{E('decline')} **Challenge up, never down.** You're {rank_label(a['rank'])} and "
                    f"{opponent.mention} is {rank_label(b['rank'])}. You can only challenge your rank or higher.", "error")
                return
            if err := pair_error(gid, me.id, opponent.id):
                await utils.say(interaction, err, "error")
                return
            if busy := busy_match(gid, opponent.id):
                await utils.say(interaction, f"{E('pending')} {opponent.mention} is playing match **#{busy['id']}** "
                                             "right now. Challenge them when it's over.", "error")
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
            if b is not None and b["coins"] < bet:
                await utils.say(interaction, f"{opponent.mention} only has **{b['coins']:,} WC**, not enough for a {bet:,} WC bet.", "error")
                return

=======
>>>>>>> Stashed changes
        chosen_map = map_name.value if map_name else None
        if chosen_map == config.RANDOM_MAP:
            chosen_map = f"{random.choice(config.MAPS)} (random)"
        opts = dict(tier=tier.value, ship_class=ship_class.value, ship=ship.value if ship else None,
                    equipment=equipment.value if equipment else None, map=chosen_map,
                    best_of=best_of.value if best_of else None, tour_name=tour_name, rules=additional_rules)

<<<<<<< Updated upstream
=======
        if ok[3]:  # coin match (or open challenge)
            await self._publish(interaction, opponent, ok, opts)
            return

        # ranks more than one apart: warn first, post only if they continue
        async def go(btn_inter: discord.Interaction):
            err2, ok2 = self._check(me, opponent, betting)
            if err2:
                await btn_inter.response.edit_message(content=None, view=None, embed=utils.notice(err2, "error"))
                return
            await self._publish(btn_inter, opponent, ok2, opts, replace=True)

        view = NoCoinsConfirm(me.id, go)
        a, b = ok[0], ok[1]
        await interaction.response.send_message(view=view, embed=utils.notice(
            f"You're {rank_label(a['rank'])} and {opponent.mention} is {rank_label(b['rank'])}.\n\n"
            f"{ui.NO_COINS_WARNING}\n\n**Do you wish to continue?** You can level up but not earn coins."
            + ok[4], "warn", title=f"{E('dispute')} Levels not compatible for earning coins"))
        view.message = await interaction.original_response()

    async def _publish(self, interaction: discord.Interaction, opponent: discord.Member | None, ok, opts: dict,
                       *, replace: bool = False) -> None:
        """Save the challenge and post its card. replace=True turns the warning message into the card."""
        a, b, bet, _coin_match, note = ok
        guild, me = interaction.guild, interaction.user
        gid = guild.id
>>>>>>> Stashed changes
        minutes = db.get_int(gid, "challenge_expiry_minutes")
        expires = db.now() + minutes * 60 if minutes > 0 else None
        cur = db.run(
            "INSERT INTO matches (guild_id, challenger_id, opponent_id, challenger_rank, opponent_rank, status, "
            "origin_channel_id, created_at, expires_at, tier, ship_class, ship_cat, equip_cat, map, best_of, "
            "tour_name, rules, bet, open_call) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (gid, me.id, opponent.id if opponent else 0, a["rank"], b["rank"] if b else a["rank"],
<<<<<<< Updated upstream
             interaction.channel_id, db.now(), expires,
             tier.value, ship_class.value, ship.value if ship else None, equipment.value if equipment else None,
             chosen_map, best_of.value if best_of else None, tour_name, additional_rules, bet, 0 if opponent else 1),
=======
             interaction.channel_id, db.now(), expires, opts["tier"], opts["ship_class"], opts["ship"],
             opts["equipment"], opts["map"], opts["best_of"], opts["tour_name"], opts["rules"], bet,
             0 if opponent else 1),
>>>>>>> Stashed changes
        )
        match_id = cur.lastrowid
        m = db.get_match(match_id)
        rules = "; ".join(f"{k}: {v}" for k, v in ui.rules_rows(m, md=False))

        if opponent is None:
            db.add_event(match_id, me.id, "created", f"{me.id} posted an open challenge · {rules}")
            ping, allowed = open_ping(guild, a["rank"])
            await interaction.response.send_message(content=ping, embed=ui.match_card(m),
                                                    view=open_call_view(match_id), allowed_mentions=allowed)
            origin = await interaction.original_response()
            db.run("UPDATE matches SET origin_message_id=? WHERE id=?", (origin.id, match_id))
<<<<<<< Updated upstream
            return

        db.add_event(match_id, me.id, "created", f"{me.id} challenged {opponent.id} · {rules}")
        await interaction.response.send_message(
            content=f"{me.mention} ⚔️ {opponent.mention}",
            embed=ui.match_card(m), view=cancel_view(match_id),
            allowed_mentions=discord.AllowedMentions(users=[opponent]),
        )
        origin = await interaction.original_response()
=======
            if note:
                await utils.say(interaction, note.strip(), "info")
            return

        db.add_event(match_id, me.id, "created", f"{me.id} challenged {opponent.id} · {rules}")
        if replace:  # the "do you wish to continue?" message becomes the card
            await interaction.response.edit_message(content=f"{me.mention} ⚔️ {opponent.mention}",
                                                    embed=ui.match_card(m), view=cancel_view(match_id))
            origin = interaction.message
        else:
            await interaction.response.send_message(
                content=f"{me.mention} ⚔️ {opponent.mention}",
                embed=ui.match_card(m), view=cancel_view(match_id),
                allowed_mentions=discord.AllowedMentions(users=[opponent]),
            )
            origin = await interaction.original_response()
>>>>>>> Stashed changes
        db.run("UPDATE matches SET origin_message_id=? WHERE id=?", (origin.id, match_id))

        dm = await utils.safe_dm(self.bot, opponent.id, embed=ui.challenge_dm(m, guild), view=accept_decline_view(match_id))
        if dm is not None:
            db.run("UPDATE matches SET dm_channel_id=?, dm_message_id=? WHERE id=?", (dm.channel.id, dm.id, match_id))
            await utils.say(interaction, f"{E('accept')} Challenge sent to {opponent.mention}'s DMs.{note}", "ok")
        else:
            # DMs closed: let them answer right here instead
            await origin.edit(view=card_view(db.get_match(match_id)))
            await utils.say(interaction, f"{opponent.mention} has DMs closed, so they can accept or decline from the "
                                         f"challenge card in this channel.{note}", "warn")


<<<<<<< Updated upstream
# ---------------------------------------------------------------- buttons
def _open_accept_error(member: discord.abc.User, m) -> str | None:
    """Can this player take an open challenge? Same rules as a direct challenge, the other way round."""
    gid = m["guild_id"]
    if member.id == m["challenger_id"]:
        return "That's your own challenge. Use **Cancel** to take it back."
    if err := utils.verification_error(member, gid):
        return err
    p = db.get_player(gid, member.id)
    if p is None or p["status"] != "active":
        return "You need to be registered and approved first. Use `/register`."
    if p["banned"]:
        return "You're banned from the arena."
    poster = db.get_player(gid, m["challenger_id"])
    if poster is None or poster["status"] != "active" or poster["banned"]:
        return "The player who posted this challenge can't play right now."
    if not can_challenge(p["rank"], poster["rank"]):
        return (f"{E('decline')} **Challenge up, never down.** This challenge is for "
                f"{ui.allowed_ranks_text(poster['rank'])} and you're {rank_label(p['rank'])}.")
    if (m["bet"] or 0) > p["coins"]:
        return f"{E('war_coin')} This challenge has a **{m['bet']:,} WC** bet and you only have **{p['coins']:,} WC**."
    return pair_error(gid, m["challenger_id"], member.id, exclude=m["id"], include_pending=False)


=======
# ---------------------------------------------------------------- direct challenge: Accept / Decline
>>>>>>> Stashed changes
@handler("ch_accept")
async def accept(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None:
        await utils.say(interaction, "Match not found.", "error")
        return
<<<<<<< Updated upstream
    is_open = ui.is_open_call(m)
    if m["open_call"] and not is_open:
        await utils.say(interaction, "This challenge is no longer open. Someone else may have taken it.", "error")
        return
    if not is_open and interaction.user.id != m["opponent_id"]:
=======
    if m["open_call"]:  # cards posted before requests existed
        await request_fight(interaction, match_id)
        return
    if interaction.user.id != m["opponent_id"]:
>>>>>>> Stashed changes
        await utils.say(interaction, "Only the challenged player can accept.", "error")
        return
    if m["status"] != "pending":
        await utils.say(interaction, "This challenge is no longer open.", "error")
        return
    if m["expires_at"] and m["expires_at"] < db.now():
        await utils.say(interaction, "This challenge has expired.", "error")
        return
<<<<<<< Updated upstream
    if is_open:
        if err := _open_accept_error(interaction.user, m):
            await utils.say(interaction, err, "error")
            return
    else:
        p = db.get_player(m["guild_id"], m["opponent_id"])
        if p is None or p["banned"]:
            await utils.say(interaction, "You can't join arena matches right now.", "error")
            return
    for uid in (m["challenger_id"], interaction.user.id):
        other = busy_match(m["guild_id"], uid, exclude=match_id)
        if other:
=======
    p = db.get_player(m["guild_id"], m["opponent_id"])
    if p is None or p["status"] != "active" or p["banned"]:
        await utils.say(interaction, "You can't join arena matches right now.", "error")
        return
    for uid in (m["challenger_id"], m["opponent_id"]):
        if other := busy_match(m["guild_id"], uid, exclude=match_id):
>>>>>>> Stashed changes
            await utils.say(interaction, f"<@{uid}> is already playing match **#{other['id']}**. "
                                         "One match at a time: finish that one first.", "error")
            return
    if m["bet"]:
        for uid in (m["opponent_id"], m["challenger_id"]):
            if err := coins_short(m["guild_id"], uid, m["bet"], you=uid == interaction.user.id):
                await utils.say(interaction, f"{err}\nThe challenge stays open.", "error")
                return

    # status change + taking both bet stakes happen together, or not at all
    try:
        with db.transaction() as c:
            if is_open:
                ranks = {r["user_id"]: r["rank"] for r in c.execute(
                    "SELECT user_id, rank FROM players WHERE guild_id=? AND user_id IN (?, ?)",
                    (m["guild_id"], m["challenger_id"], interaction.user.id))}
                changed = c.execute(
                    "UPDATE matches SET status='accepted', accepted_at=?, opponent_id=?, opponent_rank=?, "
                    "challenger_rank=? WHERE id=? AND status='pending' AND opponent_id=0",
                    (db.now(), interaction.user.id, ranks.get(interaction.user.id, m["opponent_rank"]),
                     ranks.get(m["challenger_id"], m["challenger_rank"]), match_id)).rowcount
            else:
                changed = c.execute("UPDATE matches SET status='accepted', accepted_at=? WHERE id=? AND status='pending'",
                                    (db.now(), match_id)).rowcount
            if changed:
<<<<<<< Updated upstream
                bets.hold(c, c.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone())
=======
                _lock_in(c, m, m["opponent_id"])
>>>>>>> Stashed changes
    except bets.BetError as exc:
        await utils.say(interaction, f"{E('war_coin')} {exc}\nThe challenge stays open.", "error")
        return
    if not changed:
        await utils.say(interaction, "This challenge is no longer open. Someone else may have taken it.", "error")
        return

    await interaction.response.defer()  # opening the room can take a moment
<<<<<<< Updated upstream
    db.add_event(match_id, interaction.user.id, "accepted",
                 f"Both players staked {m['bet']:,} WC" if m["bet"] else None)
    m = db.get_match(match_id)
    room = await rooms.open_room(interaction.client, m)
    m = db.get_match(match_id)
    for uid in (m["challenger_id"], m["opponent_id"]):
        await withdraw_waiting(interaction.client, m["guild_id"], uid, joined=match_id)
=======
    m, room = await _start(interaction.client, match_id, interaction.user.id)
>>>>>>> Stashed changes
    where = room.mention if room else "the server"

    if interaction.guild is None:  # answered in DMs
        await interaction.edit_original_response(embed=ui.challenge_dm_closed(
            m, f"{E('accept')} You accepted. Good luck!\nGo to {where}. The winner submits with `/result` there."
               + stake_line(m)), view=None)
        await refresh_match_card(interaction.client, match_id)
    else:
        await interaction.edit_original_response(embed=ui.match_card(m), view=card_view(m))
        await close_dm(interaction.client, m, f"{E('accept')} Accepted. Go to {where}.")

    await utils.safe_dm(interaction.client, m["challenger_id"], embed=discord.Embed(
        title=f"{E('challenge')} Challenge accepted!", color=config.COLOR_OK,
        description=f"<@{m['opponent_id']}> accepted Match **#{match_id}**. Go play in {where}!\n"
                    f"Winner submits the result with `/result` and 1–5 screenshots.{stake_line(m)}"))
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
        await refresh_match_card(interaction.client, match_id)
    else:
        await interaction.response.edit_message(embed=ui.match_card(m), view=None)
        await close_dm(interaction.client, m, f"{E('decline')} Declined.")
    await utils.safe_dm(interaction.client, m["challenger_id"], embed=utils.notice(
        f"{E('decline')} <@{m['opponent_id']}> declined your challenge (Match #{match_id}). It was deleted, "
        "so you can send a new one.", "warn"))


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
    await close_requests(interaction.client, match_id, "the challenge was cancelled.")


# ---------------------------------------------------------------- open challenge: Request / Approve / Reject
@handler("ch_req")
async def request_fight(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or not ui.is_open_call(m) or m["status"] != "pending":
        await utils.say(interaction, "This challenge is no longer open. Someone else may have taken it.", "error")
        return
    if m["expires_at"] and m["expires_at"] < db.now():
        await utils.say(interaction, "This challenge has expired.", "error")
        return
    if err := _taker_error(interaction.user, m, new_request=True):
        await utils.say(interaction, err, "error")
        return

    cur = db.run("INSERT INTO match_requests (match_id, guild_id, user_id, status, created_at) VALUES (?, ?, ?, 'pending', ?)",
                 (match_id, m["guild_id"], interaction.user.id, db.now()))
    rid = cur.lastrowid
    p = db.get_player(m["guild_id"], interaction.user.id)
    poster = db.get_player(m["guild_id"], m["challenger_id"])
    coin_match = coins_allowed(p["rank"], poster["rank"])
    db.add_event(match_id, interaction.user.id, "requested", None if coin_match else "No coins: ranks more than one apart")

    # the poster decides: in DMs, or on a card in this channel if their DMs are closed
    note = await utils.safe_dm(interaction.client, m["challenger_id"], embed=ui.request_card(m, p),
                               view=request_view(rid))
    here = note is None
    if here:
        await interaction.response.send_message(
            content=f"<@{m['challenger_id']}>", embed=ui.request_card(m, p), view=request_view(rid),
            allowed_mentions=discord.AllowedMentions(users=[discord.Object(m["challenger_id"])]))
        note = await interaction.original_response()
    db.run("UPDATE match_requests SET note_channel_id=?, note_message_id=? WHERE id=?", (note.channel.id, note.id, rid))
    await refresh_match_card(interaction.client, match_id)

    text = (f"{interaction.user.mention} asked to take Match **#{match_id}**. <@{m['challenger_id']}> picks who plays."
            + ("" if coin_match else f"\n{ui.NO_COINS_WARNING}")
            + ("" if here else f"\n<@{m['challenger_id']}> got your request in their DMs."))
    embed = utils.notice(text, "ok", title=f"{E('challenge')} Request sent")
    if here:
        await interaction.followup.send(embed=embed, view=withdraw_view(rid), allowed_mentions=discord.AllowedMentions.none())
    else:
        await interaction.response.send_message(embed=embed, view=withdraw_view(rid),
                                                allowed_mentions=discord.AllowedMentions.none())


async def _request_guard(interaction: discord.Interaction, request_id: int, *, poster: bool):
    r = _request(request_id)
    m = db.get_match(r["match_id"]) if r else None
    if r is None or m is None:
        await utils.say(interaction, "Request not found.", "error")
        return None, None
    if poster and interaction.user.id != m["challenger_id"]:
        await utils.say(interaction, "Only the player who posted the challenge can answer requests.", "error")
        return None, None
    if not poster and interaction.user.id != r["user_id"]:
        await utils.say(interaction, "Only the player who asked can withdraw this request.", "error")
        return None, None
    if r["status"] != "pending":
        await utils.say(interaction, "This request was already answered.", "error")
        return None, None
    return r, m


class _Gone(Exception):
    pass


@handler("rq_ok")
async def approve_request(interaction: discord.Interaction, request_id: int):
    r, m = await _request_guard(interaction, request_id, poster=True)
    if r is None:
        return
    if not ui.is_open_call(m) or m["status"] != "pending":
        await utils.say(interaction, "Your challenge is no longer open.", "error")
        return
    guild = interaction.client.get_guild(m["guild_id"])
    member = (await utils.get_member(guild, r["user_id"]) if guild else None) or discord.Object(r["user_id"])
    if err := _taker_error(member, m, new_request=False):
        await utils.say(interaction, f"{err}\nThe request stays: answer it again later, or reject it.", "error")
        return
    if m["bet"]:
        poster = db.get_player(m["guild_id"], m["challenger_id"])
        taker = db.get_player(m["guild_id"], r["user_id"])
        if coins_allowed(poster["rank"], taker["rank"]) and (err := coins_short(m["guild_id"], m["challenger_id"], m["bet"])):
            await utils.say(interaction, err, "error")
            return

    try:
        with db.transaction() as c:
            if not c.execute("UPDATE matches SET status='accepted', accepted_at=?, opponent_id=? "
                             "WHERE id=? AND status='pending' AND opponent_id=0",
                             (db.now(), r["user_id"], m["id"])).rowcount:
                raise _Gone
            if not c.execute("UPDATE match_requests SET status='approved' WHERE id=? AND status='pending'",
                             (request_id,)).rowcount:
                raise _Gone
            _lock_in(c, m, r["user_id"])
    except _Gone:
        await utils.say(interaction, "This changed while you were answering. Try again.", "error")
        return
    except bets.BetError as exc:
        await utils.say(interaction, f"{E('war_coin')} {exc}\nYour challenge stays open.", "error")
        return

    await interaction.response.defer()
    m, room = await _start(interaction.client, m["id"], interaction.user.id)
    where = room.mention if room else "the server"
    p = db.get_player(m["guild_id"], r["user_id"])
    await interaction.edit_original_response(content=None, view=None, embed=ui.request_card(
        m, p, f"{E('accept')} **Approved.** The match is on: go to {where}.{stake_line(m)}"))
    await refresh_match_card(interaction.client, m["id"])
    await utils.safe_dm(interaction.client, r["user_id"], embed=discord.Embed(
        title=f"{E('challenge')} Request approved!", color=config.COLOR_OK,
        description=f"<@{m['challenger_id']}> picked you for Match **#{m['id']}**. Go play in {where}!\n"
                    f"Winner submits the result with `/result` and 1–5 screenshots.{stake_line(m)}"))
    if room is None and interaction.guild is not None:
        await utils.say(interaction, "I couldn't open a match ticket (I need **Manage Channels** and **Manage Roles**). "
                                     "Play as normal and submit with `/result` in the Arena channel.", "warn")


@handler("rq_no")
async def reject_request(interaction: discord.Interaction, request_id: int):
    r, m = await _request_guard(interaction, request_id, poster=True)
    if r is None:
        return
    if not db.run("UPDATE match_requests SET status='rejected' WHERE id=? AND status='pending'", (request_id,)).rowcount:
        await utils.say(interaction, "This request was already answered.", "error")
        return
    db.add_event(m["id"], interaction.user.id, "request_rejected", str(r["user_id"]))
    p = db.get_player(m["guild_id"], r["user_id"])
    still_open = m["status"] == "pending"
    if p is not None:
        await interaction.response.edit_message(content=None, view=None, embed=ui.request_card(
            m, p, f"{E('decline')} **Rejected.**" + (" Your challenge stays open for others." if still_open else "")))
    else:
        await interaction.response.edit_message(view=None)
    await refresh_match_card(interaction.client, m["id"])
    await utils.safe_dm(interaction.client, r["user_id"], embed=utils.notice(
        f"{E('decline')} <@{m['challenger_id']}> turned down your request for Match **#{m['id']}**."
        + (" The challenge stays open for other players. Look for another one in the Arena channel!" if still_open else ""),
        "warn"))


@handler("rq_wd")
async def withdraw_request(interaction: discord.Interaction, request_id: int):
    r, m = await _request_guard(interaction, request_id, poster=False)
    if r is None:
        return
    if not db.run("UPDATE match_requests SET status='withdrawn' WHERE id=? AND status='pending'", (request_id,)).rowcount:
        await utils.say(interaction, "This request was already answered.", "error")
        return
    db.add_event(m["id"], interaction.user.id, "request_withdrawn")
    await interaction.response.edit_message(view=None, embed=utils.notice(
        f"{interaction.user.mention} withdrew their request for Match **#{m['id']}**.", "info"))
    await _set_note(interaction.client, r, m, f"{E('decline')} <@{r['user_id']}> withdrew this request.")
    await refresh_match_card(interaction.client, m["id"])


# ---------------------------------------------------------------- live match: Cancel match
async def cancel_live_match(client: discord.Client, match_id: int, how: str, actor_id: int | None) -> bool:
    """Cancel an accepted match that has a cancel request. Refunds bets. False if it already changed."""
    cur = db.run("UPDATE matches SET status='cancelled', reject_reason=? WHERE id=? AND status='accepted' "
                 "AND cancel_req_by IS NOT NULL", (f"Cancelled: {how}", match_id))
    if not cur.rowcount:
        return False
    db.add_event(match_id, actor_id, "cancelled", how)
    refunded = bets.refund(match_id, actor_id)
    if refunded:
        db.add_event(match_id, None, "bet_refunded", f"{refunded:,} WC back to each player")
    m = db.get_match(match_id)
    money = f"\n{E('war_coin')} {refunded:,} WC bet refunded to both players." if refunded else ""
    await refresh_match_card(client, match_id)
    await rooms.ask_to_close(client, m, f"{E('decline')} Match cancelled: {how}. No result, no coins.{money}")
    for uid in (m["challenger_id"], m["opponent_id"]):
        await utils.safe_dm(client, uid, embed=utils.notice(
            f"{E('decline')} Match **#{match_id}** was cancelled: {how}.{money}\nYou're free to start a new challenge.", "warn"))
    guild = client.get_guild(m["guild_id"])
    if guild is not None:
        await utils.log_event(guild, f"{E('decline')} Match #{match_id} cancelled: {how}")
        if refunded:
            await leaderboard.refresh(guild)
    return True


def _other(m, uid: int) -> int:
    return m["opponent_id"] if uid == m["challenger_id"] else m["challenger_id"]


@handler("mc_cancel")
async def ask_cancel(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None:
        await utils.say(interaction, "Match not found.", "error")
        return
    uid = interaction.user.id
    if uid not in (m["challenger_id"], m["opponent_id"]):
        extra = " Staff can use `/admin void`." if utils.is_staff(interaction.user, m["guild_id"]) else ""
        await utils.say(interaction, f"Only the two players can cancel this match.{extra}", "error")
        return
    if m["status"] != "accepted":
        await utils.say(interaction, "Only a live match can be cancelled. Once a result is submitted it's up to the "
                                     "Judges (the loser can Dispute).", "error")
        return
    if m["cancel_req_by"] == uid:
        await utils.say(interaction, "You already asked to cancel. Waiting for the other player.", "error")
        return
    if m["cancel_req_by"]:  # the other player asked first: pressing Cancel too = agreeing
        await interaction.response.defer()
        await cancel_live_match(interaction.client, match_id, "both players agreed", uid)
        return

    async def done(inter: discord.Interaction, reason: str):
        cur = db.run("UPDATE matches SET cancel_req_by=?, cancel_req_at=?, cancel_reason=? "
                     "WHERE id=? AND status='accepted' AND cancel_req_by IS NULL",
                     (inter.user.id, db.now(), reason or None, match_id))
        if not cur.rowcount:
            await utils.say(inter, "This match changed. Look at the latest message in the ticket.", "error")
            return
        db.add_event(match_id, inter.user.id, "cancel_requested", reason or None)
        m2 = db.get_match(match_id)
        other = _other(m2, inter.user.id)
        title = f"{E('decline')} Cancel request · Match #{match_id}"
        embed = utils.notice(ui.cancel_request_text(m2), "warn", title=title)
        mention = discord.AllowedMentions(users=[discord.Object(other)])
        await inter.response.send_message(content=f"<@{other}>", embed=embed, view=cancel_answer_view(match_id),
                                          allowed_mentions=mention)
        posted = await inter.original_response()
        if m2["room_channel_id"] and inter.channel_id != m2["room_channel_id"]:
            await rooms.post(inter.client, m2, content=f"<@{other}>", embed=embed,
                             view=cancel_answer_view(match_id), allowed_mentions=mention)
        await utils.safe_dm(inter.client, other, view=cancel_answer_view(match_id), embed=utils.notice(
            ui.cancel_request_text(m2) + f"\n\n{posted.jump_url}", "warn", title=title))
        await refresh_match_card(inter.client, match_id)

    await interaction.response.send_modal(ReasonModal(
        f"Cancel Match #{match_id}", "Why? (optional, the other player sees it)", done, required=False,
        placeholder="e.g. our schedules don't line up"))


@handler("mc_yes")
async def agree_cancel(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or m["status"] != "accepted" or not m["cancel_req_by"]:
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return
    if interaction.user.id != _other(m, m["cancel_req_by"]):
        await utils.say(interaction, "Only the other player can agree to cancel.", "error")
        return
    await interaction.response.edit_message(view=None)
    await cancel_live_match(interaction.client, match_id, "both players agreed", interaction.user.id)


@handler("mc_back")
async def take_back_cancel(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or m["status"] != "accepted" or not m["cancel_req_by"]:
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return
    if interaction.user.id != m["cancel_req_by"]:
        await utils.say(interaction, "Only the player who asked to cancel can take it back.", "error")
        return
    cur = db.run("UPDATE matches SET cancel_req_by=NULL, cancel_req_at=NULL, cancel_reason=NULL "
                 "WHERE id=? AND status='accepted' AND cancel_req_by=?", (match_id, interaction.user.id))
    if not cur.rowcount:
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return
    db.add_event(match_id, interaction.user.id, "cancel_withdrawn")
    await interaction.response.edit_message(view=None, embed=utils.notice(
        f"{interaction.user.mention} took back the cancel request. Match **#{match_id}** is still on.", "ok"))
    await refresh_match_card(interaction.client, match_id)
    await utils.safe_dm(interaction.client, _other(m, interaction.user.id), embed=utils.notice(
        f"<@{interaction.user.id}> took back their cancel request. Match **#{match_id}** is still on.", "info"))


async def setup(bot: commands.Bot):
    await bot.add_cog(Challenge(bot))
