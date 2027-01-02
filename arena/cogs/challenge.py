"""/challenge (with match rules + War Coin bet), its buttons, open-challenge requests and "Cancel match".

Direct challenge:  /challenge ... opponent:@player   ->  they Accept or Decline (Decline deletes it)
Open challenge:    /challenge ... (no opponent)       ->  anyone presses "Request to fight", the poster
                   Approves one (the match starts) or Rejects (the challenge stays open for others)
Coins:             any two players can bet, whatever their ranks (players.COIN_RANK_GAP = None). With a
                   gap set, players further apart still play for ranks, but with no coins and no bet.
Daily limit:       each player plays at most player_daily_limit matches a day (server time).
Waiting challenges close by themselves after challenge_expiry_minutes (Topgun: 1 hour, tasks.py). Live matches have no deadline either: a player who can't play presses
"Cancel match" in the ticket; the Judges are pinged and a Judge (or Organizer) confirms it (bets refunded, ticket closed), and the
challenge is posted again as an open challenge for the other player.
"""
import logging
import random

import discord
from discord import app_commands
from discord.ext import commands

from .. import brand, config, db, ladder, ui, utils
from ..buttons import ReasonModal, btn, handler, make_view
from ..emojis import E, rank_label
from ..services import bets, economy, leaderboard
from ..services.players import coin_ranks, coins_allowed
from . import rooms

log = logging.getLogger("arena.challenge")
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


PLAYED_STATUSES = ("accepted", "submitted", "judged", "approved")  # cancelled / voided matches don't count


def played_today(guild_id: int, user_id: int, exclude: int | None = None) -> int:
    """Matches this player started today (server time)."""
    start, _ = utils.day_bounds(guild_id)
    return db.one(
        f"SELECT COUNT(*) AS n FROM matches WHERE guild_id=? AND id!=? "
        f"AND status IN ({','.join('?' * len(PLAYED_STATUSES))}) AND (challenger_id=? OR opponent_id=?) "
        "AND COALESCE(started_at, accepted_at) >= ?",
        (guild_id, exclude or 0, *PLAYED_STATUSES, user_id, user_id, start))["n"]


def daily_error(guild_id: int, user_id: int, *, you: bool = True, exclude: int | None = None) -> str | None:
    """Each player plays at most player_daily_limit matches a day."""
    limit = db.get_int(guild_id, "player_daily_limit")
    if limit <= 0:
        return None
    played = played_today(guild_id, user_id, exclude)
    if played < limit:
        return None
    who = "You've" if you else f"<@{user_id}> has"
    _, reset = utils.day_bounds(guild_id)
    return (f"{E('pending')} {who} already played **{played}** match{'es' if played != 1 else ''} today "
            f"(limit **{limit}** a day). New matches open {utils.ts(reset)}.")


def coins_short(guild_id: int, user_id: int, need: int, *, you: bool = True) -> str | None:
    """Not enough coins for a bet? Says so, and points a broke player to /daily."""
    p = db.get_player(guild_id, user_id)
    if p is None:
        return "Player not found."
    if p["coins"] >= need:
        return None
    who = "You only have" if you else f"<@{user_id}> only has"
    text = f"{E('war_coin')} {who} **{p['coins']:,} WC**, not enough for a **{need:,} WC** bet."
    if hint := economy.daily_hint(guild_id, user_id):
        text += "\n" + (hint if you else "They can use `/daily` for free coins.")
    return text


def open_ping(guild: discord.Guild, poster_rank: int) -> tuple[str | None, discord.AllowedMentions]:
    """Mention the rank roles that play this poster for coins, or the player role when every rank
    can (or rank roles aren't set up)."""
    ids = ladder.role_ids(guild.id)
    tiers = sorted(coin_ranks(guild.id, poster_rank), reverse=True)
    player_role = utils.guild_role_id(guild, "role_player")
    if len(tiers) >= ladder.count(guild.id) and player_role:  # every rank: one ping instead of all of them
        role_ids = [player_role]
    else:
        role_ids = [r for r in (ids.get(t) for t in tiers) if r and guild.get_role(r) is not None]
        if not role_ids and player_role:
            role_ids = [player_role]
    if not role_ids:
        return None, discord.AllowedMentions.none()
    return (" ".join(f"<@&{r}>" for r in role_ids),
            discord.AllowedMentions(roles=[discord.Object(r) for r in role_ids], users=False, everyone=False))


# ---------------------------------------------------------------- views
def accept_decline_view(match_id: int) -> discord.ui.View:
    return make_view(
        btn("ch_accept", match_id, "Accept", discord.ButtonStyle.success, E("accept")),
        btn("ch_decline", match_id, "Decline", discord.ButtonStyle.danger, E("decline")),
    )


def cancel_view(match_id: int) -> discord.ui.View:
    return make_view(btn("ch_cancel", match_id, "Cancel challenge", discord.ButtonStyle.secondary, E("decline")))


def open_call_view(match_id: int) -> discord.ui.View:
    return make_view(
        btn("ch_req", match_id, "Request to fight", discord.ButtonStyle.success, E("challenge")),
        btn("ch_cancel", match_id, "Cancel", discord.ButtonStyle.secondary, E("decline")),
    )


def request_view(request_id: int) -> discord.ui.View:
    return make_view(
        btn("rq_ok", request_id, "Approve", discord.ButtonStyle.success, E("accept")),
        btn("rq_no", request_id, "Reject", discord.ButtonStyle.danger, E("decline")),
    )


def withdraw_view(request_id: int) -> discord.ui.View:
    return make_view(btn("rq_wd", request_id, "Withdraw request", discord.ButtonStyle.secondary, E("decline")))


def live_view(match_id: int) -> discord.ui.View:
    return make_view(btn("mc_cancel", match_id, "Cancel match", discord.ButtonStyle.secondary, E("decline")))


def cancel_org_view(match_id: int) -> discord.ui.View:
    """Under a cancel request: a Judge (or Organizer) decides, the player who asked can take it back."""
    return make_view(
        btn("mc_okc", match_id, "Confirm cancel", discord.ButtonStyle.danger, E("accept")),
        btn("mc_keep", match_id, "Keep match", discord.ButtonStyle.success, E("challenge")),
        btn("mc_back", match_id, "Take back (player)", discord.ButtonStyle.secondary, E("decline")),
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
    """Re-render the card in the channel where the challenge was made."""
    m = db.get_match(match_id)
    if m is None:
        return
    card = await utils.fetch_message(client, m["origin_channel_id"], m["origin_message_id"])
    if card is None:
        if m["origin_message_id"]:
            log.warning("Couldn't update the card for Match #%s (deleted, or no Read Message History in <#%s>)",
                        match_id, m["origin_channel_id"])
        return
    try:
        await card.edit(embed=ui.match_card(m), view=card_view(m) if view is _DEFAULT else view)
    except discord.HTTPException as exc:
        log.warning("Couldn't update the card for Match #%s: %s", match_id, exc)


def why_closed(m) -> str:
    """Why nobody can answer this challenge anymore, in words (with the reason the bot saved)."""
    status, reason = m["status"], m["reject_reason"]
    if status == "declined":
        return f"<@{m['opponent_id']}> declined it"
    if status == "cancelled":
        return f"it was cancelled ({reason})" if reason else "it was cancelled"
    if status == "void":
        return f"staff voided it ({reason})" if reason else "staff voided it"
    if status == "expired":
        return f"it expired ({reason})" if reason else "it expired"
    if status == "approved":
        return "the match is already finished"
    return "it was already accepted and the match is on"


async def not_open(interaction: discord.Interaction, m) -> None:
    """A button on an out-of-date card: bring the card up to date, then say why it's closed."""
    why = why_closed(m)
    try:
        if interaction.guild is None:
            await interaction.response.edit_message(embed=ui.challenge_dm_closed(m, f"{E('decline')} Closed: {why}."),
                                                    view=None)
        else:
            await interaction.response.edit_message(embed=ui.match_card(m), view=card_view(m))
    except discord.HTTPException as exc:
        log.info("Couldn't refresh the card for Match #%s: %s", m["id"], exc)
    await utils.say(interaction, f"Match **#{m['id']}** is no longer open: {why}.", "error")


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
    for uid in (member.id, m["challenger_id"]):
        if err := daily_error(gid, uid, you=uid == member.id and new_request, exclude=m["id"]):
            return err
    if new_request:
        old = db.one("SELECT status FROM match_requests WHERE match_id=? AND user_id=? AND status IN ('pending','rejected','blocked') "
                     "ORDER BY status='pending' DESC LIMIT 1", (m["id"], member.id))
        if old is not None and old["status"] == "pending":
            return f"You already asked. Waiting for <@{m['challenger_id']}> to answer."
        if old is not None and old["status"] == "blocked":
            return (f"You cancelled your last match with <@{m['challenger_id']}>, so you can't take this challenge. "
                    "Look for another one.")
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
    c.execute("UPDATE matches SET challenger_rank=?, opponent_rank=?, no_coins=?, bet=CASE WHEN ?=1 THEN 0 ELSE bet END, "
              "started_at=? WHERE id=?", (a_rank, b_rank, no_coins, no_coins, db.now(), m["id"]))
    bets.hold(c, c.execute("SELECT * FROM matches WHERE id=?", (m["id"],)).fetchone())


# ---------------------------------------------------------------- /challenge
class NoCoinsConfirm(discord.ui.View):
    """'Levels not compatible for earning coins. Do you wish to continue?' before a direct challenge."""

    def __init__(self, owner_id: int, go):
        super().__init__(timeout=300)
        self.owner_id, self.go = owner_id, go
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        brand.use(interaction.guild_id)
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
        if err := daily_error(gid, member.id):
            return err, None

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
            if err := daily_error(gid, opponent.id, you=False):
                return err, None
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
                if err := coins_short(gid, member.id, bet):
                    return err, None
                if b is not None and (err := coins_short(gid, opponent.id, bet, you=False)):
                    return err, None
        return None, (a, b, bet, coin_match, note)

    @app_commands.command(name="challenge",
                          description="Challenge a player, or leave opponent empty for an open challenge")
    @app_commands.guild_only()
    @app_commands.rename(ship_class="class", map_name="map", best_of="best-of", tour_name="tour-name",
                         additional_rules="additional-rules")
    @app_commands.describe(
        tier="Tier",
        ship_class="Class",
        opponent="The player you want to fight. Leave empty: open challenge, you pick who takes it",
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
        if err := utils.not_ready_text(interaction.guild):
            await utils.say(interaction, err, "error")
            return
        if opponent is not None and (opponent.bot or opponent.id == me.id):
            await utils.say(interaction, "Pick a real opponent, or leave `opponent` empty for an open challenge.", "error")
            return
        err, ok = self._check(me, opponent, betting)
        if err:
            await utils.say(interaction, err, "error")
            return

        chosen_map = map_name.value if map_name else None
        if chosen_map == config.RANDOM_MAP:
            chosen_map = f"{random.choice(config.MAPS)} (random)"
        opts = dict(tier=tier.value, ship_class=ship_class.value, ship=ship.value if ship else None,
                    equipment=equipment.value if equipment else None, map=chosen_map,
                    best_of=best_of.value if best_of else None, tour_name=tour_name, rules=additional_rules)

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
            f"You're {rank_label(interaction.guild_id, a['rank'])} and {opponent.mention} is "
            f"{rank_label(interaction.guild_id, b['rank'])}.\n\n"
            f"{ui.NO_COINS_WARNING}\n\n**Do you wish to continue?** You can level up but not earn coins."
            + ok[4], "warn", title=f"{E('dispute')} Levels not compatible for earning coins"))
        view.message = await interaction.original_response()

    async def _publish(self, interaction: discord.Interaction, opponent: discord.Member | None, ok, opts: dict,
                       *, replace: bool = False) -> None:
        """Save the challenge and post its card. replace=True turns the warning message into the card."""
        a, b, bet, _coin_match, note = ok
        guild, me = interaction.guild, interaction.user
        gid = guild.id
        minutes = db.get_int(gid, "challenge_expiry_minutes")
        expires = db.now() + minutes * 60 if minutes > 0 else None
        cur = db.run(
            "INSERT INTO matches (guild_id, challenger_id, opponent_id, challenger_rank, opponent_rank, status, "
            "origin_channel_id, created_at, expires_at, tier, ship_class, ship_cat, equip_cat, map, best_of, "
            "tour_name, rules, bet, open_call) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (gid, me.id, opponent.id if opponent else 0, a["rank"], b["rank"] if b else a["rank"],
             interaction.channel_id, db.now(), expires, opts["tier"], opts["ship_class"], opts["ship"],
             opts["equipment"], opts["map"], opts["best_of"], opts["tour_name"], opts["rules"], bet,
             0 if opponent else 1),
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


# ---------------------------------------------------------------- direct challenge: Accept / Decline
@handler("ch_accept")
async def accept(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None:
        await utils.say(interaction, "Match not found.", "error")
        return
    if m["open_call"]:  # cards posted before requests existed
        await request_fight(interaction, match_id)
        return
    if interaction.user.id != m["opponent_id"]:
        await utils.say(interaction, "Only the challenged player can accept.", "error")
        return
    if m["status"] != "pending":
        await not_open(interaction, m)
        return
    if m["expires_at"] and m["expires_at"] < db.now():
        await utils.say(interaction, "This challenge has expired.", "error")
        return
    p = db.get_player(m["guild_id"], m["opponent_id"])
    if p is None or p["status"] != "active" or p["banned"]:
        await utils.say(interaction, "You can't join arena matches right now.", "error")
        return
    for uid in (m["challenger_id"], m["opponent_id"]):
        if other := busy_match(m["guild_id"], uid, exclude=match_id):
            await utils.say(interaction, f"<@{uid}> is already playing match **#{other['id']}**. "
                                         "One match at a time: finish that one first.", "error")
            return
        if err := daily_error(m["guild_id"], uid, you=uid == interaction.user.id, exclude=match_id):
            await utils.say(interaction, f"{err}\nThe challenge stays open.", "error")
            return
    if m["bet"]:
        for uid in (m["opponent_id"], m["challenger_id"]):
            if err := coins_short(m["guild_id"], uid, m["bet"], you=uid == interaction.user.id):
                await utils.say(interaction, f"{err}\nThe challenge stays open.", "error")
                return

    # status change + taking both bet stakes happen together, or not at all
    try:
        with db.transaction() as c:
            changed = c.execute("UPDATE matches SET status='accepted', accepted_at=? WHERE id=? AND status='pending'",
                                (db.now(), match_id)).rowcount
            if changed:
                _lock_in(c, m, m["opponent_id"])
    except bets.BetError as exc:
        await utils.say(interaction, f"{E('war_coin')} {exc}\nThe challenge stays open.", "error")
        return
    if not changed:
        await not_open(interaction, db.get_match(match_id))
        return

    await interaction.response.defer()  # opening the room can take a moment
    m, room = await _start(interaction.client, match_id, interaction.user.id)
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
                    f"Winner submits the result with `/result` and 1–10 screenshots.{stake_line(m)}"))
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
        await not_open(interaction, db.get_match(match_id))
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
        await not_open(interaction, db.get_match(match_id))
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
    if m is not None and m["status"] != "pending":
        await not_open(interaction, m)
        return
    if m is None or not ui.is_open_call(m):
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
                    f"Winner submits the result with `/result` and 1–10 screenshots.{stake_line(m)}"))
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


# ---------------------------------------------------------------- live match: Cancel match (a Judge confirms)
async def cancel_live_match(client: discord.Client, match_id: int, how: str, actor_id: int | None,
                            *, ask_close: bool = True) -> bool:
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
    if ask_close:
        await rooms.ask_to_close(client, m, f"{E('decline')} Match cancelled: {how}. No result, no coins.{money}")
    for uid in (m["challenger_id"], m["opponent_id"]):
        await utils.safe_dm(client, uid, embed=utils.notice(
            f"{E('decline')} Match **#{match_id}** was cancelled: {how}.{money}", "warn"))
    guild = client.get_guild(m["guild_id"])
    if guild is not None:
        await utils.log_event(guild, f"{E('decline')} Match #{match_id} cancelled: {how}")
        if refunded:
            await leaderboard.refresh(guild)
    return True


def _other(m, uid: int) -> int:
    return m["opponent_id"] if uid == m["challenger_id"] else m["challenger_id"]


def _clear_cancel(match_id: int, by: int | None = None) -> bool:
    """Drop the cancel request (only the asker's, if `by` is given). True if there was one."""
    sql = ("UPDATE matches SET cancel_req_by=NULL, cancel_req_at=NULL, cancel_reason=NULL, cancel_note_channel_id=NULL, "
           "cancel_note_message_id=NULL, cancel_reminded=NULL WHERE id=? AND status='accepted' AND cancel_req_by IS NOT NULL")
    args = (match_id,)
    if by is not None:
        sql += " AND cancel_req_by=?"
        args = (match_id, by)
    return bool(db.run(sql, args).rowcount)


async def repost_challenge(client: discord.Client, old, poster_id: int, blocked_id: int) -> int | None:
    """After a Judge / Organizer confirmed a cancel: post the challenge again as an open challenge for the player
    who didn't cancel (same rules and bet). The player who cancelled can't take it. Returns the new match id."""
    gid = old["guild_id"]
    guild = client.get_guild(gid)
    if guild is None:
        return None
    p = db.get_player(gid, poster_id)
    why = None
    if p is None or p["status"] != "active" or p["banned"]:
        why = "you can't play in the arena right now"
    elif busy := busy_match(gid, poster_id):
        why = f"you're already playing Match #{busy['id']}"
    elif waiting := waiting_challenge(gid, poster_id):
        why = f"your challenge **#{waiting['id']}** is still waiting"
    channel = utils.guild_channel(guild, "ch_arena", fallback=False) or guild.get_channel(old["origin_channel_id"] or 0)
    if why is None and channel is None:
        why = "there's no Arena channel to post it in"
    if why:
        await utils.safe_dm(client, poster_id, embed=utils.notice(
            f"Match **#{old['id']}** was cancelled. I didn't post your challenge again: {why}. "
            "Use `/challenge` for a new one.", "info"))
        return None

    min_bet = db.get_int(gid, "min_bet")
    bet = old["bet"] or (min_bet if min_bet > 0 else 0)
    minutes = db.get_int(gid, "challenge_expiry_minutes")
    cur = db.run(
        "INSERT INTO matches (guild_id, challenger_id, opponent_id, challenger_rank, opponent_rank, status, "
        "origin_channel_id, created_at, expires_at, tier, ship_class, ship_cat, equip_cat, map, best_of, "
        "tour_name, rules, bet, open_call) VALUES (?, ?, 0, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
        (gid, poster_id, p["rank"], p["rank"], channel.id, db.now(), db.now() + minutes * 60 if minutes > 0 else None,
         old["tier"], old["ship_class"], old["ship_cat"], old["equip_cat"], old["map"], old["best_of"],
         old["tour_name"], old["rules"], bet))
    new_id = cur.lastrowid
    db.run("INSERT INTO match_requests (match_id, guild_id, user_id, status, created_at) VALUES (?, ?, ?, 'blocked', ?)",
           (new_id, gid, blocked_id, db.now()))
    m = db.get_match(new_id)
    rules = "; ".join(f"{k}: {v}" for k, v in ui.rules_rows(m, md=False))
    db.add_event(new_id, None, "created", f"Re-posted for {poster_id} after Match #{old['id']} was cancelled · {rules}")
    ping, allowed = open_ping(guild, p["rank"])
    content = (f"{ping} " if ping else "") + f"Open again: Match #{old['id']} was cancelled, so <@{poster_id}> needs a new opponent!"
    try:
        msg = await channel.send(content=content, embed=ui.match_card(m), view=open_call_view(new_id),
                                 allowed_mentions=allowed)
    except discord.HTTPException:
        db.run("UPDATE matches SET status='cancelled', reject_reason='Could not post the card' WHERE id=?", (new_id,))
        return None
    db.run("UPDATE matches SET origin_channel_id=?, origin_message_id=? WHERE id=?", (msg.channel.id, msg.id, new_id))
    await utils.safe_dm(client, poster_id, embed=utils.notice(
        f"{E('challenge')} Match **#{old['id']}** was cancelled, so your challenge is **open again** as Match "
        f"**#{new_id}** (same rules" + (f", {bet:,} WC bet" if bet else "") + f"): {msg.jump_url}\n"
        f"Anyone can request it, except <@{blocked_id}>. Press **Cancel** on the card if you don't want it.",
        "ok", title=f"{E('challenge')} Challenge posted again"))
    return new_id


@handler("mc_cancel")
async def ask_cancel(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None:
        await utils.say(interaction, "Match not found.", "error")
        return
    uid = interaction.user.id
    if uid not in (m["challenger_id"], m["opponent_id"]):
        extra = " Staff can use `/admin void`." if utils.is_staff(interaction.user, m["guild_id"]) else ""
        await utils.say(interaction, f"Only the two players can ask to cancel this match.{extra}", "error")
        return
    if m["status"] != "accepted":
        await utils.say(interaction, "Only a live match can be cancelled. Once a result is submitted it's up to the "
                                     "Judges (the loser can Dispute).", "error")
        return
    if m["cancel_req_by"]:
        who = "You already asked" if m["cancel_req_by"] == uid else f"<@{m['cancel_req_by']}> already asked"
        await utils.say(interaction, f"{who} to cancel this match. Waiting for a **Judge** to confirm.", "error")
        return

    async def done(inter: discord.Interaction, reason: str):
        cur = db.run("UPDATE matches SET cancel_req_by=?, cancel_req_at=?, cancel_reason=?, cancel_reminded=NULL "
                     "WHERE id=? AND status='accepted' AND cancel_req_by IS NULL",
                     (inter.user.id, db.now(), reason or None, match_id))
        if not cur.rowcount:
            await utils.say(inter, "This match changed. Look at the latest message in the ticket.", "error")
            return
        db.add_event(match_id, inter.user.id, "cancel_requested", reason or None)
        m2 = db.get_match(match_id)
        guild = inter.guild or inter.client.get_guild(m2["guild_id"])
        title = f"{E('decline')} Cancel request · Match #{match_id}"
        embed = utils.notice(ui.cancel_request_text(m2), "warn", title=title)
        ping, allowed = rooms.judge_ping(guild)
        room = rooms.room_of(guild, m2)
        note = None
        if room is not None and inter.channel_id == room.id:  # asked in the ticket: the request goes right here
            await inter.response.send_message(content=ping, embed=embed, view=cancel_org_view(match_id),
                                              allowed_mentions=allowed)
            note = await inter.original_response()
        else:
            if room is not None:
                note = await rooms.post(inter.client, m2, content=ping, embed=embed, view=cancel_org_view(match_id),
                                        allowed_mentions=allowed)
            if note is None:  # no ticket: Staff Chat
                note = await utils.post(guild, "ch_staff", content=ping, embed=embed, view=cancel_org_view(match_id),
                                        allowed_mentions=allowed)
            if note is None:  # nowhere else: right here
                await inter.response.send_message(content=ping, embed=embed, view=cancel_org_view(match_id),
                                                  allowed_mentions=allowed)
                note = await inter.original_response()
            else:
                await utils.say(inter, f"{E('pending')} Sent to the Judges: {note.jump_url}", "ok",
                                title=title)
        db.run("UPDATE matches SET cancel_note_channel_id=?, cancel_note_message_id=? WHERE id=?",
               (note.channel.id, note.id, match_id))
        why = f"\nReason: *{reason}*" if reason else ""
        await utils.safe_dm(inter.client, _other(m2, inter.user.id), embed=utils.notice(
            f"<@{inter.user.id}> asked to cancel Match **#{match_id}**.{why}\nA **Judge** will decide. "
            "If you already won, submit `/result` now.", "warn", title=title))
        await refresh_match_card(inter.client, match_id)

    await interaction.response.send_modal(ReasonModal(
        f"Cancel Match #{match_id}", "Why? (the Judges see it)", done, required=True,
        placeholder="e.g. I don't want to play this opponent / our times don't match"))


async def _org_guard(interaction: discord.Interaction, match_id: int):
    """A Judge or Organizer answering a cancel request on someone else's match. Returns the match, or None."""
    m = db.get_match(match_id)
    if m is None or m["status"] != "accepted" or not m["cancel_req_by"]:
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return None
    if not utils.is_staff(interaction.user, m["guild_id"]):
        await utils.say(interaction, "Only a **Judge** or **Organizer** can answer a cancel request.", "error")
        return None
    if interaction.user.id in (m["challenger_id"], m["opponent_id"]):
        await utils.say(interaction, "You're playing in this match, so another Judge has to decide.", "error")
        return None
    return m


@handler("mc_okc")
async def confirm_cancel(interaction: discord.Interaction, match_id: int):
    m = await _org_guard(interaction, match_id)
    if m is None:
        return
    client, org = interaction.client, interaction.user
    asker, other = m["cancel_req_by"], _other(m, m["cancel_req_by"])
    reason = f" ({m['cancel_reason']})" if m["cancel_reason"] else ""
    how = f"<@{asker}> asked to cancel{reason}, confirmed by {org.mention}"
    await interaction.response.defer()
    if not await cancel_live_match(client, match_id, how, org.id, ask_close=False):
        await utils.say(interaction, "This match changed while you were answering.", "error")
        return
    m = db.get_match(match_id)
    await rooms.close_cancel_note(client, m, f"{E('accept')} **Confirmed** by {org.mention}. Match #{match_id} is "
                                             f"cancelled{', bets refunded' if m['bet'] else ''}.")
    new_id = await repost_challenge(client, m, other, asker)
    guild = interaction.guild or client.get_guild(m["guild_id"])
    room = rooms.room_of(guild, m)
    if room is None:
        return

    async def saved(msg, size):
        await rooms.post(client, m, embed=utils.notice(
            f"{E('decline')} Match cancelled by {org.mention}. Transcript saved: {msg.jump_url}\n"
            + (f"<@{other}>'s challenge is open again as Match **#{new_id}**.\n" if new_id else "")
            + f"This ticket will be deleted in **{rooms.DELETE_DELAY_SECONDS} seconds**.", "info"))

    err = await rooms.close_room(client, guild, m, org, wait=True, on_saved=saved)
    if err:
        await rooms.ask_to_close(client, m, f"{E('decline')} Match cancelled: {how}. No result, no coins.\n"
                                            f"I couldn't close this ticket by myself: {err}")


@handler("mc_keep")
async def keep_match(interaction: discord.Interaction, match_id: int):
    m = await _org_guard(interaction, match_id)
    if m is None:
        return
    asker = m["cancel_req_by"]
    if not _clear_cancel(match_id):
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return
    db.add_event(match_id, interaction.user.id, "cancel_refused")
    text = (f"{E('challenge')} {interaction.user.mention} **kept** Match **#{match_id}** on. Play it, then the "
            "winner submits `/result`.")
    await interaction.response.edit_message(view=None, embed=utils.notice(
        text, "ok", title=f"{E('decline')} Cancel request · Match #{match_id}"))
    if interaction.channel_id != m["room_channel_id"]:
        await rooms.post(interaction.client, m, embed=utils.notice(text, "ok"))
    await utils.safe_dm(interaction.client, asker, embed=utils.notice(
        f"Staff didn't cancel Match **#{match_id}**. It's still on.", "info"))
    await refresh_match_card(interaction.client, match_id)


@handler("mc_yes")
async def old_agree_button(interaction: discord.Interaction, match_id: int):
    """'Agree to cancel' on messages from before staff decided: hand the request to the Judges."""
    m = db.get_match(match_id)
    if m is None or m["status"] != "accepted" or not m["cancel_req_by"]:
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return
    await interaction.response.edit_message(view=None)
    guild = interaction.client.get_guild(m["guild_id"])
    if not m["cancel_note_message_id"] and guild is not None:
        ping, allowed = rooms.judge_ping(guild)
        kw = dict(content=ping, allowed_mentions=allowed, view=cancel_org_view(match_id),
                  embed=utils.notice(ui.cancel_request_text(m), "warn", title=f"{E('decline')} Cancel request · Match #{match_id}"))
        note = await rooms.post(interaction.client, m, **kw) or await utils.post(guild, "ch_staff", **kw)
        if note is not None:
            db.run("UPDATE matches SET cancel_note_channel_id=?, cancel_note_message_id=? WHERE id=?",
                   (note.channel.id, note.id, match_id))
    await utils.say(interaction, "Cancel requests are now decided by a **Judge**. They've been asked.", "info")


@handler("mc_back")
async def take_back_cancel(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or m["status"] != "accepted" or not m["cancel_req_by"]:
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return
    if interaction.user.id != m["cancel_req_by"]:
        await utils.say(interaction, "Only the player who asked to cancel can take it back.", "error")
        return
    if not _clear_cancel(match_id, by=interaction.user.id):
        await utils.say(interaction, "There's no cancel request waiting on this match.", "error")
        return
    db.add_event(match_id, interaction.user.id, "cancel_withdrawn")
    await interaction.response.edit_message(view=None, embed=utils.notice(
        f"{interaction.user.mention} took back the cancel request. Match **#{match_id}** is still on.", "ok",
        title=f"{E('decline')} Cancel request · Match #{match_id}"))
    await refresh_match_card(interaction.client, match_id)
    await utils.safe_dm(interaction.client, _other(m, interaction.user.id), embed=utils.notice(
        f"<@{interaction.user.id}> took back their cancel request. Match **#{match_id}** is still on.", "info"))


async def setup(bot: commands.Bot):
    await bot.add_cog(Challenge(bot))
