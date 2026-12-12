"""Embed builders: every card the bot posts lives here, so the look stays consistent."""
import sqlite3

import discord

from . import config, db
from .emojis import E, coins, rank_label
<<<<<<< Updated upstream
from .services.players import accept_ranks, progress_text
=======
from .services.players import coin_ranks, coins_allowed, progress_text
>>>>>>> Stashed changes
from .utils import ts


def _footer(embed: discord.Embed, extra: str | None = None) -> discord.Embed:
    embed.set_footer(text=f"{config.BOT_NAME}" + (f" · {extra}" if extra else ""))
    return embed


def streak_text(streak: int) -> str:
    if streak > 0:
        return f"{E('streak_win')} {streak}W"
    if streak < 0:
        return f"{E('streak_loss')} {-streak}L"
    return "—"


# ---------------------------------------------------------------- match rules
def _upto(categories: list[str], picked: str | None, md: bool) -> str:
    """'+Ranked' means Ranked and every category above it."""
    if not picked:
        return "Any"
    allowed = categories[:categories.index(picked) + 1] if picked in categories else [picked]
    top = f"**{picked}**" if md else picked
    return f"Up to {top} ({', '.join(allowed)})" if len(allowed) > 1 else top


def _has(m, key: str):
    return m[key] if key in m.keys() else None


def rules_rows(m: sqlite3.Row, *, md: bool = True) -> list[tuple[str, str]]:
    """(label, value) for every rule picked on /challenge."""
    rows = []
    if _has(m, "tour_name"):
        rows.append(("Tournament", m["tour_name"]))
    if _has(m, "tier"):
        rows.append(("Tier", m["tier"]))
    if _has(m, "ship_class"):
        rows.append(("Class", m["ship_class"]))
    if _has(m, "tier") or _has(m, "ship_cat"):
        rows.append(("Ships", _upto(config.SHIP_CATEGORIES, _has(m, "ship_cat"), md)))
        rows.append(("Equipment", _upto(config.EQUIPMENT_CATEGORIES, _has(m, "equip_cat"), md)))
    if _has(m, "map"):
        rows.append(("Map", m["map"]))
    if _has(m, "best_of"):
        rows.append(("Format", f"Best of {m['best_of']}"))
    if _has(m, "bet"):
        rows.append(("Bet", f"{m['bet']:,} WC each · winner takes {m['bet'] * 2:,} WC"))
    elif no_coins(m):
        rows.append(("Coins", "None: ranks more than one apart (ranks still move)"))
    if _has(m, "rules"):
        rows.append(("Extra rules", m["rules"]))
    return rows


def rules_text(m: sqlite3.Row) -> str:
    return "\n".join(f"**{k}:** {v}" for k, v in rules_rows(m)) or "Standard 1v1"


# ---------------------------------------------------------------- challenge / match card
def is_open_call(m: sqlite3.Row) -> bool:
    """An open challenge nobody has accepted yet."""
    return bool(_has(m, "open_call")) and not m["opponent_id"]


<<<<<<< Updated upstream
def allowed_ranks_text(poster_rank: int) -> str:
    return " · ".join(rank_label(t) for t in sorted(accept_ranks(poster_rank), reverse=True))
=======
def coin_ranks_text(rank: int) -> str:
    return " · ".join(rank_label(t) for t in sorted(coin_ranks(rank), reverse=True))


def no_coins(m: sqlite3.Row) -> bool:
    """No coins in this match: fixed when it starts; before that, judged from the ranks on the card."""
    if _has(m, "no_coins"):
        return True
    if m["status"] == "pending" and m["opponent_id"]:
        return not coins_allowed(m["challenger_rank"], m["opponent_rank"])
    return False


NO_COINS_WARNING = (f"{E('dispute')} **Levels not compatible for earning coins.** "
                    "You can level up (or down), but nobody earns coins and there's no bet.")


def pending_requests(match_id: int) -> int:
    return db.one("SELECT COUNT(*) AS n FROM match_requests WHERE match_id=? AND status='pending'", (match_id,))["n"]
>>>>>>> Stashed changes


def expiry_text(m: sqlite3.Row) -> str:
    return f"Expires {ts(m['expires_at'])}." if m["expires_at"] else "No time limit."


def match_card(m: sqlite3.Row) -> discord.Embed:
    """The card in the channel where /challenge was used. Changes with the match status."""
    a, b = m["challenger_id"], m["opponent_id"]
    if is_open_call(m):
<<<<<<< Updated upstream
        vs = (f"<@{a}> {rank_label(m['challenger_rank'])}\n**VS**\n"
              f"**Anyone:** {allowed_ranks_text(m['challenger_rank'])}")
=======
        vs = f"<@{a}> {rank_label(m['challenger_rank'])}\n**VS**\n**Anyone**"
>>>>>>> Stashed changes
    else:
        vs = (f"<@{a}> {rank_label(m['challenger_rank'])}\n**VS**\n"
              f"<@{b}> {rank_label(m['opponent_rank'])}")
    status = m["status"]

    if status == "pending" and is_open_call(m):
<<<<<<< Updated upstream
        embed = discord.Embed(title=f"{E('challenge')} Open Challenge · Match #{m['id']}", color=config.COLOR_MAIN,
                              description=f"{vs}\n\n{E('pending')} Waiting for someone to accept. {expiry_text(m)}\n"
                                          f"Press **Accept** to take it: your rank must be "
                                          f"{rank_label(m['challenger_rank'])} or lower.")
    elif status == "pending":
        embed = discord.Embed(title=f"{E('challenge')} Challenge Issued · Match #{m['id']}", color=config.COLOR_MAIN,
                              description=f"{vs}\n\n{E('pending')} Waiting for <@{b}> to accept. {expiry_text(m)}")
=======
        waiting = pending_requests(m["id"])
        text = (f"{vs}\n\n{E('pending')} Waiting for a taker. {expiry_text(m)}\n"
                f"Press **Request to fight**: <@{a}> picks who plays.\n"
                f"{E('war_coin')} Coins only vs {coin_ranks_text(m['challenger_rank'])}. "
                "Anyone else can still play for rank, without coins.")
        if waiting:
            text += f"\n\n{E('pending')} **{waiting}** request{'s' if waiting != 1 else ''} waiting for <@{a}>."
        embed = discord.Embed(title=f"{E('challenge')} Open Challenge · Match #{m['id']}", color=config.COLOR_MAIN,
                              description=text)
    elif status == "pending":
        text = f"{vs}\n\n{E('pending')} Waiting for <@{b}> to accept. {expiry_text(m)}"
        if no_coins(m):
            text += f"\n\n{NO_COINS_WARNING}"
        embed = discord.Embed(title=f"{E('challenge')} Challenge Issued · Match #{m['id']}", color=config.COLOR_MAIN,
                              description=text)
>>>>>>> Stashed changes
    elif status == "accepted":
        room = _has(m, "room_channel_id")
        where = f" in <#{room}>" if room else ""
        text = (f"{vs}\n\n{E('accept')} **Challenge accepted. The match is ON!**\n"
                + (f"Match ticket: <#{room}>\n" if room else "")
                + f"Play your 1v1, then the **winner** submits the result{where}:\n"
                f"`/result match:{m['id']}` with 1–5 screenshots.")
        hours = db.get_int(m["guild_id"], "result_timeout_hours")
        if hours > 0 and m["accepted_at"]:
            due = m["accepted_at"] + hours * 3600
            text += f"\n{E('pending')} Result deadline: {ts(due, 'f')} ({ts(due)})"
        else:
            text += f"\n{E('pending')} No time limit. Can't play? Either player can press **Cancel match**."
        if _has(m, "cancel_req_by"):
            text += f"\n\n{E('decline')} {cancel_request_text(m)}"
        if m["reject_reason"]:
            text += f"\n\n{E('dispute')} Last result was rejected: *{m['reject_reason']}*"
        embed = discord.Embed(title=f"{E('challenge')} Match #{m['id']} · Live", color=config.COLOR_INFO, description=text)
    elif status in ("submitted", "judged"):
        stage = "Judge review" if status == "submitted" else "Organizer approval"
        embed = discord.Embed(title=f"{E('judge')} Match #{m['id']} · Under Review", color=config.COLOR_WARN,
                              description=f"{vs}\n\nResult submitted by <@{m['submitted_by']}>.\n"
                                          f"{E('pending')} Waiting for **{stage}**.")
    elif status == "approved":
        won = (m["coins_awarded"] or 0) + (m["bet"] or 0)
        embed = discord.Embed(title=f"{E('trophy')} Match #{m['id']} · Completed", color=config.COLOR_OK,
                              description=f"{vs}\n\n{E('win')} Winner: <@{m['winner_id']}> "
                                          + (f"(+{won:,} WC)" if won else "(no coins)"))
    else:
        label = {"declined": "Declined", "expired": "Expired", "cancelled": "Cancelled", "void": "Voided"}.get(status, status)
        embed = discord.Embed(title=f"{E('challenge')} Match #{m['id']} · {label}", color=0x4F545C, description=vs)
<<<<<<< Updated upstream
        if m["reject_reason"] and status in ("void", "cancelled"):
=======
        if m["reject_reason"] and status in ("void", "cancelled", "declined"):
>>>>>>> Stashed changes
            embed.description += f"\n\nReason: *{m['reject_reason']}*"
    rows = rules_text(m)
    if rows != "Standard 1v1":
        embed.add_field(name=f"{E('stats')} Match rules", value=rows[:1024], inline=False)
    return _footer(embed)


def challenge_dm(m: sqlite3.Row, guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title=f"{E('challenge')} You've been challenged!",
        color=config.COLOR_MAIN,
        description=(f"<@{m['challenger_id']}> ({rank_label(m['challenger_rank'])}) challenged you to a **1v1** "
<<<<<<< Updated upstream
                     f"in **{guild.name}**.\n\nMatch **#{m['id']}** · {expiry_text(m)}"),
=======
                     f"in **{guild.name}**.\n\nMatch **#{m['id']}** · {expiry_text(m)}"
                     + (f"\n\n{NO_COINS_WARNING}\nDo you wish to continue? **Accept** to play for rank only, "
                        "or **Decline**." if no_coins(m) else "")),
>>>>>>> Stashed changes
    )
    embed.add_field(name=f"{E('stats')} Match rules", value=rules_text(m)[:1024], inline=False)
    if _has(m, "bet"):
        embed.add_field(name=f"{E('war_coin')} Bet", inline=False,
                        value=f"Accepting takes **{m['bet']:,} WC** from you now. The winner gets {m['bet'] * 2:,} WC.")
    return _footer(embed)


def request_card(m: sqlite3.Row, p: sqlite3.Row, status: str | None = None) -> discord.Embed:
    """What the poster of an open challenge sees when someone asks to take it."""
    uid = p["user_id"]
    played = p["wins"] + p["losses"]
    rate = f" · {p['wins'] / played * 100:.0f}% wins" if played else ""
    poster_rank = db.get_player(m["guild_id"], m["challenger_id"])
    poster_rank = poster_rank["rank"] if poster_rank else m["challenger_rank"]
    coin_match = coins_allowed(poster_rank, p["rank"])
    text = (f"<@{uid}> wants to take your open challenge **Match #{m['id']}**.\n\n"
            f"**Rank:** {rank_label(p['rank'])}\n**Record:** {p['wins']}W / {p['losses']}L{rate}\n")
    if coin_match:
        text += (f"{E('war_coin')} Coin match: **{m['bet']:,} WC** bet each." if m["bet"] else
                 f"{E('war_coin')} Coin match.")
    else:
        text += f"\n{NO_COINS_WARNING}\nDo you wish to continue? **Approve** to play for rank only."
    if status:
        text += f"\n\n{status}"
    embed = discord.Embed(title=f"{E('challenge')} Request to fight · Match #{m['id']}",
                          color=config.COLOR_MAIN if status is None else 0x4F545C, description=text)
    if status is None:
        text_rules = rules_text(m)
        if text_rules != "Standard 1v1":
            embed.add_field(name=f"{E('stats')} Match rules", value=text_rules[:1024], inline=False)
    return _footer(embed, "Reject keeps your challenge open for others")


def cancel_request_text(m: sqlite3.Row) -> str:
    """'X asked to cancel...' line for an accepted match with a pending cancel request."""
    hours = db.get_int(m["guild_id"], "cancel_wait_hours")
    due = (m["cancel_req_at"] or 0) + hours * 3600
    other = m["opponent_id"] if m["cancel_req_by"] == m["challenger_id"] else m["challenger_id"]
    reason = f" Reason: *{m['cancel_reason']}*" if m["cancel_reason"] else ""
    when = f"cancelled {ts(due)}" if hours > 0 else "cancelled when they agree"
    return (f"<@{m['cancel_req_by']}> asked to **cancel** this match.{reason}\n"
            f"<@{other}> can **Agree**, or submit `/result` if they already won. Otherwise it's {when}.")


def challenge_dm_closed(m: sqlite3.Row, text: str) -> discord.Embed:
    embed = discord.Embed(title=f"{E('challenge')} Match #{m['id']}", color=0x4F545C, description=text)
    return _footer(embed)


# ---------------------------------------------------------------- review card
STATUS_LINE = {
    "submitted": "{p} **Stage 1/2:** waiting for a **Judge**",
    "judged": "{p} **Stage 2/2:** waiting for **Organizer** approval",
    "approved": "{w} **Approved**: coins paid and stats updated",
    "accepted": "{l} **Rejected**: player can resubmit",
    "void": "{l} **Voided**",
}


def review_card(m: sqlite3.Row, image_count: int | None = None) -> discord.Embed:
    color = {"submitted": config.COLOR_WARN, "judged": config.COLOR_INFO, "approved": config.COLOR_OK}.get(m["status"], config.COLOR_BAD)
    if m["disputed"] and m["status"] in ("submitted", "judged"):
        color = config.COLOR_BAD
    status = STATUS_LINE.get(m["status"], m["status"]).format(p=E("pending"), w=E("win"), l=E("loss"))

    embed = discord.Embed(title=f"{E('judge')} Result Review · Match #{m['id']}", color=color, description=status)
    embed.add_field(name=f"{E('win')} Winner (claimed)", value=f"<@{m['winner_id']}>", inline=True)
    embed.add_field(name=f"{E('loss')} Loser", value=f"<@{m['loser_id']}>", inline=True)
    embed.add_field(name="Submitted", value=f"<@{m['submitted_by']}> · {ts(m['submitted_at'])}", inline=True)
    embed.add_field(
        name="Players",
        value=(f"<@{m['challenger_id']}> {rank_label(m['challenger_rank'])} (challenger)\n"
               f"<@{m['opponent_id']}> {rank_label(m['opponent_rank'])}"),
        inline=False,
    )
    rows = rules_text(m)
    if rows != "Standard 1v1":
        embed.add_field(name="Match rules", value=rows[:1024], inline=False)
    if m["disputed"]:
        embed.add_field(name=f"{E('dispute')} DISPUTED by loser", value=m["dispute_reason"] or "No reason given", inline=False)
    if m["judge_id"]:
        embed.add_field(name="Judge", value=f"<@{m['judge_id']}> · {ts(m['judged_at'])}", inline=True)
    if m["approver_id"]:
        embed.add_field(name="Approved by", value=f"<@{m['approver_id']}> · {ts(m['approved_at'])}", inline=True)
    if m["status"] == "accepted" and m["reject_reason"]:
        embed.add_field(name="Rejection reason", value=m["reject_reason"], inline=False)
    if image_count is not None:
        embed.add_field(name="Screenshots", value=f"{image_count} attached below", inline=False)
    return _footer(embed, "Players cannot review their own match")


# ---------------------------------------------------------------- result cards
def result_card(m: sqlite3.Row, summary: dict, *, full: bool) -> discord.Embed:
    w, l = summary["winner"], summary["loser"]
    embed = discord.Embed(
        title=f"{E('trophy')} Match #{m['id']} · Result",
        color=config.COLOR_OK,
        description=f"{E('win')} <@{m['winner_id']}> defeated <@{m['loser_id']}>\n"
                    + (f"Reward: {coins(summary['coins'])}\n" if summary["coins"] else "")
                    + (f"{E('war_coin')} Bet won: **+{summary['bet']:,} WC**" if summary.get("bet") else "")
                    + ("No coins: ranks more than one apart." if summary.get("no_coins") else
                       "" if summary["coins"] or summary.get("bet") else "No coins in this match."),
    )

    def line(p: dict) -> str:
        if p["new_rank"] > p["old_rank"]:
            rank = f"{rank_label(p['old_rank'])} {E('rank_up')} **{rank_label(p['new_rank'])}**"
        elif p["new_rank"] < p["old_rank"]:
            rank = f"{rank_label(p['old_rank'])} {E('rank_down')} **{rank_label(p['new_rank'])}**"
        else:
            rank = rank_label(p["new_rank"])
        return f"{rank}\nStreak: {streak_text(p['streak'])}"

    embed.add_field(name="Winner", value=line(w), inline=True)
    embed.add_field(name="Loser", value=line(l), inline=True)
    if full:
        embed.add_field(
            name="Verified by",
            value=f"{E('judge')} Judge <@{m['judge_id']}>\n{E('accept')} Approved by <@{m['approver_id']}>",
            inline=False,
        )
    embed.timestamp = discord.utils.utcnow()
    return _footer(embed)


def rank_change_announcement(user_id: int, old: int, new: int) -> discord.Embed:
    up = new > old
    embed = discord.Embed(
        title=f"{E('rank_up') if up else E('rank_down')} Rank {'Up' if up else 'Down'}!",
        color=config.RANKS[new]["color"],
        description=(f"<@{user_id}> {'climbed' if up else 'dropped'} from {rank_label(old)} to **{rank_label(new)}**"
                     + (" 🎉" if up else "")),
    )
    return _footer(embed)


# ---------------------------------------------------------------- profile
def profile_card(member: discord.abc.User, p: sqlite3.Row, guild_id: int) -> discord.Embed:
    played = p["wins"] + p["losses"]
    rate = f"{p['wins'] / played * 100:.0f}%" if played else "—"
    need = db.get_int(guild_id, "streak_to_move")
    embed = discord.Embed(
        title=f"{E('stats')} {member.display_name}",
        color=config.RANKS[p["rank"]]["color"],
        description=f"## {rank_label(p['rank'])}\n{progress_text(p['rank'], p['streak'], need)}",
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="War Coins", value=coins(p["coins"]), inline=True)
    embed.add_field(name="Record", value=f"**{p['wins']}W** / {p['losses']}L", inline=True)
    embed.add_field(name="Win rate", value=rate, inline=True)
    embed.add_field(name="Current streak", value=streak_text(p["streak"]), inline=True)
    embed.add_field(name="Best streak", value=f"{E('streak_win')} {p['best_streak']}W", inline=True)
    embed.add_field(name="Total earned", value=f"{p['total_earned']:,} WC", inline=True)
    ign = p["ingame_name"] or "—"
    embed.add_field(name="In-game", value=f"{ign} · ID `{p['ingame_id'] or '—'}`", inline=False)
    if p["banned"]:
        embed.add_field(name="Status", value="🚫 Banned from the arena", inline=False)
    return _footer(embed)
