"""One-time move of the original Topgun server onto normal per-server settings.

The bot started as Topgun Arena, with that server's role ids written in the code. Those ids now go
into the database like any other server's /setup, together with the Topgun name, logo and /help
animations. It only runs in the server that really has these roles (role ids are unique across
Discord) and never overwrites anything already set.

The bot is private to Topgun: allowed() says which servers it may stay in (guilds.py leaves the rest).
"""
import logging
import os

import discord

from . import brand, config, db, ladder

log = logging.getLogger("arena.topgun")

ARENA_NAME = "Topgun Arena"
LOGO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Topgun logo.png")
HELP_GIFS = "topgun"   # arena/assets/help/topgun/
DONE_KEY = "topgun_migrated"
RULES_KEY = "topgun_rules_v2"
# Topgun's match rules, written once (staff can still change them later with /admin config)
RULES = {
    "wc_per_win": 0,           # no extra coins per win: the winner only takes the bets
    "max_bet": 0,              # no bet limit
    "player_daily_limit": 2,   # 2 matches per player per day
}
EXPIRY_KEY = "topgun_expiry_v1"
EXPIRY_MINUTES = 60        # a challenge nobody accepts within 1 hour closes by itself
RANK_ROLE_KEYS = ("role_rank_immortal", "role_rank_ascendant", "role_rank_veteran", "role_rank_amateur",
                  "role_rank_newbie")

PRESET_ROLE_IDS = {
    "role_judge": 1484921581292621905,       # Judge
    "role_org": 1486257224287260764,         # Organizer
    "role_owner": 1503943942335365163,       # Server Owner
    "role_verified": 1449919292790542428,    # verified
    "role_unverified": 1450115092464275456,  # Unverified
    "role_player": 1580840369204240474,      # Arena Warrior (every approved player)
    "role_rank_immortal": 1579472857547808819,
    "role_rank_ascendant": 1579473576787050547,
    "role_rank_veteran": 1579477216331571342,
    "role_rank_amateur": 1579477680783364226,
    "role_rank_newbie": 1579478120619048970,
}


def is_topgun(guild: discord.Guild) -> bool:
    return guild.id == config.TOPGUN_GUILD_ID or guild.get_role(PRESET_ROLE_IDS["role_judge"]) is not None


def allowed(guild: discord.Guild) -> bool:
    """May the bot stay in this server? Topgun, plus any ALLOWED_GUILD_IDS from .env."""
    return guild.id in config.ALLOWED_GUILD_IDS or is_topgun(guild)


def seed(guild_id: int) -> int:
    """Write the preset role ids, name, logo and GIF set where nothing is set yet. Returns how many settings were written."""
    written = 0
    for key, role_id in PRESET_ROLE_IDS.items():
        if db.get_setting(guild_id, key) is None:
            db.set_setting(guild_id, key, role_id)
            written += 1
    if not db.get_setting(guild_id, brand.NAME_KEY):
        brand.set_name(guild_id, ARENA_NAME)
        written += 1
    if brand.logo(guild_id) is None and os.path.isfile(LOGO_FILE):
        with open(LOGO_FILE, "rb") as fh:
            brand.set_logo(guild_id, fh.read())
        written += 1
    if not db.get_setting(guild_id, "help_gifs"):
        db.set_setting(guild_id, "help_gifs", HELP_GIFS)
        written += 1
    db.set_setting(guild_id, DONE_KEY, 1)
    return written


def apply_rules(guild_id: int) -> None:
    """Topgun's match rules and its five rank roles (these overwrite what was set before, once)."""
    for key, value in RULES.items():
        db.set_setting(guild_id, key, value)
    if not ladder.is_custom(guild_id):
        for key in RANK_ROLE_KEYS:
            db.set_setting(guild_id, key, PRESET_ROLE_IDS[key])
    db.set_setting(guild_id, RULES_KEY, 1)


def apply_expiry(guild_id: int) -> int:
    """Turn on the 1-hour accept limit (once). Challenges already waiting get one hour from now.
    Returns how many waiting challenges got a deadline."""
    db.set_setting(guild_id, "challenge_expiry_minutes", EXPIRY_MINUTES)
    cur = db.run("UPDATE matches SET expires_at=? WHERE guild_id=? AND status='pending' AND expires_at IS NULL",
                 (db.now() + EXPIRY_MINUTES * 60, guild_id))
    db.set_setting(guild_id, EXPIRY_KEY, 1)
    return cur.rowcount


def migrate(guild: discord.Guild) -> None:
    if not is_topgun(guild):
        return
    if not db.get_setting(guild.id, DONE_KEY):
        written = seed(guild.id)
        log.info("Topgun settings moved into the database for %s (%d written)", guild.id, written)
    if not db.get_setting(guild.id, RULES_KEY):
        apply_rules(guild.id)
        log.info("Topgun match rules applied for %s: %s", guild.id, RULES)
    if not db.get_setting(guild.id, EXPIRY_KEY):
        waiting = apply_expiry(guild.id)
        log.info("Challenges now close after %s min if nobody accepts (%d waiting ones got a deadline)",
                 EXPIRY_MINUTES, waiting)
