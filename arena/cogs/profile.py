"""/profile, /wallet, /daily, /history, /matches, /leaderboard, /rules"""
import discord
from discord import app_commands
from discord.ext import commands

from .. import brand, config, db, ladder, ui, utils
from ..emojis import E
from ..services import economy, leaderboard
from ..services import players as rank_rules
from ..services.store import price
from ..utils import ts

# coin history reason -> what players see in /wallet
REASON_TEXT = {
    "bet_stake": "Bet taken", "bet_return": "Your bet back", "bet_win": "Bet won", "bet_refund": "Bet refunded",
    "match_win": "Win reward", "daily": "Daily coins", "starting_coins": "Starting coins", "bailout": "Top-up",
    "store_purchase": "Store purchase", "store_refund": "Store refund", "admin_adjust": "Staff",
}

STATUS_TEXT = {
    "pending": "waiting for accept",
    "open": "open challenge: waiting for requests (you pick who plays)",
    "accepted": "live: winner submits `/result`",
    "submitted": "waiting for Judge",
    "judged": "waiting for Organizer",
}


class Profile(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="profile", description="See arena stats for you or another player")
    @app_commands.guild_only()
    async def profile(self, interaction: discord.Interaction, player: discord.Member | None = None):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        target = player or interaction.user
        gid = interaction.guild_id
        assert gid is not None
        p = db.get_player(gid, target.id)
        if p is None or p["status"] != "active":
            who = "You're" if target.id == interaction.user.id else f"{target.display_name} is"
            await utils.say(interaction, f"{who} not a registered arena player yet. Use `/register`.", "error")
            return
        await interaction.response.send_message(embed=ui.profile_card(target, p, gid))

    @app_commands.command(name="daily", description="Free War Coins once a day, when you're too low to bet")
    @app_commands.guild_only()
    async def daily(self, interaction: discord.Interaction):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        gid, uid = interaction.guild_id, interaction.user.id
        assert gid is not None
        try:
            given, balance = economy.claim_daily(gid, uid)
        except economy.DailyRefused as exc:
            await utils.say(interaction, str(exc), "warn", title=f"{E('war_coin')} Daily coins")
            return
        await utils.say(interaction, f"{interaction.user.mention} got **+{given:,} WC** free.\n"
                                     f"Balance: {E('war_coin')} **{balance:,} WC**. Go `/challenge` someone!\n"
                                     f"Next `/daily`: {ts(db.now() + economy.DAILY_SECONDS)}, if you're below "
                                     f"{economy.daily_floor(gid):,} WC then.", "ok", title=f"{E('war_coin')} Daily coins")
        await utils.log_event(interaction.guild, f"{E('war_coin')} {interaction.user.mention} claimed /daily: "
                                                 f"+{given:,} WC (now {balance:,})")
        guild = interaction.guild
        assert guild is not None
        await leaderboard.refresh(guild)

    @app_commands.command(name="wallet", description="Your War Coins and your last 10 coin changes")
    @app_commands.guild_only()
    @app_commands.describe(player="Staff only: see another player's wallet")
    async def wallet(self, interaction: discord.Interaction, player: discord.Member | None = None):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        gid = interaction.guild_id
        assert gid is not None
        target = player or interaction.user
        if target.id != interaction.user.id and not utils.is_staff(interaction.user, gid):
            await utils.say(interaction, "Only staff can see another player's wallet. Use `/profile` for their stats.", "error")
            return
        p = db.get_player(gid, target.id)
        if p is None or p["status"] != "active":
            who = "You're" if target.id == interaction.user.id else f"{target.display_name} is"
            await utils.say(interaction, f"{who} not a registered arena player yet. Use `/register`.", "error")
            return
        assert gid is not None
        held = economy.held_bets(gid, target.id)
        rows = db.all_("SELECT * FROM transactions WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 10",
                       (gid, target.id))
        lines = []
        for r in rows:
            what = REASON_TEXT.get(r["reason"], r["reason"] or "Unknown") or "Unknown"
            ref = r["ref"] or ""
            if ref.startswith("match:"):
                what += f" · Match #{ref[6:]}"
            elif ref.startswith("order:"):
                what += f" · order #{ref[6:]}"
            elif ref and r["reason"] == "admin_adjust":
                what += f": {ref[:60]}"
            lines.append(f"`{r['amount']:+,} WC` {what} → **{r['balance_after']:,}** · {ts(r['created_at'])}")
        embed = discord.Embed(title=f"{E('war_coin')} Wallet · {target.display_name}", color=config.COLOR_MAIN)
        embed.add_field(name="Balance", value=f"**{p['coins']:,} WC**", inline=True)
        embed.add_field(name="In play", value=f"{held:,} WC (bets held)" if held else "—", inline=True)
        embed.add_field(name="Total earned", value=f"{p['total_earned']:,} WC", inline=True)
        assert gid is not None
        hint = economy.daily_hint(gid, target.id)
        if hint and not held:
            embed.add_field(name="Daily coins", value=hint, inline=False)
        embed.add_field(name="Last coin changes", inline=False,
                        value="\n".join(lines)[:1024] or "*No coin changes in the last "
                                                        f"{db.get_int(gid, 'keep_days')} days.*")
        brand.footer(embed, f"coin history is kept {db.get_int(gid, 'keep_days')} days")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="history", description="Last 10 completed matches")
    @app_commands.guild_only()
    async def history(self, interaction: discord.Interaction, player: discord.Member | None = None):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        target = player or interaction.user
        rows = db.all_(
            "SELECT * FROM matches WHERE guild_id=? AND status='approved' AND (challenger_id=? OR opponent_id=?) "
            "ORDER BY approved_at DESC LIMIT 10",
            (interaction.guild_id, target.id, target.id),
        )
        lines = []
        for m in rows:
            won = m["winner_id"] == target.id
            other = m["loser_id"] if won else m["winner_id"]
            icon = E("win") if won else E("loss")
            gain = (m["coins_awarded"] or 0) + 2 * (m["bet"] or 0)
            reward = (f" · +{gain:,} WC" if gain else "") if won else (f" · −{m['bet']:,} WC" if m["bet"] else "")
            lines.append(f"{icon} **#{m['id']}** {'beat' if won else 'lost to'} <@{other}>{reward} · {ts(m['approved_at'])}")
        embed = discord.Embed(title=f"{E('stats')} Match history · {target.display_name}", color=config.COLOR_MAIN,
                              description="\n".join(lines) or "*No completed matches yet.*")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="matches", description="Your open challenges and matches")
    @app_commands.guild_only()
    async def matches(self, interaction: discord.Interaction):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        uid = interaction.user.id
        rows = db.all_(
            "SELECT * FROM matches WHERE guild_id=? AND status IN ('pending','accepted','submitted','judged') "
            "AND (challenger_id=? OR opponent_id=?) ORDER BY id DESC LIMIT 15",
            (interaction.guild_id, uid, uid),
        )
        lines = []
        for m in rows:
            if not m["opponent_id"]:
                lines.append(f"**#{m['id']}** {STATUS_TEXT['open']}")
                continue
            other = m["opponent_id"] if m["challenger_id"] == uid else m["challenger_id"]
            lines.append(f"**#{m['id']}** vs <@{other}> · {STATUS_TEXT.get(m['status'], m['status'])}")
        embed = discord.Embed(title=f"{E('challenge')} Your open matches", color=config.COLOR_INFO,
                              description="\n".join(lines) or "*Nothing open. Use `/challenge` to start one!*")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="leaderboard", description="Top 10 by War Coins or wins")
    @app_commands.guild_only()
    @app_commands.choices(board=[app_commands.Choice(name="War Coins Earned", value="coins"),
                                 app_commands.Choice(name="Most Wins", value="wins")])
    async def leaderboard_cmd(self, interaction: discord.Interaction, board: app_commands.Choice[str] | None = None):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        guild = interaction.guild
        if guild is None:  # guild_only: never happens, but tells the type checker
            return
        embed = leaderboard.wins_embed(guild) if board and board.value == "wins" else leaderboard.coins_embed(guild)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="rules", description="How the arena works")
    @app_commands.guild_only()
    async def rules(self, interaction: discord.Interaction):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        gid = interaction.guild_id
        assert gid is not None
        need = db.get_int(gid, "streak_to_move")
        ranks = "\n".join(ladder.labels_desc(gid))
        embed = discord.Embed(
            title=f"{E('arena_logo')} {brand.name()} · Rules",
            color=config.COLOR_MAIN,
            description=(
                f"**{E('challenge')} Challenges**\n"
                f"`/challenge tier class opponent:@player` (+ map, bet, best-of…) sends a 1v1 to their DMs.\n"
                f"Leave `opponent` empty for an **open challenge**: anyone can ask to take it, you **Approve** "
                f"one or **Reject** (it stays open).\n"
                + ("**Any rank can bet against any rank**, no limit on the bet.\n" if rank_rules.COIN_RANK_GAP is None
                   else "**Coins only within one rank.** Further apart you can still play for rank, with no coins.\n")
                + (f"Challenges wait **{utils.minutes_text(db.get_int(gid, 'challenge_expiry_minutes'))}** to be "
                   "accepted, then close by themselves.\n"
                   if db.get_int(gid, 'challenge_expiry_minutes') else "Challenges don't expire: cancel yours any time before it's accepted.\n")
                + "**One match at a time**, one waiting challenge at a time. "
                + (f"Max **{db.get_int(gid, 'player_daily_limit')}** matches a day per player. "
                   if db.get_int(gid, "player_daily_limit") else "")
                + f"Max **{db.get_int(gid, 'pair_daily_limit')}** matches vs the same player per 24h.\n"
                f"On accept, a **private match room** opens for you two. "
                + ("No time limit: if you can't (or won't) play, press **Cancel match** and say why. A **Judge** "
                   "confirms it, the bets are refunded and the challenge is posted again for the other player.\n\n"
                   if not db.get_int(gid, "result_timeout_hours") else
                   f"Submit the result within **{db.get_int(gid, 'result_timeout_hours')}h**.\n\n")
                + f"**{E('judge')} Results**\n"
                f"The winner submits `/result` in the room with 1–10 screenshots.\n"
                f"A **Judge** confirms it, then an **Organizer** gives final approval.\n"
                f"The loser can **Dispute** from DMs if it's wrong.\n\n"
                f"**{E('war_coin')} Rewards**\n"
                f"Every coin match has a bet (min **{db.get_int(gid, 'min_bet'):,} WC** each). The winner takes both"
                + (f", plus **{db.get_int(gid, 'wc_per_win'):,} WC**" if db.get_int(gid, "wc_per_win") else "") + ".\n"
                + (f"Below {economy.daily_floor(gid):,} WC? `/daily` gives you **{db.get_int(gid, 'daily_coins'):,} WC** "
                   f"free, once every 24h. `/wallet` shows every coin change.\n\n" if db.get_int(gid, "daily_coins") else "\n")
                + f"**{E('rank_up')} Ranks** (highest first)\n{ranks}\n"
                f"**{need} wins in a row** = rank up · **{need} losses in a row** = rank down.\n"
                f"{ladder.name(gid, ladder.top(gid))} is earned only by winning.\n"
                f"Changed your in-game name? Use `/update-profile` with a new screenshot.\n\n"
                f"**{E('store')} Store** (`/store`)\n"
                f"{E('vip')} VIP: {price(gid, 'vip'):,} WC · {E('bundle')} Bundle: {price(gid, 'bundle'):,} WC\n"
                f"Limited stock, first come first served, restocks monthly."
            ),
        )
        brand.thumbnail(embed, gid)
        brand.footer(embed, "/help for the full guide", guild_id=gid)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Profile(bot))
