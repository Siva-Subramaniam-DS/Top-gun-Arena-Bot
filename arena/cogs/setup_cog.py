"""/setup: per-server roles, channels, arena name, logo and timezone (so the bot works in many servers)."""
from zoneinfo import available_timezones

import discord
from discord import app_commands
from discord.ext import commands

from .. import brand, config, db, ladder, utils
from ..buttons import btn, handler, make_view
from ..emojis import E, rank_label
from ..services import leaderboard, store
from ..services.players import sync_rank_role


ROLE_NAMES = {"role_judge": "Judge", "role_org": "Organizer", "role_owner": "Server Owner",
              "role_verified": "Verified", "role_unverified": "Unverified", "role_player": "Player"}


# ---------------------------------------------------------------- role checks + status card
def _bad_role(role: discord.Role) -> str | None:
    """Why a role can't be used by the arena (None if it can)."""
    if role.is_default():
        return "@everyone can't be an arena role"
    if role.managed:
        return f"**{role.name}** belongs to a bot or integration, so nobody can be given it"
    return None


def _can_give(guild: discord.Guild, role: discord.Role) -> bool:
    return role < guild.me.top_role


def _stored(guild_id: int, key: str) -> bool:
    """Set on this server with /setup."""
    row = db.one("SELECT value FROM guild_settings WHERE guild_id=? AND key=?", (guild_id, key))
    return bool(row and row["value"])


def _state(guild: discord.Guild, rid: int | None, stored: bool) -> str:
    if rid and guild.get_role(rid) is not None:
        return f"✅ <@&{rid}>"
    return "⚠️ deleted: pick it again" if rid and stored else "❌ not set"


def _ladder_roles(guild: discord.Guild) -> list[tuple[int, int | None, discord.Role | None, bool]]:
    """(slot number, role id, role, set on this server) for every rank, top rank (slot 1) first."""
    custom = ladder.is_custom(guild.id)
    n = ladder.count(guild.id)
    out = []
    for i, rid in enumerate(ladder.slots(guild.id)):
        stored = custom or _stored(guild.id, config.RANK_ROLE_KEYS.get(n - 1 - i, ""))
        out.append((i + 1, rid, guild.get_role(rid) if rid else None, stored))
    return out


def role_problems(guild: discord.Guild) -> list[str]:
    """Everything about the arena roles that needs fixing, as short lines."""
    gid = guild.id
    me = guild.me
    problems = []
    staff = {k: (db.get_id(gid, k), guild.get_role(db.get_id(gid, k) or 0)) for k in config.ROLE_KEYS}
    for key in ("role_judge", "role_org"):
        if staff[key][1] is None:
            problems.append(f"No **{ROLE_NAMES[key]}** role: results can't be reviewed.")
    for key, (rid, role) in staff.items():
        if rid and role is None and _stored(gid, key):
            problems.append(f"The **{ROLE_NAMES[key]}** role was deleted: pick a new one.")
    v, u = staff["role_verified"][0], staff["role_unverified"][0]
    if v and v == u:
        problems.append("**Verified** and **Unverified** are the same role, so nobody can play.")

    ranks = _ladder_roles(guild)
    missing = [str(slot) for slot, rid, role, _ in ranks if role is None]
    if missing and len(missing) < len(ranks):
        problems.append(f"Rank slot{'s' if len(missing) > 1 else ''} {', '.join(missing)} "
                        f"{'have' if len(missing) > 1 else 'has'} no role (or it was deleted).")
    rank_ids = [rid for _, rid, role, _ in ranks if role is not None]
    for key, (rid, role) in staff.items():
        if role is not None and rid in rank_ids:
            problems.append(f"{role.mention} is both the **{ROLE_NAMES[key]}** role and a rank role.")

    give = [role for _, _, role, _ in ranks if role is not None] + [r for r in (staff["role_player"][1],) if r]
    if give and not me.guild_permissions.manage_roles:
        problems.append("I need the **Manage Roles** permission to give rank and player roles.")
    too_high = [r.mention for r in give if not _can_give(guild, r)]
    if too_high:
        problems.append("Move my role **above** " + ", ".join(too_high) + " (Server Settings → Roles), or I can't give "
                        + ("them." if len(too_high) > 1 else "it."))
    if not me.guild_permissions.mention_everyone:
        quiet = [r.mention for _, _, r, _ in ranks if r is not None and not r.mentionable]
        if quiet:
            problems.append("Open challenges can't ping " + ", ".join(quiet) + ": make "
                            + ("them" if len(quiet) > 1 else "it") + " mentionable, or give me **Mention All Roles**.")
    return problems


def roles_card(guild: discord.Guild, notes: list[str] | None = None) -> discord.Embed:
    """Every arena role at a glance: ✅ set · ❌ not set · ⚠️ deleted."""
    gid = guild.id

    def show(key: str) -> str:
        return _state(guild, db.get_id(gid, key), _stored(gid, key))

    problems = role_problems(guild)
    embed = discord.Embed(title=f"{E('arena_logo')} {brand.name(gid)} · Roles",
                          color=config.COLOR_WARN if problems else config.COLOR_OK)
    text = "\n".join(notes or [])
    text += ("\n\n" if text else "") + (f"{E('dispute')} **To fix:**\n" + "\n".join(f"• {p}" for p in problems)
                                        if problems else f"{E('accept')} Every role checks out.")
    embed.description = text[:4096]
    embed.add_field(name="Arena", inline=False, value=arena_lines(guild))
    brand.thumbnail(embed, gid)
    embed.add_field(name="Staff & access", inline=False, value="\n".join(
        f"**{ROLE_NAMES[k]}**: {show(k)}" for k in config.ROLE_KEYS if k != "role_player"))
    embed.add_field(name="Player role (every approved player)", inline=False,
                    value=f"**{ROLE_NAMES['role_player']}**: {show('role_player')}")
    n = ladder.count(gid)
    kind = f"your own ladder · {n} ranks" if ladder.is_custom(gid) else f"built-in · {n} ranks"
    embed.add_field(name=f"Ranks ({kind}, top first)", inline=False, value="\n".join(
        f"`{slot}.` {rank_label(gid, n - slot)}: {_state(guild, rid, stored)}"
        for slot, rid, _, stored in _ladder_roles(guild)))
    brand.footer(embed, "/setup role-setup to change · rank names come from the roles", guild_id=gid)
    return embed


def arena_lines(guild: discord.Guild) -> str:
    """Name, logo and timezone with ✅ / ⚠️."""
    gid = guild.id
    named = db.get_setting(gid, brand.NAME_KEY)
    has_logo = brand.logo(gid) is not None
    zone = db.get_setting(gid, "timezone")
    return "\n".join([
        f"**Name**: {'✅' if named else '⚠️'} {brand.name(gid)}",
        "**Logo**: " + ("✅ saved (also the bot's avatar here)" if has_logo
                         else "⚠️ none: add one with `logo:` (or give the server an icon)"),
        "**Timezone**: " + (f"✅ {zone}" if zone and utils.valid_timezone(zone)
                             else f"⚠️ {config.TIMEZONE} (default): set yours with `timezone:`"),
    ])


TIMEZONES = sorted(available_timezones())


async def timezone_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    text = current.strip().lower().replace(" ", "_")
    hits = [z for z in TIMEZONES if text in z.lower()] if text else ["Asia/Kolkata", "Europe/London", "America/New_York",
                                                                       "UTC", "Asia/Dubai", "Asia/Singapore",
                                                                       "Europe/Berlin", "America/Los_Angeles"]
    hits.sort(key=lambda z: (not z.lower().startswith(text), len(z)))
    return [app_commands.Choice(name=z, value=z) for z in hits[:25]]


def sync_view(guild_id: int) -> discord.ui.View:
    return make_view(btn("setup_sync", guild_id, "Sync roles now", discord.ButtonStyle.primary, "🎭"))


async def sync_all(guild: discord.Guild, also_remove: list[int] = ()) -> dict[str, int]:
    """Give every registered player their rank role and player role now."""
    rows = db.all_("SELECT user_id, rank FROM players WHERE guild_id=? AND status='active'", (guild.id,))
    counts = {"ok": 0, "missing": 0, "failed": 0}
    for r in rows:
        counts[await sync_rank_role(guild, r["user_id"], ladder.clamp(guild.id, r["rank"]), also_remove)] += 1
    return counts


def sync_text(counts: dict[str, int]) -> str:
    lines = [f"{E('accept')} **{counts['ok']}** player(s) checked and updated"]
    if counts["missing"]:
        lines.append(f"➖ {counts['missing']} not in the server any more (skipped)")
    if counts["failed"]:
        lines.append(f"{E('dispute')} {counts['failed']} failed: check my role position and **Manage Roles**")
    return "\n".join(lines)


@handler("setup_sync")
async def sync_button(interaction: discord.Interaction, guild_id: int):
    guild = interaction.guild
    if guild is None or guild.id != guild_id or not utils.is_admin(interaction.user):
        await utils.say(interaction, "Only server admins (**Manage Server**) can sync roles.", "error")
        return
    if not guild.me.guild_permissions.manage_roles:
        await utils.say(interaction, "I need the **Manage Roles** permission.", "error")
        return
    await interaction.response.defer(thinking=True)
    counts = await sync_all(guild)
    await utils.say(interaction, sync_text(counts), "ok" if not counts["failed"] else "warn", title="Roles synced")
    await utils.log_event(guild, f"🎭 {interaction.user.mention} synced arena roles")


def ladder_change_text(guild_id: int, result: dict) -> str:
    moved = result["moved"]
    text = (f"{E('rank_up')} **Ladder updated:** {' → '.join(ladder.name(guild_id, t) for t in range(ladder.count(guild_id)))}"
            + (f"\n{moved} player{'s' if moved != 1 else ''} moved to the matching rank." if moved else ""))
    return text


# ---------------------------------------------------------------- /setup channel-access
PLAY_CHANNELS = ["ch_arena", "ch_registration", "ch_players"]                  # players use commands here
READ_CHANNELS = ["ch_results", "ch_announce", "ch_leaderboard", "ch_deadline"]  # players only read
STAFF_CHANNELS = ["ch_staff", "ch_review", "ch_transcript", "ch_orders", "ch_logs"]  # never touched
PLAY_PERMS = dict(view_channel=True, send_messages=True, read_message_history=True, use_application_commands=True,
                  embed_links=True, attach_files=True)
READ_PERMS = dict(view_channel=True, read_message_history=True, send_messages=False)


async def apply_channel_access(guild: discord.Guild, role: discord.Role) -> list[tuple[str, str, str]]:
    """Let `role` use the player channels and read the result channels. Other permissions it already
    has there are kept; staff channels are never touched.
    Returns (channel name, state, detail) per channel: state = play / read / unset / failed."""
    out = []
    for keys, perms, state in ((PLAY_CHANNELS, PLAY_PERMS, "play"), (READ_CHANNELS, READ_PERMS, "read")):
        for key in keys:
            label = config.CHANNELS[key][0]
            channel = utils.guild_channel(guild, key, fallback=False)
            if channel is None:
                out.append((label, "unset", ""))
                continue
            if not hasattr(channel, "set_permissions"):
                out.append((label, "failed", f"{channel.mention} is a thread: pick a normal channel"))
                continue
            if not channel.permissions_for(guild.me).manage_roles:
                out.append((label, "failed", f"{channel.mention}: I need **Manage Permissions** there"))
                continue
            overwrite = channel.overwrites_for(role)
            overwrite.update(**perms)
            try:
                await channel.set_permissions(role, overwrite=overwrite, reason="Arena: /setup channel-access")
                out.append((label, state, channel.mention))
            except discord.HTTPException as exc:
                out.append((label, "failed", f"{channel.mention}: {exc.text or exc}"))
    return out


def channel_access_text(role: discord.Role, rows: list[tuple[str, str, str]]) -> str:
    def pick(state, detail=True):
        return [d if detail else n for n, s, d in rows if s == state]
    lines = [f"**{role.mention}** now has:"]
    if pick("play"):
        lines.append("💬 **Use commands and chat:** " + ", ".join(pick("play")))
    if pick("read"):
        lines.append("👁️ **Read only:** " + ", ".join(pick("read")))
    if pick("unset", False):
        lines.append("➖ Not set, skipped: " + ", ".join(pick("unset", False)) + " (set them with `/setup channels`)")
    if pick("failed"):
        lines.append(f"{E('dispute')} **Couldn't change:**\n" + "\n".join(f"• {d}" for d in pick("failed")))
    lines.append("\nStaff channels (" + ", ".join(config.CHANNELS[k][0] for k in STAFF_CHANNELS)
                 + ") were not touched. Match tickets set their own permissions (2 players + staff).")
    return "\n".join(lines)


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Setup(commands.GroupCog, group_name="setup", group_description="Configure the arena for this server"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    # ------------------------------------------------------------ everything in one go
    @app_commands.command(name="role-setup",
                          description="Set every arena role, the arena name, logo and timezone, and check them all")
    @app_commands.describe(
        judge="Stage 1: checks screenshots and confirms the winner",
        organizer="Stage 2: final approval, store orders and /admin",
        server_owner="Full powers: can do every step",
        verified="Players must have this role to play",
        unverified="Players with this role can't play",
        player="Given to every approved player automatically (e.g. Arena Warrior)",
        rank_1="TOP rank. Fill rank_1 down: 3 to 7 ranks, each named after its role",
        rank_2="Rank 2 (from the top)",
        rank_3="Rank 3 (the bottom rank of a 3-rank ladder)",
        rank_4="Rank 4",
        rank_5="Rank 5",
        rank_6="Rank 6",
        rank_7="Rank 7 (the bottom rank of a 7-rank ladder)",
        rank_count="How many ranks (3-7). Use it to take ranks off the bottom",
        arena_name="Your arena's name, shown on every card (default: <server name> Arena)",
        logo="Your arena's logo, shown on cards and as the bot's avatar in this server",
        use_server_icon="True: use the server icon as the logo again",
        timezone="Your timezone, e.g. Asia/Kolkata: monthly store restock and times in transcripts",
    )
    @app_commands.autocomplete(timezone=timezone_autocomplete)
    async def role_setup(self, interaction: discord.Interaction,
                         judge: discord.Role | None = None, organizer: discord.Role | None = None,
                         server_owner: discord.Role | None = None, verified: discord.Role | None = None,
                         unverified: discord.Role | None = None, player: discord.Role | None = None,
                         rank_1: discord.Role | None = None, rank_2: discord.Role | None = None,
                         rank_3: discord.Role | None = None, rank_4: discord.Role | None = None,
                         rank_5: discord.Role | None = None, rank_6: discord.Role | None = None,
                         rank_7: discord.Role | None = None,
                         rank_count: app_commands.Range[int, ladder.MIN_RANKS, ladder.MAX_RANKS] | None = None,
                         arena_name: app_commands.Range[str, 1, brand.MAX_NAME] | None = None,
                         logo: discord.Attachment | None = None, use_server_icon: bool | None = None,
                         timezone: str | None = None):
        guild = interaction.guild
        gid = guild.id
        staff = {"role_judge": judge, "role_org": organizer, "role_owner": server_owner,
                 "role_verified": verified, "role_unverified": unverified, "role_player": player}
        given_ranks = {i: r for i, r in enumerate((rank_1, rank_2, rank_3, rank_4, rank_5, rank_6, rank_7)) if r}
        errors = [why for r in list(staff.values()) + list(given_ranks.values()) if r and (why := _bad_role(r))]

        # the rank ladder after this command: current slots (roles that exist here), with the given ones put in
        current = [rid if rid and guild.get_role(rid) is not None else None for rid in ladder.slots(gid)]
        new_slots = (current + [None] * ladder.MAX_RANKS)[:ladder.MAX_RANKS]
        for i, role in given_ranks.items():
            new_slots[i] = role.id
        change_ladder = bool(given_ranks) or (rank_count is not None and rank_count != len(current))
        if change_ladder:
            n = rank_count or max(i + 1 for i, rid in enumerate(new_slots) if rid)
            cut = [f"rank_{i + 1}" for i in given_ranks if i >= n]
            if cut:
                errors.append(f"rank_count is {n}, so {', '.join(cut)} can't be used.")
            new_slots = new_slots[:n]
            gaps = [str(i + 1) for i, rid in enumerate(new_slots) if not rid or guild.get_role(rid) is None]
            dupes = {rid for rid in new_slots if rid and new_slots.count(rid) > 1}
            if n < ladder.MIN_RANKS:
                errors.append(f"A ladder needs at least **{ladder.MIN_RANKS} ranks**: fill rank_1 to rank_{ladder.MIN_RANKS}.")
            elif gaps:
                errors.append(f"Rank slot{'s' if len(gaps) > 1 else ''} {', '.join(gaps)} "
                              f"{'have' if len(gaps) > 1 else 'has'} no role. Fill every slot from rank_1 to rank_{n}.")
            if dupes:
                errors.append("The same role is in two rank slots: " + ", ".join(f"<@&{r}>" for r in dupes))
            if new_slots == current:
                change_ladder = False
        final_ranks = set(new_slots if change_ladder else current) - {None}
        final_staff = {k: (r.id if r else db.get_id(gid, k)) for k, r in staff.items()}
        for key, rid in final_staff.items():
            if rid and rid in final_ranks and (staff[key] is not None or change_ladder):
                errors.append(f"<@&{rid}> can't be both the **{ROLE_NAMES[key]}** role and a rank role.")
        if final_staff["role_verified"] and final_staff["role_verified"] == final_staff["role_unverified"] \
                and (verified or unverified):
            errors.append("**Verified** and **Unverified** can't be the same role.")
        new_name = brand.clean_name(arena_name) if arena_name is not None else None
        if arena_name is not None and new_name is None:
            errors.append("The arena name can't be empty.")
        if logo is not None and use_server_icon:
            errors.append("Pick **either** `logo:` or `use_server_icon:`, not both.")
        elif logo is not None and not (logo.content_type or "").startswith("image/"):
            errors.append("The logo must be an image (PNG, JPG, GIF or WEBP).")
        elif logo is not None and logo.size > brand.MAX_LOGO_UPLOAD:
            errors.append("The logo is too big (8 MB at most).")
        if use_server_icon and guild.icon is None:
            errors.append("This server has no icon. Upload one with `logo:` instead.")
        if timezone is not None and not utils.valid_timezone(timezone.strip()):
            errors.append(f"`{timezone[:60]}` isn't a timezone I know. Pick one from the list, like `Asia/Kolkata`.")
        if errors:
            await utils.say(interaction, "Nothing was changed:\n" + "\n".join(f"• {e}" for e in dict.fromkeys(errors)),
                            "error", title="Role setup", delete_after=60)
            return

        await interaction.response.defer(thinking=True)
        notes = []
        if logo is not None:  # first, so a bad image changes nothing
            try:
                brand.set_logo(gid, await logo.read())
            except (ValueError, discord.HTTPException) as exc:
                await utils.say(interaction, f"Nothing was changed: {exc}", "error", title="Role setup", delete_after=60)
                return
            notes.append("Logo → saved")
        elif use_server_icon:
            await brand.use_server_icon(guild)
            notes.append("Logo → the server icon")
        if new_name is not None and new_name != brand.name(gid):
            brand.set_name(gid, new_name)
            notes.append(f"Arena name → **{new_name}**")
        if timezone is not None:
            db.set_setting(gid, "timezone", timezone.strip())
            notes.append(f"Timezone → {timezone.strip()}")
        if logo is not None or use_server_icon or new_name is not None:
            notes.extend(f"{E('dispute')} I {p}." for p in await brand.apply(guild))
        for key, role in staff.items():
            if role is not None:
                db.set_setting(gid, key, role.id)
                notes.append(f"{ROLE_NAMES[key]} → {role.mention}")
        synced = None
        if change_ladder:
            result = ladder.set_custom(gid, [ladder.entry_for(guild.get_role(rid)) for rid in new_slots])
            notes.append(ladder_change_text(gid, result))
            if guild.me.guild_permissions.manage_roles:
                synced = await sync_all(guild, result["dropped_roles"])
            await leaderboard.refresh(guild)
        elif player is not None and guild.me.guild_permissions.manage_roles:
            synced = await sync_all(guild)
        if synced is not None:
            notes.append(f"🎭 Roles synced: {sync_text(synced)}")
        if not notes:
            notes.append("Nothing changed. Here's what's set:")
        else:
            notes.insert(0, "**Updated**")
            await utils.log_event(guild, f"🎭 {interaction.user.mention} ran /setup role-setup:\n" + "\n".join(notes[1:]))
        await interaction.followup.send(embed=roles_card(guild, notes), view=sync_view(gid))

    @app_commands.command(name="reset-ranks", description="Go back to the built-in five ranks (Newbie to Immortal)")
    @app_commands.describe(confirm="Players move to the matching built-in rank. Pick True to go ahead")
    async def reset_ranks(self, interaction: discord.Interaction, confirm: bool):
        guild = interaction.guild
        if not ladder.is_custom(guild.id):
            await utils.say(interaction, "This server already uses the built-in ranks.", "info")
            return
        if not confirm:
            await utils.say(interaction, "Nothing changed.", "info")
            return
        await interaction.response.defer(thinking=True)
        result = ladder.reset_builtin(guild.id)
        notes = ["**Updated**", ladder_change_text(guild.id, result)]
        if guild.me.guild_permissions.manage_roles:
            notes.append(f"🎭 Roles synced: {sync_text(await sync_all(guild, result['dropped_roles']))}")
        await leaderboard.refresh(guild)
        await utils.log_event(guild, f"🎭 {interaction.user.mention} went back to the built-in ranks")
        await interaction.followup.send(embed=roles_card(guild, notes), view=sync_view(guild.id))

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        """A rank role was renamed or recoloured: the rank follows it."""
        if before.name != after.name or before.color != after.color:
            if ladder.refresh_role(after.guild.id, after):
                await leaderboard.refresh(after.guild)

    # ------------------------------------------------------------ one group at a time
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

    @app_commands.command(name="rank-roles", description="Set the Discord role for each built-in rank")
    async def rank_roles(self, interaction: discord.Interaction, immortal: discord.Role | None = None,
                         ascendant: discord.Role | None = None, veteran: discord.Role | None = None,
                         amateur: discord.Role | None = None, newbie: discord.Role | None = None):
        if ladder.is_custom(interaction.guild_id):
            await utils.say(interaction, "This server uses its own rank ladder. Change rank roles with "
                                         "`/setup role-setup` (rank_1 … rank_7), or go back to the built-in ranks "
                                         "with `/setup reset-ranks`.", "error")
            return
        given = {config.IMMORTAL: immortal, config.ASCENDANT: ascendant, config.VETERAN: veteran,
                 config.AMATEUR: amateur, config.NEWBIE: newbie}
        changed = []
        me = interaction.guild.me
        warn = []
        for tier, role in given.items():
            if role is None:
                continue
            db.set_setting(interaction.guild_id, config.RANK_ROLE_KEYS[tier], role.id)
            changed.append(f"{rank_label(interaction.guild_id, tier)} → {role.mention}")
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
        roles = [r for _, _, r, _ in _ladder_roles(guild) if r is not None]
        roles += [r for r in (guild.get_role(db.get_id(guild.id, "role_player") or 0),) if r is not None]
        if not roles:
            await utils.say(interaction, "No rank roles or player role are set. Use `/setup role-setup` first.", "error")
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
        counts = await sync_all(guild)
        text = sync_text(counts) + "\n\nRoles: " + ", ".join(r.mention for r in roles)
        await utils.say(interaction, text, "ok" if not counts["failed"] else "warn", title="Roles synced")
        await utils.log_event(guild, f"🎭 {interaction.user.mention} synced arena roles for {sum(counts.values())} players")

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

    @app_commands.command(name="channel-access",
                          description="Let a role (e.g. verified) use the player channels and read the result channels")
    @app_commands.describe(role="Who can play (default: the Verified role). Pick @everyone to open it to everybody")
    async def channel_access(self, interaction: discord.Interaction, role: discord.Role | None = None):
        guild = interaction.guild
        if role is None:
            rid = utils.guild_role_id(guild, "role_verified")
            role = guild.get_role(rid) if rid else None
        if role is None:
            await utils.say(interaction, "Pick a role: `/setup channel-access role:@verified` "
                                         "(or set the Verified role first with `/setup role-setup verified:`).", "error")
            return
        if role.managed:
            await utils.say(interaction, f"**{role.name}** belongs to a bot or integration. Pick the players' role.", "error")
            return
        if role.id == utils.guild_role_id(guild, "role_unverified"):
            await utils.say(interaction, "That's the **Unverified** role: those members can't play. "
                                         "Pick the verified role instead.", "error")
            return
        await interaction.response.defer(thinking=True)
        rows = await apply_channel_access(guild, role)
        failed = any(s == "failed" for _, s, _ in rows)
        changed = [n for n, s, _ in rows if s in ("play", "read")]
        await utils.say(interaction, channel_access_text(role, rows), "warn" if failed or not changed else "ok",
                        title="Channel access", allowed_mentions=discord.AllowedMentions.none())
        if changed:
            await utils.log_event(guild, f"🔓 {interaction.user.mention} gave {role.mention} access to: "
                                         + ", ".join(changed))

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
        embed = discord.Embed(title=f"{E('arena_logo')} {brand.name(gid)} · Setup", color=config.COLOR_MAIN)
        brand.thumbnail(embed, gid)
        embed.add_field(name="Arena", inline=False, value=arena_lines(interaction.guild))
        embed.add_field(name="Staff, verification & player roles", inline=False,
                        value="\n".join(f"{ROLE_NAMES[k]}: {role(k)}" for k in config.ROLE_KEYS))
        embed.add_field(name=f"Rank roles ({'your own ladder' if ladder.is_custom(gid) else 'built-in ranks'})",
                        inline=False, value="\n".join(
            f"`{slot}.` {rank_label(gid, ladder.count(gid) - slot)}: {_state(interaction.guild, rid, stored)}"
            for slot, rid, _, stored in _ladder_roles(interaction.guild)))
        cat_id = db.get_id(gid, config.MATCH_CATEGORY_KEY)
        cat = interaction.guild.get_channel(cat_id) if cat_id else None
        embed.add_field(name="Channels", inline=False, value="\n".join(
            f"**{label}**: {chan(k)}" for k, (label, _) in config.CHANNELS.items())
            + f"\n**Ticket category**: {cat.name if cat else '➖ not set (tickets open next to the Arena channel)'}")
        embed.add_field(name="Settings", inline=False, value="\n".join(
            f"`{k}` = **{db.get_int(gid, k)}**" for k in config.DEFAULT_SETTINGS))
        missing = utils.setup_missing(interaction.guild)
        if missing:
            embed.description = (f"{E('dispute')} Required before players can use the arena: "
                                 + ", ".join(f"**{m}**" for m in missing)
                                 + "\nSet them with `/setup role-setup` and `/setup channels`.")
        else:
            embed.description = f"{E('accept')} Arena is ready."
        brand.footer(embed, guild_id=gid)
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
