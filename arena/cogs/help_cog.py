"""/help: every feature explained, one page per topic, with a dropdown to switch pages.

Pages use this server's real settings (bets, prices, limits...) and its channels,
and command names are clickable when Discord knows their ids.
Topics with a file in arena/assets/help/<topic>.gif show it as a looping animation under the text.
A server whose `help_gifs` setting names a sub-folder (e.g. topgun) gets that folder's version first.
"""
import os

import discord
from discord import app_commands
from discord.ext import commands

from .. import brand, config, db, ladder, utils
from ..emojis import E, rank_label
from ..services import economy
from ..services import players as rank_rules
from ..services.players import coin_ranks
from ..services.store import price

HELP_TIMEOUT = 15 * 60
GIF_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "help")

# key -> (label, emoji name, one-line description shown in the dropdown)
TOPICS = {
    "start":     ("Start here", "arena_logo", "What the arena is and how to begin"),
    "register":  ("Register", "stats", "Join with a screenshot of your profile"),
    "challenge": ("Challenge", "challenge", "Direct or open, requests, who plays for coins"),
    "results":   ("Match ticket & results", "judge", "Play, submit /result, review and disputes"),
    "coins":     ("War Coins, bets & store", "war_coin", "Bets, /daily, /wallet, store"),
    "ranks":     ("Ranks & stats", "rank_up", "Rank up and down, profile, leaderboards"),
    "staff":     ("Staff guide", "pending", "Judges and Organizers: reviews, voids, /close, orders"),
    "admin":     ("Admin commands", "dispute", "/admin tools and settings"),
    "setup":     ("Server setup", "store", "/setup roles, channels and the ticket category"),
    "commands":  ("All commands", "trophy", "Every command on one page"),
}


def _cmd(client: discord.Client, name: str) -> str:
    """Clickable </command:id> mention, or plain /command if the id isn't known."""
    ids = getattr(client, "command_ids", {}) or {}
    root = name.split(" ")[0]
    return f"</{name}:{ids[root]}>" if root in ids else f"`/{name}`"


def _chan(guild: discord.Guild, key: str, fallback: str) -> str:
    channel = utils.guild_channel(guild, key, fallback=False)
    return channel.mention if channel else fallback


def _upto(items: list[str]) -> str:
    return " → ".join(items)


def _gif_path(topic: str, guild_id: int) -> str | None:
    """The topic's animation, if it has one. The ranks animation shows the built-in ranks, so a
    server with its own ladder doesn't get it."""
    if topic == "ranks" and ladder.is_custom(guild_id):
        return None
    own = db.get_setting(guild_id, "help_gifs")
    if isinstance(own, str) and own.isalnum():
        path = os.path.join(GIF_DIR, own, f"{topic}.gif")
        if os.path.isfile(path):
            return path
    path = os.path.join(GIF_DIR, f"{topic}.gif")
    return path if os.path.isfile(path) else None


def gif_file(topic: str, guild_id: int) -> discord.File | None:
    """The topic's animation, attached to the help message (None if this topic has no GIF)."""
    path = _gif_path(topic, guild_id)
    return discord.File(path, filename=f"help-{topic}.gif") if path else None


# ---------------------------------------------------------------- pages
def page(topic: str, guild: discord.Guild, client: discord.Client) -> discord.Embed:
    gid = guild.id
    c = lambda name: _cmd(client, name)  # noqa: E731
    s = lambda key: db.get_int(gid, key)  # noqa: E731
    close_min = s("auto_close_minutes")
    arena = _chan(guild, "ch_arena", "the Arena channel")
    label, emoji, _ = TOPICS[topic]
    embed = discord.Embed(title=f"{E(emoji)} {brand.name()} Help · {label}", color=config.COLOR_MAIN)

    if topic == "start":
        embed.description = (
            f"**{brand.name()}** is the 1v1 arena of this server. Fight other players, earn "
            f"{E('war_coin')} **War Coins**, climb the **ranks** and spend your coins in the **store**.\n\n"
            f"**Getting started**\n"
            f"**1.** {c('register')} with a screenshot of your in-game profile in "
            f"{_chan(guild, 'ch_registration', 'the Registration channel')}. Staff approve you.\n"
            f"**2.** {c('challenge')} a player in {arena}, or post an **open challenge** and pick who takes it.\n"
            f"**3.** When it's accepted, a private **match ticket** channel opens for the two of you.\n"
            f"**4.** Play. The **winner** uses {c('result')} in the ticket with 1–10 screenshots.\n"
            f"**5.** A Judge and an Organizer check it. The **winner takes both bets**"
            + (f" plus **{s('wc_per_win'):,} WC**" if s("wc_per_win") else "") + ".\n\n"
            "Nothing expires: if a match can't be played, either player presses **Cancel match** and a "
            "Judge confirms it.\n"
            "You need the **verified** role to play.\n"
            + (f"Use {c('profile')}, {c('store')}, {c('leaderboard')} and the other player commands in "
               f"{_chan(guild, 'ch_players', 'Players Chat')}.\n" if db.get_id(gid, "ch_players") else "")
            + f"Pick a topic below to learn more, or use {c('rules')} for the short version."
        )
        embed.add_field(name="Topics", inline=False, value="\n".join(
            f"{E(e)} **{lbl}**: {desc}" for key, (lbl, e, desc) in TOPICS.items() if key != "start"))

    elif topic == "register":
        top = ladder.top(gid)
        if ladder.is_custom(gid):
            placement = (f"**Your starting rank:** everyone starts at {rank_label(gid, 0)}. Staff can place you "
                         f"higher when they approve you. {rank_label(gid, top)} can only be earned by winning.\n\n")
        else:
            placement = (
                f"**Your starting rank** comes from your profile:\n"
                f"{rank_label(gid, config.ASCENDANT)}: **Legend** title or {s('likes_ascendant'):,}+ likes\n"
                f"{rank_label(gid, config.VETERAN)}: **Hero** title or {s('likes_veteran'):,}+ likes\n"
                f"{rank_label(gid, config.AMATEUR)}: {s('likes_amateur'):,}+ likes\n"
                f"{rank_label(gid, config.NEWBIE)}: everyone else\n"
                f"{rank_label(gid, top)} can only be earned by winning. Staff can change your placement when "
                f"they approve you.\n\n")
        embed.description = (
            f"**{c('register')} `screenshot:`** your **profile screen** (it must show your Player ID, title and likes).\n\n"
            f"**What happens**\n"
            f"• The bot reads your **Player ID, name, clan tag, title and likes** from the screenshot.\n"
            f"• You see what it read: press **Confirm** if it's right, **Edit** to fix anything, or **Cancel**.\n"
            f"• If it can't read the image, press **Enter details** and type them yourself.\n"
            f"• Staff check your screenshot in Staff Chat and **approve** or **reject** you. You get a DM either way.\n\n"
            + placement
            + f"**Rules**\n"
            f"• One game account (Player ID) can only be registered **once**.\n"
            f"• You need the **verified** role.\n"
            f"• The bot reads up to 3 screenshots per player per hour. After that, type your details.\n"
            f"• Each screen expires after 15 minutes. Just run {c('register')} again.\n\n"
            f"**Changed your in-game name, clan, title or likes?**\n"
            f"{c('update-profile')} `screenshot:` with your profile as it is now. You see **old → new**, press "
            f"**Confirm**, and staff approve it. Your rank, War Coins, record and history stay the same. "
            f"No need to register again. Your **Player ID** can't be changed this way: ask staff."
        )

    elif topic == "challenge":
        expiry = (f"A challenge waits **{utils.minutes_text(s('challenge_expiry_minutes'))}** to be accepted. "
                  "If nobody accepts it by then, it closes by itself and you get a message."
                  if s("challenge_expiry_minutes") else "Challenges **don't expire**.")
        embed.description = (
            f"**{c('challenge')}** in {arena}, two ways:\n"
            f"{E('challenge')} **Direct:** pick an `opponent`. They get **Accept / Decline** in their DMs "
            f"(or on the card, if their DMs are closed). **Decline** deletes the challenge.\n"
            f"📢 **Open:** leave `opponent` empty. The card pings the ranks that play you for coins. "
            f"**Anyone** can press **Request to fight**: you get their rank and record in your DMs and press "
            f"**Approve** (the match starts) or **Reject** (your challenge stays open for the next person).\n\n"
            f"{expiry} Cancel yours any time before it's accepted."
        )
        embed.add_field(name="Required", inline=False, value=(
            f"`tier` {' / '.join(config.TIERS)}\n"
            f"`class` {', '.join(config.SHIP_CLASSES)}"))
        embed.add_field(name="Optional", inline=False, value=(
            "`opponent` the player you want to fight (empty = open challenge)\n"
            "`ship` ship category allowed\n"
            "`equipment` equipment category allowed\n"
            f"`map` one of {len(config.MAPS)} maps, or **Random** (the bot picks)\n"
            f"`betting` War Coins each player bets (empty = **{s('min_bet'):,} WC**, the minimum): the winner takes both\n"
            f"`best-of` {' / '.join(f'Bo{n}' for n in config.BEST_OF)}\n"
            "`tour-name` tournament name\n"
            "`additional-rules` anything else you agree on"))
        embed.add_field(name="➕ Ship & equipment categories", inline=False, value=(
            "Picking a category allows it **and every one above it**:\n"
            f"Ships: {_upto(config.SHIP_CATEGORIES)}\n"
            f"Equipment: {_upto(config.EQUIPMENT_CATEGORIES)}\n"
            "Example: `ship: +Ranked` = Dollars, Gold, Battle Pass and Ranked ships."))
        top = ladder.top(gid)
        mid = ladder.count(gid) // 2
        mid_names = [ladder.name(gid, t) for t in sorted(coin_ranks(gid, mid), reverse=True)]
        any_rank = rank_rules.COIN_RANK_GAP is None
        if any_rank:
            embed.add_field(name="Example", inline=False, value=(
                f"A {rank_label(gid, top)} posts an open challenge with a 100 WC bet.\n"
                f"• Anyone can request it, from {rank_label(gid, 0)} up: the poster **Approves** one and the "
                f"winner takes 200 WC.\n• **Reject** = the challenge stays open for others."))
            coins_rule = f"{E('war_coin')} **Any rank can bet against any rank.** "
        else:
            embed.add_field(name="Example", inline=False, value=(
                f"A {rank_label(gid, top)} posts an open challenge with a 100 WC bet.\n"
                f"• A {rank_label(gid, top - 1)} requests: a **coin match**, winner takes 200 WC.\n"
                f"• A {rank_label(gid, top - 2)} requests: the poster sees **Levels not compatible for earning "
                f"coins**. Approve = a rank-only match, no bet. Reject = the challenge stays open."))
            coins_rule = (f"{E('war_coin')} **Coins only within one rank:** a {rank_label(gid, mid)} plays "
                          f"{', '.join(mid_names[:-1])} and {mid_names[-1]} players for coins. "
                          f"Anyone further away can still play: ranks move, but **no coins and no "
                          f"bet**. You're warned first (\"Levels not compatible for earning coins. Do you wish to continue?\").\n")
        embed.add_field(name="Who you can fight", inline=False, value=(
            coins_rule
            + (f"{E('pending')} **{s('player_daily_limit')} matches a day** per player (resets at midnight, "
               f"{utils.tz_name(gid)} time). Cancelled matches don't count.\n" if s("player_daily_limit") else "")
            + f"{E('pending')} **One match at a time:** you can't send or accept a challenge while you're playing one. "
            "Results waiting for staff don't count.\n"
            f"{E('pending')} **One waiting challenge at a time.** When you join a match, your waiting challenge "
            "is withdrawn automatically.\n"
            + (f"Max **{s('pair_daily_limit')}** matches against the same player per 24h." if s("pair_daily_limit") else "")))

    elif topic == "results":
        hours = s("result_timeout_hours")
        embed.description = (
            "**Match ticket**\n"
            "When a challenge is accepted, the bot opens a **private ticket channel** like `#match-12-you-vs-them`, "
            "posts the rules and pings you both plus the Judges and Organizers. Only the two players and staff can "
            "see it. Use it to sort out the lobby. Everything in it is saved in the transcript.\n\n"
            "**Submitting the result**\n"
            f"The **winner** uses {c('result')} **in the ticket** with 1–10 screenshots "
            f"(or {c('result')} `match:<number>` in {arena}).\n"
            + (f"You have **{hours}h** after accepting. You'll get a reminder {s('deadline_reminder_hours')}h before. "
               f"With no result, the match is closed with no coins paid and bets refunded.\n\n" if hours else
               "There's **no time limit** to play.\n\n")
            + f"**Can't play after all?**\n"
            f"{E('decline')} Press **Cancel match** in the ticket (or on the challenge card) and say why, e.g. you "
            f"don't want to play this opponent. The **Organizers** are pinged:\n"
            f"• **Confirm cancel**: bets are refunded, the ticket closes (transcript saved), and the other player's "
            f"challenge is **posted again** as an open challenge (you can't take it).\n"
            f"• **Keep match**: it stays on. You can also take your request back.\n"
            f"If the other player already won, they can still submit {c('result')}.\n\n"
            + f"**Review (2 steps)**\n"
            f"{E('judge')} **1. Judge** checks the screenshots: Confirm Winner, Other Player Won, or Reject.\n"
            f"{E('accept')} **2. Organizer** gives final approval. This must be a different person from the Judge.\n"
            f"Then coins and bets are paid, ranks update, and the result is posted in "
            f"{_chan(guild, 'ch_results', 'Results')}.\n\n"
            f"**Something wrong?**\n"
            f"{E('dispute')} The loser gets a DM with a **Dispute** button. It sends the result back to the Judges.\n"
            f"{E('decline')} If staff reject a result, the match stays open and the winner can submit again.\n\n"
            "**Closing the ticket**\n"
            + (f"The ticket closes by itself **{close_min} min** after the result is approved. " if close_min else
               f"After the result, an **Organizer** uses {c('close')}. ")
            + "The bot saves an **HTML transcript** (rules, screenshots, timeline, chat) in Transcripts and deletes the ticket."
        )

    elif topic == "coins":
        embed.description = (
            f"**Earning: you play for the bets**\n"
            f"{E('war_coin')} Every coin match has a bet of at least **{s('min_bet'):,} WC** from each player. "
            f"The **winner takes both**"
            + (f", plus **{s('wc_per_win'):,} WC** from the arena" if s("wc_per_win") else "") + ".\n"
            + ("Any rank can bet against any rank.\n" if rank_rules.COIN_RANK_GAP is None else
               "Coins only between players **within one rank** of each other. Further apart: no coins, no bet.\n")
            + ("" if s("max_bet") else "No limit on the bet: bet as much as you both have.\n")
            + f"The coins leaderboard ranks **total earned**, so spending doesn't drop you.\n\n"
            f"**Broke? Use {c('daily')}**\n"
            f"New players start with **{s('daily_coins'):,} WC**. Below **{economy.daily_floor(gid):,} WC** (too low to "
            f"bet)? {c('daily')} gives you **{s('daily_coins'):,} WC** free, once every 24h. It doesn't work while you "
            f"have enough to bet, or while a bet of yours is still in play.\n"
            f"{c('wallet')} shows your balance, coins in play and your last 10 coin changes.\n\n"
            f"**Bets**\n"
            f"Pick the amount with `betting:` on {c('challenge')} (empty = the minimum). Both players bet the same.\n"
            f"• The bot **takes both bets when the challenge is accepted**, so you need the coins then.\n"
            f"• The **winner gets both**. Only the opponent's bet counts as earned.\n"
            f"• The match is voided or closed for no result? **Both bets are refunded.**\n"
            + (f"• The most you can bet is **{s('max_bet'):,} WC**.\n" if s("max_bet") else "")
            + f"\n**Store** ({c('store')} to see stock, {c('redeem')} to buy)\n"
            f"{E('vip')} **VIP**: {price(gid, 'vip'):,} WC · {s('stock_vip')} per month\n"
            f"{E('bundle')} **Bundle**: {price(gid, 'bundle'):,} WC · {s('stock_bundle')} per month\n"
            + (f"Limit: **{s('redeem_limit_per_month')}** item(s) per player per month.\n" if s("redeem_limit_per_month") else "")
            + "Stock is first come, first served and restocks on the 1st of every month.\n"
            "After you redeem, an **Organizer** delivers it in-game. If it can't be delivered, you get a refund."
        )

    elif topic == "ranks":
        need = s("streak_to_move")
        embed.description = (
            "**Ranks** (highest first)\n" + "\n".join(ladder.labels_desc(gid))
            + f"\n\n{E('rank_up')} **{need} wins in a row** = rank up\n"
            f"{E('rank_down')} **{need} losses in a row** = rank down\n"
            f"Your streak resets after every rank change. Rank-ups are announced, and your rank role updates automatically.\n"
            + ("" if rank_rules.COIN_RANK_GAP is None else
               "Rank-only matches (players 2+ ranks apart, no coins) still count for streaks and ranks.\n")
            + "\n"
            f"**Your stats**\n"
            f"{c('profile')}: rank, coins, record, win rate, streaks (add `player:` to see someone else)\n"
            f"{c('history')}: recent completed matches\n"
            f"{c('matches')}: your open challenges and matches\n"
            f"{c('leaderboard')}: Top 10 by **War Coins earned** or **Most Wins**"
            + (f"\n\nLive boards: {_chan(guild, 'ch_leaderboard', '')}" if db.get_id(gid, "ch_leaderboard") else "")
        )

    elif topic == "staff":
        embed.description = (
            f"**Registrations** (Judge or Organizer) in {_chan(guild, 'ch_staff', 'Staff Chat')}\n"
            f"Check the screenshot matches the details. 🤖 means read by the bot, ✏️ means changed by the player. "
            f"To place the player in another rank, pick it in **Change placement** (never the top rank), then "
            f"press **Approve** or **Reject** (with a reason).\n"
            f"**Profile updates** ({c('update-profile')}) show **old → new** with the new screenshot. Approving "
            f"changes only name, clan, title and likes: never rank or coins.\n\n"
            f"**Results** in {_chan(guild, 'ch_review', 'Result Review')}\n"
            f"{E('judge')} **Judge (stage 1):** Confirm Winner · Other Player Won · Reject\n"
            f"{E('accept')} **Organizer (stage 2):** Final Approve · Reject\n"
            f"You can't review your own match, and the Organizer must be a different person from the Judge. "
            f"Disputes come back to stage 1 and are flagged in Staff Chat. Results waiting more than "
            f"{s('review_reminder_hours')}h ping staff.\n\n"
            f"**Live matches**\n"
            f"A player who presses **Cancel match** pings the Judges with a reason. A Judge (or Organizer) presses **Confirm cancel**, which refunds the "
            f"bets, closes the ticket with its transcript and re-posts the other player's challenge, or **Keep match**, which "
            f"keeps it on. You can't decide on your own match. Waiting over {s('review_reminder_hours')}h pings "
            f"the Judges again. Use {c('admin void')} for abandoned or disputed matches. "
            f"Who takes an open challenge is the poster's call, not staff's.\n\n"
            f"**Closing match tickets** (Organizer)\n"
            + (f"Approved matches close by themselves **{close_min} min** after approval. " if close_min else "")
            + f"Use {c('close')} in a finished room, or {c('close')} `match:<number>` anywhere. The match must be "
            f"approved, voided, cancelled or expired. To stop a running match, use {c('admin void')} first.\n"
            f"The transcript is a **.html file**: download it and open it in Chrome.\n\n"
            f"**Store orders** (Organizer) in {_chan(guild, 'ch_orders', 'Store Orders')}\n"
            f"Deliver the item in-game, then press **Delivered**. **Refund** returns the coins and the stock."
        )

    elif topic == "admin":
        embed.description = (
            f"For **Organizers** and the **Server Owner**.\n\n"
            f"{c('admin coins')} `player amount reason`: add or remove War Coins (negative removes)\n"
            f"{c('admin setrank')} `player rank`: change a rank (resets the streak)\n"
            f"{c('admin ban')} / {c('admin unban')} `player`: block or allow a player\n"
            f"{c('admin void')} `match reason`: cancel an unfinished match (no coins, bets refunded)\n"
            f"{c('admin unregister')} `player`: remove a player (they can register again)\n"
            f"{c('admin edit-player')} `player`: fix name, clan, title, likes or Player ID (rank and coins stay)\n"
            f"{c('admin restock')}: refill the store to the monthly amounts\n"
            f"{c('admin stock')} `item amount`: set how many are left this month\n"
            f"{c('admin config')} `setting value`: change a setting (below)\n"
            f"{c('admin backup')}: download the database (bot owner only, private)"
        )
        embed.add_field(name="Settings (current value)", inline=False, value="\n".join(
            f"`{k}` **{db.get_int(gid, k):,}**" for k in config.DEFAULT_SETTINGS)[:1024])

    elif topic == "setup":
        embed.description = (
            f"For server admins (**Manage Server**).\n\n"
            f"{c('setup role-setup')}: **every role in one go**, with a check of what's missing. Staff, verified, "
            f"unverified, the **player** role (e.g. Arena Warrior) and **rank_1 … rank_7**: your own ladder of 3–7 "
            f"ranks, top rank first, named after the roles. Also your **arena_name**, **logo** (shown on every card and "
            f"as the bot's avatar here) and **timezone**\n"
            f"{c('setup reset-ranks')}: go back to the built-in five ranks\n"
            f"{c('setup roles')}: only the staff, verification and player roles\n"
            f"{c('setup rank-roles')}: a Discord role per built-in rank (the bot's role must be **above** them)\n"
            f"{c('setup sync-roles')}: give every registered player their rank role and player role now\n"
            f"{c('setup channels')}: pick the arena channels, **players_chat** and the **ticket_category**\n"
            f"{c('setup clear-channel')}: unset one channel\n"
            f"{c('setup channel-access')}: let the verified role use the player channels and read the result channels\n"
            f"{c('setup post-leaderboard')}: post the live Top 10 boards again\n"
            f"{c('setup view')}: check everything is set\n\n"
            f"**Required:** Result Review and Results channels, plus Judge and Organizer roles.\n"
            f"**For /close:** a Transcripts channel.\n"
            f"**Tickets:** the bot needs **Manage Channels** and **Manage Roles** in the ticket category. Without one, tickets "
            f"open next to the Arena channel.\n"
            f"In every channel the bot needs View Channel, Send Messages, Embed Links and Attach Files."
        )

    elif topic == "commands":
        embed.add_field(name="Players", inline=False, value=(
            f"{c('register')} join the arena\n{c('update-profile')} new name / title / likes\n"
            f"{c('challenge')} start a 1v1 (direct or open)\n{c('result')} submit your win\n"
            f"{c('matches')} your open matches\n{c('profile')} stats\n{c('history')} recent matches\n"
            f"{c('wallet')} coins + coin history\n{c('daily')} free coins when you're broke\n"
            f"{c('leaderboard')} Top 10\n{c('store')} store stock\n{c('redeem')} buy an item\n"
            f"{c('rules')} short rules\n{c('help')} this guide"))
        embed.add_field(name="Organizers", inline=False, value=(
            f"{c('close')} close a match ticket and save the transcript\n"
            f"{c('admin coins')} {c('admin setrank')} {c('admin ban')} {c('admin unban')} {c('admin void')} "
            f"{c('admin unregister')} {c('admin edit-player')} {c('admin restock')} {c('admin stock')} {c('admin config')} {c('admin backup')}"))
        embed.add_field(name="Server admins", inline=False, value=(
            f"{c('setup role-setup')} {c('setup roles')} {c('setup rank-roles')} {c('setup reset-ranks')} "
            f"{c('setup sync-roles')} {c('setup channels')} {c('setup clear-channel')} "
            f"{c('setup view')} {c('setup post-leaderboard')}"))
        embed.add_field(name="Buttons", inline=False, value=(
            "**Accept / Decline / Cancel** on challenges · **Request to fight** and **Approve / Reject** on open "
            "challenges · **Cancel match** in tickets, then **Confirm cancel / Keep match** (Judge or Organizer) · **Dispute** in the loser's DM · "
            "Judge / Organizer review buttons · **Approve / Reject** and **Change placement** on registrations · "
            "**Approve / Reject** profile updates · **Sync roles now** on the role check · "
            "**Delivered / Refund** orders"))

    if _gif_path(topic, gid):
        embed.set_image(url=f"attachment://help-{topic}.gif")
    brand.thumbnail(embed, gid)
    brand.footer(embed, "use the menu below to switch topics", guild_id=gid)
    return embed


# ---------------------------------------------------------------- dropdown
class HelpView(discord.ui.View):
    def __init__(self, owner_id: int, current: str):
        super().__init__(timeout=HELP_TIMEOUT)
        self.owner_id = owner_id
        self.message: discord.Message | None = None
        self.select = discord.ui.Select(placeholder="Pick a help topic…", options=[
            discord.SelectOption(label=lbl, value=key, description=desc[:100], emoji=_option_emoji(e),
                                 default=key == current)
            for key, (lbl, e, desc) in TOPICS.items()])
        self.select.callback = self.switch
        self.add_item(self.select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        brand.use(interaction.guild_id)
        if interaction.user.id != self.owner_id:
            await utils.say(interaction, f"This menu belongs to <@{self.owner_id}>. Use `/help` to open your own.",
                            "error", allowed_mentions=discord.AllowedMentions.none())
            return False
        return True

    async def switch(self, interaction: discord.Interaction):
        topic = self.select.values[0]
        for opt in self.select.options:
            opt.default = opt.value == topic
        await interaction.response.defer()  # uploading the GIF can take a moment
        guild_id = interaction.guild_id
        assert guild_id is not None
        guild = interaction.guild
        assert guild is not None
        gif = gif_file(topic, guild_id)
        await interaction.edit_original_response(embed=page(topic, guild, interaction.client), view=self,
                                                 attachments=[gif] if gif else [])

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


def _option_emoji(name: str):
    """Select options accept unicode or custom emojis; E() may return either form."""
    value = E(name)
    try:
        return discord.PartialEmoji.from_str(value)
    except Exception:
        return None


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="help", description="How to use the arena: every feature explained")
    @app_commands.guild_only()
    @app_commands.describe(topic="Jump straight to a topic")
    @app_commands.choices(topic=[app_commands.Choice(name=lbl, value=key) for key, (lbl, _, _) in TOPICS.items()])
    async def help(self, interaction: discord.Interaction, topic: app_commands.Choice[str] | None = None):
        key = topic.value if topic else "start"
        view = HelpView(interaction.user.id, key)
        guild = interaction.guild
        assert guild is not None
        guild_id = interaction.guild_id
        assert guild_id is not None
        gif = gif_file(key, guild_id)
        if gif:
            await interaction.response.send_message(
                embed=page(key, guild, interaction.client), view=view, file=gif
            )
        else:
            await interaction.response.send_message(embed=page(key, guild, interaction.client), view=view)
        view.message = await interaction.original_response()


async def setup(bot: commands.Bot):
    await bot.add_cog(Help(bot))
