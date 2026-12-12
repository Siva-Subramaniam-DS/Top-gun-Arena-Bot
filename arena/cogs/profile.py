"""/profile, /history, /matches, /leaderboard, /rules"""
import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, ui, utils
from ..emojis import E, rank_label
from ..services import leaderboard
from ..services.store import price
from ..utils import ts

STATUS_TEXT = {
    "pending": "waiting for accept",
<<<<<<< Updated upstream
    "open": "open challenge: waiting for anyone to accept",
=======
    "open": "open challenge: waiting for requests (you pick who plays)",
>>>>>>> Stashed changes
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
        p = db.get_player(interaction.guild_id, target.id)
        if p is None or p["status"] != "active":
            who = "You're" if target.id == interaction.user.id else f"{target.display_name} is"
            await utils.say(interaction, f"{who} not a registered arena player yet. Use `/register`.", "error")
            return
        await interaction.response.send_message(embed=ui.profile_card(target, p, interaction.guild_id))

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
            reward = f" · +{m['coins_awarded']:,} WC" if won else ""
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
        embed = leaderboard.wins_embed(interaction.guild) if board and board.value == "wins" else leaderboard.coins_embed(interaction.guild)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="rules", description="How Topgun Arena works")
    @app_commands.guild_only()
    async def rules(self, interaction: discord.Interaction):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        gid = interaction.guild_id
        need = db.get_int(gid, "streak_to_move")
        ranks = "\n".join(rank_label(t) for t in sorted(config.RANKS, reverse=True))
        embed = discord.Embed(
            title=f"{E('arena_logo')} {config.BOT_NAME} · Rules",
            color=config.COLOR_MAIN,
            description=(
                f"**{E('challenge')} Challenges**\n"
                f"`/challenge tier class opponent:@player` (+ map, bet, best-of…) sends a 1v1 to their DMs.\n"
<<<<<<< Updated upstream
                f"Leave `opponent` empty for an **open challenge**: anyone your rank or lower can accept it.\n"
                f"**Challenge up, never down:** you can only challenge your rank or higher.\n"
=======
                f"Leave `opponent` empty for an **open challenge**: anyone can ask to take it, you **Approve** "
                f"one or **Reject** (it stays open).\n"
                f"**Coins only within one rank.** Further apart you can still play for rank, with no coins.\n"
>>>>>>> Stashed changes
                + (f"Challenges wait **{db.get_int(gid, 'challenge_expiry_minutes')} min** for an answer.\n"
                   if db.get_int(gid, 'challenge_expiry_minutes') else "Challenges don't expire: cancel yours any time before it's accepted.\n")
                + f"**One match at a time**, one waiting challenge at a time. "
                f"Max **{db.get_int(gid, 'pair_daily_limit')}** matches vs the same player per 24h.\n"
<<<<<<< Updated upstream
                f"On accept, a **private match room** opens for you two.\n\n"
                f"**{E('judge')} Results**\n"
=======
                f"On accept, a **private match room** opens for you two. "
                + ("No time limit: if you can't play, press **Cancel match** "
                   f"(the other player agrees, or it's cancelled after {db.get_int(gid, 'cancel_wait_hours')}h).\n\n"
                   if not db.get_int(gid, "result_timeout_hours") else
                   f"Submit the result within **{db.get_int(gid, 'result_timeout_hours')}h**.\n\n")
                + f"**{E('judge')} Results**\n"
>>>>>>> Stashed changes
                f"The winner submits `/result` in the room with 1–5 screenshots.\n"
                f"A **Judge** confirms it, then an **Organizer** gives final approval.\n"
                f"The loser can **Dispute** from DMs if it's wrong.\n\n"
                f"**{E('war_coin')} Rewards**\n"
                f"Every coin match has a bet (min **{db.get_int(gid, 'min_bet'):,} WC** each). The winner takes both"
                + (f", plus **{db.get_int(gid, 'wc_per_win'):,} WC**" if db.get_int(gid, "wc_per_win") else "") + ".\n"
                f"Below {db.get_int(gid, 'min_bet'):,} WC? You're topped back up, once every "
                f"{db.get_int(gid, 'bailout_days')} days.\n\n"
                f"**{E('rank_up')} Ranks** (highest first)\n{ranks}\n"
                f"**{need} wins in a row** = rank up · **{need} losses in a row** = rank down.\n"
                f"Immortal is earned only by winning.\n"
                f"Changed your in-game name? Use `/update-profile` with a new screenshot.\n\n"
                f"**{E('store')} Store** (`/store`)\n"
                f"{E('vip')} VIP: {price(gid, 'vip'):,} WC · {E('bundle')} Bundle: {price(gid, 'bundle'):,} WC\n"
                f"Limited stock, first come first served, restocks monthly."
            ),
        )
        embed.set_footer(text=f"{config.BOT_NAME} · /help for the full guide")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Profile(bot))
