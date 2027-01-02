"""Embed builders: every card the bot posts lives here, so the look stays consistent."""
import sqlite3

import discord

from . import brand, config, db, ladder
from .emojis import E, coins, rank_label
from .services.players import coin_ranks, coins_allowed, progress_text
from .utils import ts


def _footer(embed: discord.Embed, extra: str | None = None, *, guild_id: int | None = None) -> discord.Embed:
    return brand.footer(embed, extra, guild_id=guild_id)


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


def coin_ranks_text(guild_id: int, rank: int) -> str:
    return " · ".join(rank_label(guild_id, t) for t in sorted(coin_ranks(guild_id, rank), reverse=True))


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


def expiry_text(m: sqlite3.Row) -> str:
    return f"Expires {ts(m['expires_at'])}." if m["expires_at"] else "No time limit."


def match_card(m: sqlite3.Row) -> discord.Embed:
    """The card in the channel where /challenge was used. Changes with the match status."""
    a, b, gid = m["challenger_id"], m["opponent_id"], m["guild_id"]
    if is_open_call(m):
        vs = f"<@{a}> {rank_label(gid, m['challenger_rank'])}\n**VS**\n**Anyone**"
    else:
        vs = (f"<@{a}> {rank_label(gid, m['challenger_rank'])}\n**VS**\n"
              f"<@{b}> {rank_label(gid, m['opponent_rank'])}")
    status = m["status"]

    if status == "pending" and is_open_call(m):
        waiting = pending_requests(m["id"])
        text = (f"{vs}\n\n{E('pending')} Waiting for a taker. {expiry_text(m)}\n"
                f"Press **Request to fight**: <@{a}> picks who plays.")
        if len(coin_ranks(gid, m["challenger_rank"])) < ladder.count(gid):
            text += (f"\n{E('war_coin')} Coins only vs {coin_ranks_text(gid, m['challenger_rank'])}. "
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
    elif status == "accepted":
        room = _has(m, "room_channel_id")
        where = f" in <#{room}>" if room else ""
        text = (f"{vs}\n\n{E('accept')} **Challenge accepted. The match is ON!**\n"
                + (f"Match ticket: <#{room}>\n" if room else "")
                + f"Play your 1v1, then the **winner** submits the result{where}:\n"
                f"`/result match:{m['id']}` with 1–10 screenshots.")
        hours = db.get_int(m["guild_id"], "result_timeout_hours")
        if hours > 0 and m["accepted_at"]:
            due = m["accepted_at"] + hours * 3600
            text += f"\n{E('pending')} Result deadline: {ts(due, 'f')} ({ts(due)})"
        else:
            text += (f"\n{E('pending')} No time limit. Can't play? Either player can press **Cancel match**: "
                     "a Judge confirms it.")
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
        won = (m["coins_awarded"] or 0) + (m["bet"] or 0) * 2
        embed = discord.Embed(title=f"{E('trophy')} Match #{m['id']} · Completed", color=config.COLOR_OK,
                              description=f"{vs}\n\n{E('win')} Winner: <@{m['winner_id']}> "
                                          + (f"(+{won:,} WC)" if won else "(no coins)"))
    else:
        label = {"declined": "Declined", "expired": "Expired", "cancelled": "Cancelled", "void": "Voided"}.get(status, status)
        embed = discord.Embed(title=f"{E('challenge')} Match #{m['id']} · {label}", color=0x4F545C, description=vs)
        if m["reject_reason"] and status in ("void", "cancelled", "declined", "expired"):
            embed.description += f"\n\nReason: *{m['reject_reason']}*"
    rows = rules_text(m)
    if rows != "Standard 1v1":
        embed.add_field(name=f"{E('stats')} Match rules", value=rows[:1024], inline=False)
    return _footer(embed, guild_id=m["guild_id"])


def challenge_dm(m: sqlite3.Row, guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        title=f"{E('challenge')} You've been challenged!",
        color=config.COLOR_MAIN,
        description=(f"<@{m['challenger_id']}> ({rank_label(m['guild_id'], m['challenger_rank'])}) challenged you to a **1v1** "
                     f"in **{guild.name}**.\n\nMatch **#{m['id']}** · {expiry_text(m)}"
                     + (f"\n\n{NO_COINS_WARNING}\nDo you wish to continue? **Accept** to play for rank only, "
                        "or **Decline**." if no_coins(m) else "")),
    )
    embed.add_field(name=f"{E('stats')} Match rules", value=rules_text(m)[:1024], inline=False)
    if _has(m, "bet"):
        embed.add_field(name=f"{E('war_coin')} Bet", inline=False,
                        value=f"Accepting takes **{m['bet']:,} WC** from you now. The winner gets {m['bet'] * 2:,} WC.")
    return _footer(embed, guild_id=m["guild_id"])


def request_card(m: sqlite3.Row, p: sqlite3.Row, status: str | None = None) -> discord.Embed:
    """What the poster of an open challenge sees when someone asks to take it."""
    uid = p["user_id"]
    played = p["wins"] + p["losses"]
    rate = f" · {p['wins'] / played * 100:.0f}% wins" if played else ""
    poster_rank = db.get_player(m["guild_id"], m["challenger_id"])
    poster_rank = poster_rank["rank"] if poster_rank else m["challenger_rank"]
    coin_match = coins_allowed(poster_rank, p["rank"])
    text = (f"<@{uid}> wants to take your open challenge **Match #{m['id']}**.\n\n"
            f"**Rank:** {rank_label(m['guild_id'], p['rank'])}\n**Record:** {p['wins']}W / {p['losses']}L{rate}\n")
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
    return _footer(embed, guild_id=m["guild_id"], extra="Reject keeps your challenge open for others")


def cancel_request_text(m: sqlite3.Row) -> str:
    """'X asked to cancel...' text for an accepted match with a pending cancel request."""
    other = m["opponent_id"] if m["cancel_req_by"] == m["challenger_id"] else m["challenger_id"]
    reason = f"\nReason: *{m['cancel_reason']}*" if m["cancel_reason"] else ""
    money = f" Both {m['bet']:,} WC bets are refunded." if m["bet"] else ""
    return (f"<@{m['cancel_req_by']}> asked to **cancel** Match #{m['id']} against <@{other}>.{reason}\n\n"
            f"{E('pending')} Waiting for a **Judge**:\n"
            f"• **Confirm cancel**: the match is cancelled, this ticket closes and <@{other}>'s challenge is "
            f"posted again for someone else.{money}\n"
            f"• **Keep match**: it stays on.\n"
            f"<@{other}>, if you already won, submit `/result` now.")


def challenge_dm_closed(m: sqlite3.Row, text: str) -> discord.Embed:
    embed = discord.Embed(title=f"{E('challenge')} Match #{m['id']}", color=0x4F545C, description=text)
    return _footer(embed, guild_id=m["guild_id"])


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
        value=(f"<@{m['challenger_id']}> {rank_label(m['guild_id'], m['challenger_rank'])} (challenger)\n"
               f"<@{m['opponent_id']}> {rank_label(m['guild_id'], m['opponent_rank'])}"),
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
    return _footer(embed, guild_id=m["guild_id"], extra="Players cannot review their own match")


# ---------------------------------------------------------------- result cards
def winner_gain(summary: dict) -> int:
    """Coins the winner received: both bets (their own back + the loser's) plus any arena reward."""
    return summary["coins"] + 2 * summary.get("bet", 0)


def coin_lines(summary: dict) -> str:
    """Who got / lost what, and each balance now."""
    if summary.get("no_coins"):
        return f"{E('war_coin')} No coins: ranks more than one apart."
    w, l, bet = summary["winner"], summary["loser"], summary.get("bet", 0)
    if not winner_gain(summary):
        return f"{E('war_coin')} No coins in this match."
    got = " + ".join(x for x in ("both bets" if bet else "", f"{summary['coins']:,} WC reward" if summary["coins"] else "") if x)
    lines = [f"{E('war_coin')} <@{w['id']}> **+{winner_gain(summary):,} WC** ({got})"
             + (f" → balance **{w['balance']:,} WC**" if "balance" in w else "")]
    if bet:
        lines.append(f"{E('war_coin')} <@{l['id']}> **−{bet:,} WC** (bet lost)"
                     + (f" → balance **{l['balance']:,} WC**" if "balance" in l else ""))
    return "\n".join(lines)


def result_card(m: sqlite3.Row, summary: dict, *, full: bool) -> discord.Embed:
    """Winner and loser side by side: rank, streak, coins and balance. Kept short on purpose."""
    w, l = summary["winner"], summary["loser"]
    gid, bet = m["guild_id"], summary.get("bet", 0)
    headline = f"{E('win')} <@{m['winner_id']}> defeated <@{m['loser_id']}>"
    if bet:
        headline += f"\n{E('war_coin')} Bet: **{bet:,} WC** each"
    elif summary.get("no_coins"):
        headline += f"\n{E('war_coin')} No coins: ranks more than one apart"
    embed = discord.Embed(title=f"{E('trophy')} Match #{m['id']} · Result", color=config.COLOR_OK, description=headline)

    def rank_line(p: dict) -> str:
        if p["new_rank"] > p["old_rank"]:
            return f"{E('rank_up')} **{rank_label(gid, p['new_rank'])}** (rank up)"
        if p["new_rank"] < p["old_rank"]:
            return f"{E('rank_down')} **{rank_label(gid, p['new_rank'])}** (rank down)"
        return f"{rank_label(gid, p['new_rank'])} · {streak_text(p['streak'])}"

    def coin_line(p: dict, change: int) -> str:
        if not change:
            return ""
        sign = "+" if change > 0 else "−"
        balance = f" → {p['balance']:,}" if "balance" in p else ""
        return f"\n{E('war_coin')} **{sign}{abs(change):,} WC**{balance}"

    paid = not summary.get("no_coins")
    embed.add_field(name=f"{E('trophy')} Winner", inline=True,
                    value=rank_line(w) + (coin_line(w, winner_gain(summary)) if paid else ""))
    embed.add_field(name=f"{E('loss')} Loser", inline=True,
                    value=rank_line(l) + (coin_line(l, -bet) if paid else ""))
    if full and m["judge_id"]:
        embed.add_field(name="\u200b", inline=False,
                        value=f"{E('judge')} Judge <@{m['judge_id']}> · {E('accept')} Approved by <@{m['approver_id']}>")
    embed.timestamp = discord.utils.utcnow()
    return _footer(embed, guild_id=gid)


def rank_change_announcement(guild_id: int, user_id: int, old: int, new: int) -> discord.Embed:
    up = new > old
    embed = discord.Embed(
        title=f"{E('rank_up') if up else E('rank_down')} Rank {'Up' if up else 'Down'}!",
        color=ladder.color(guild_id, new),
        description=(f"<@{user_id}> {'climbed' if up else 'dropped'} from {rank_label(guild_id, old)} to "
                     f"**{rank_label(guild_id, new)}**"
                     + (" 🎉" if up else "")),
    )
    return _footer(embed, guild_id=guild_id)


# ---------------------------------------------------------------- profile
def profile_card(member: discord.abc.User, p: sqlite3.Row, guild_id: int) -> discord.Embed:
    played = p["wins"] + p["losses"]
    rate = f"{p['wins'] / played * 100:.0f}%" if played else "—"
    need = db.get_int(guild_id, "streak_to_move")
    embed = discord.Embed(
        title=f"{E('stats')} {member.display_name}",
        color=ladder.color(guild_id, p["rank"]),
        description=(f"## {rank_label(guild_id, p['rank'])}\n"
                     f"{progress_text(p['rank'], p['streak'], need, ladder.top(guild_id))}"),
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
    return _footer(embed, guild_id=guild_id)
