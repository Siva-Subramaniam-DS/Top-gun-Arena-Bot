"""/setup: per-server roles and channels (so the bot works in many servers)."""
import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, utils
from ..emojis import E, rank_label
from ..services import leaderboard, store
from ..services.players import sync_rank_role


ROLE_NAMES = {"role_judge": "Judge", "role_org": "Organizer", "role_owner": "Server Owner",
              "role_verified": "Verified", "role_unverified": "Unverified", "role_player": "Player"}


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Setup(commands.GroupCog, group_name="setup", group_description="Configure Topgun Arena for this server"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    @app_commands.command(name="roles", description="Set the staff and verification roles")
    @app_commands.describe(
        judge="Stage 1: checks screenshots and confirms the winner",
        organizer="Stage 2: final approval, store orders and /admin",
        server_owner="Full powers: can do every step",
        verified="Players must have this role to play",
        unverified="Players with this role can't play",
        player="Given to every approved player automatically (e.g. Arena Warrior)",
    )
    async def roles(self, interaction: discord.Interaction, judge: discord.Role | None = None,
                    organizer: discord.Role | None = None, server_owner: discord.Role | None = None,
                    verified: discord.Role | None = None, unverified: discord.Role | None = None,
                    player: discord.Role | None = None):
        changed = []
        for key, role in (("role_judge", judge), ("role_org", organizer), ("role_owner", server_owner),
                          ("role_verified", verified), ("role_unverified", unverified), ("role_player", player)):
            if role is not None:
                db.set_setting(interaction.guild_id, key, role.id)
                changed.append(f"{ROLE_NAMES[key]}: {role.mention}")
        msg = "Updated:\n" + "\n".join(changed) if changed else "Nothing changed. Pick at least one role."
        if player is not None:
            if player >= interaction.guild.me.top_role:
                msg += f"\n\n{E('dispute')} My role must be **above** {player.mention} or I can't give it."
            msg += "\nRun `/setup sync-roles` to give it to players who are already registered."
        await utils.say(interaction, msg, "ok" if changed else "warn")

    @app_commands.command(name="rank-roles", description="Set the Discord role for each arena rank")
    async def rank_roles(self, interaction: discord.Interaction, immortal: discord.Role | None = None,
                         ascendant: discord.Role | None = None, veteran: discord.Role | None = None,
                         amateur: discord.Role | None = None, newbie: discord.Role | None = None):
        given = {config.IMMORTAL: immortal, config.ASCENDANT: ascendant, config.VETERAN: veteran,
                 config.AMATEUR: amateur, config.NEWBIE: newbie}
        changed = []
        me = interaction.guild.me
        warn = []
        for tier, role in given.items():
            if role is None:
                continue
            db.set_setting(interaction.guild_id, config.RANK_ROLE_KEYS[tier], role.id)
            changed.append(f"{rank_label(tier)} → {role.mention}")
            if role >= me.top_role:
                warn.append(role.mention)
        msg = "Updated:\n" + "\n".join(changed) if changed else "Nothing changed. Pick at least one role."
        if warn:
            msg += (f"\n\n{E('dispute')} My role must be **above** these roles or I can't assign them: "
                    + ", ".join(warn))
        if changed:
            msg += "\nRun `/setup sync-roles` to update players who are already registered."
        await utils.say(interaction, msg, "ok" if changed and not warn else "warn")

    @app_commands.command(name="sync-roles", description="Give every registered player their rank role and player role now")
    async def sync_roles(self, interaction: discord.Interaction):
        guild = interaction.guild
        keys = list(config.RANK_ROLE_KEYS.values()) + ["role_player"]
        roles = [r for r in (guild.get_role(db.get_id(guild.id, k) or 0) for k in keys) if r is not None]
        if not roles:
            await utils.say(interaction, "No rank roles or player role are set. Use `/setup rank-roles` and "
                                         "`/setup roles player:` first.", "error")
            return
        me = guild.me
        if not me.guild_permissions.manage_roles:
            await utils.say(interaction, "I need the **Manage Roles** permission.", "error")
            return
        too_high = [r.mention for r in roles if r >= me.top_role]
        if too_high:
            await utils.say(interaction, f"{E('dispute')} Move my role **above** these roles first "
                                         f"(Server Settings → Roles): " + ", ".join(too_high), "error")
            return
        await interaction.response.defer(thinking=True)
        rows = db.all_("SELECT user_id, rank FROM players WHERE guild_id=? AND status='active'", (guild.id,))
        counts = {"ok": 0, "missing": 0, "failed": 0}
        for r in rows:
            counts[await sync_rank_role(guild, r["user_id"], r["rank"])] += 1
        lines = [f"{E('accept')} **{counts['ok']}** player(s) checked and updated"]
        if counts["missing"]:
            lines.append(f"➖ {counts['missing']} not in the server any more (skipped)")
        if counts["failed"]:
            lines.append(f"{E('dispute')} {counts['failed']} failed: check my role position and **Manage Roles**")
        lines.append("\nRoles: " + ", ".join(r.mention for r in roles))
        await utils.say(interaction, "\n".join(lines), "ok" if not counts["failed"] else "warn", title="Roles synced")
        await utils.log_event(guild, f"🎭 {interaction.user.mention} synced arena roles for {len(rows)} players")

    @app_commands.command(name="channels", description="Set the arena channels (pick any, run again to change)")
    @app_commands.describe(
        arena="Players use /challenge and /result here (if set, only allowed here)",
        registration="Players use /register here (if set, only allowed here); welcome posts",
        players_chat="Players use /profile /history /matches /leaderboard /store /redeem /rules here",
        ticket_category="Category for match tickets: one private channel per accepted challenge (I need Manage Channels)",
        staff_chat="Registration approvals, dispute alerts, overdue review reminders (staff)",
        result_review="Judge -> Organizer result review cards (staff, required)",
        results="Approved results with screenshots (public, required)",
        announcements="Rank ups/downs and monthly store restock",
        deadlines="Expired challenges, result deadline reminders, closed matches",
        transcripts="HTML transcript of every closed match ticket (staff)",
        store_orders="Store orders for Organizers to deliver (staff)",
        leaderboard="Auto-updating Top 10 boards",
        bot_log="Coin changes, staff actions and bot errors (staff)",
    )
    async def channels(self, interaction: discord.Interaction,
                       arena: discord.TextChannel | None = None,
                       registration: discord.TextChannel | None = None,
                       players_chat: discord.TextChannel | None = None,
                       ticket_category: discord.CategoryChannel | None = None,
                       staff_chat: discord.TextChannel | None = None,
                       result_review: discord.TextChannel | None = None,
                       results: discord.TextChannel | None = None,
                       announcements: discord.TextChannel | None = None,
                       deadlines: discord.TextChannel | None = None,
                       transcripts: discord.TextChannel | None = None,
                       store_orders: discord.TextChannel | None = None,
                       leaderboard: discord.TextChannel | None = None,
                       bot_log: discord.TextChannel | None = None):
        given = {"ch_arena": arena, "ch_registration": registration, "ch_players": players_chat, "ch_staff": staff_chat,
                 "ch_review": result_review, "ch_results": results, "ch_announce": announcements,
                 "ch_deadline": deadlines, "ch_transcript": transcripts, "ch_orders": store_orders,
                 "ch_leaderboard": leaderboard, "ch_logs": bot_log}
        changed, warn = [], []
        me = interaction.guild.me
        for key, channel in given.items():
            if channel is None:
                continue
            db.set_setting(interaction.guild_id, key, channel.id)
            changed.append(f"{config.CHANNELS[key][0]}: {channel.mention}")
            perms = channel.permissions_for(me)
            if not (perms.view_channel and perms.send_messages and perms.embed_links and perms.attach_files):
                warn.append(channel.mention)
        room_warn = False
        if ticket_category is not None:
            db.set_setting(interaction.guild_id, config.MATCH_CATEGORY_KEY, ticket_category.id)
            changed.append(f"Ticket category: **{ticket_category.name}**")
            perms = ticket_category.permissions_for(me)
            room_warn = not (perms.manage_channels and perms.manage_roles)
        msg = "Updated:\n" + "\n".join(changed) if changed else "Nothing changed. Pick at least one channel."
        if warn:
            msg += (f"\n\n{E('dispute')} I need **View Channel, Send Messages, Embed Links and Attach Files** in: "
                    + ", ".join(warn))
        if room_warn:
            msg += (f"\n\n{E('dispute')} I need **Manage Channels** and **Manage Roles** in "
                    f"**{ticket_category.name}** to open match tickets.")
            warn.append(ticket_category.name)
        await utils.say(interaction, msg, "ok" if changed and not warn else "warn")
        if leaderboard is not None:
            await self._reset_leaderboard(interaction.guild)

    @app_commands.command(name="clear-channel", description="Unset one arena channel")
    @app_commands.choices(channel=[app_commands.Choice(name=label, value=key)
                                   for key, (label, _) in config.CHANNELS.items()]
                          + [app_commands.Choice(name="Ticket category", value=config.MATCH_CATEGORY_KEY)])
    async def clear_channel(self, interaction: discord.Interaction, channel: app_commands.Choice[str]):
        db.set_setting(interaction.guild_id, channel.value, None)
        fb = config.CHANNEL_FALLBACK.get(channel.value)
        note = f" Its messages now go to **{config.CHANNELS[fb][0]}**." if fb else ""
        await utils.say(interaction, f"**{channel.name}** channel cleared.{note}", "ok")

    async def _reset_leaderboard(self, guild: discord.Guild) -> None:
        db.set_setting(guild.id, "lb_coins_msg", None)
        db.set_setting(guild.id, "lb_wins_msg", None)
        await leaderboard.refresh(guild)

    @app_commands.command(name="view", description="Show this server's arena setup")
    async def view(self, interaction: discord.Interaction):
        gid = interaction.guild_id

        def role(key):
            rid = utils.guild_role_id(interaction.guild, key)
            return f"<@&{rid}>" if rid else "❌ not set"

        def chan(key):
            cid = db.get_id(gid, key)
            if cid:
                return f"<#{cid}>"
            fb = config.CHANNEL_FALLBACK.get(key)
            return f"➖ not set (uses {config.CHANNELS[fb][0]})" if fb else "➖ not set"

        store.restock_if_new_month(gid)
        embed = discord.Embed(title=f"{E('arena_logo')} {config.BOT_NAME} · Setup", color=config.COLOR_MAIN)
        embed.add_field(name="Staff, verification & player roles", inline=False,
                        value="\n".join(f"{ROLE_NAMES[k]}: {role(k)}" for k in config.ROLE_KEYS))
        embed.add_field(name="Rank roles", inline=False, value="\n".join(
            f"{rank_label(t)}: {role(config.RANK_ROLE_KEYS[t])}" for t in sorted(config.RANKS, reverse=True)))
        cat_id = db.get_id(gid, config.MATCH_CATEGORY_KEY)
        cat = interaction.guild.get_channel(cat_id) if cat_id else None
        embed.add_field(name="Channels", inline=False, value="\n".join(
            f"**{label}**: {chan(k)}" for k, (label, _) in config.CHANNELS.items())
            + f"\n**Ticket category**: {cat.name if cat else '➖ not set (tickets open next to the Arena channel)'}")
        embed.add_field(name="Settings", inline=False, value="\n".join(
            f"`{k}` = **{db.get_int(gid, k)}**" for k in config.DEFAULT_SETTINGS))
        missing = [k for k in ("role_judge", "role_org") if not utils.guild_role_id(interaction.guild, k)]
        missing += [k for k in ("ch_review", "ch_results") if not db.get_id(gid, k)]
        if missing:
            embed.description = f"{E('dispute')} Required before players can use the arena: " + ", ".join(f"`{m}`" for m in missing)
        else:
            embed.description = f"{E('accept')} Arena is ready."
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="post-leaderboard", description="Re-post the Top 10 boards in the leaderboard channel")
    async def post_leaderboard(self, interaction: discord.Interaction):
        if not db.get_id(interaction.guild_id, "ch_leaderboard"):
            await utils.say(interaction, "Set a leaderboard channel first with `/setup channels`.", "error")
            return
        await interaction.response.defer(thinking=True)
        await self._reset_leaderboard(interaction.guild)
        await utils.say(interaction, "Leaderboards posted.", "ok")


async def setup(bot: commands.Bot):
    await bot.add_cog(Setup(bot))
