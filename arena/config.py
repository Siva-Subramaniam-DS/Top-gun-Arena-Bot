"""Static configuration: ranks, defaults, store items, emoji fallbacks."""
import os

from dotenv import load_dotenv

load_dotenv()

BOT_NAME = "Topgun Arena"
TOKEN = os.getenv("DISCORD_TOKEN", "")
DB_PATH = os.getenv("DB_PATH", "data/arena.db")
TIMEZONE = os.getenv("TIMEZONE", "Asia/Kolkata")
OWNER_IDS = {int(x) for x in os.getenv("OWNER_IDS", "").replace(" ", "").split(",") if x}

# Brand colours
COLOR_MAIN = 0xE8A33D
COLOR_OK = 0x3BA55D
COLOR_BAD = 0xED4245
COLOR_WARN = 0xFAA61A
COLOR_INFO = 0x5865F2

# ---------------------------------------------------------------- ranks
# index = tier, higher is better
NEWBIE, AMATEUR, VETERAN, ASCENDANT, IMMORTAL = range(5)

RANKS = {
    NEWBIE:    {"key": "newbie",    "name": "Newbie",    "emoji": "rank_newbie",    "color": 0x7CB342},
    AMATEUR:   {"key": "amateur",   "name": "Amateur",   "emoji": "rank_amateur",   "color": 0x90A4AE},
    VETERAN:   {"key": "veteran",   "name": "Veteran",   "emoji": "rank_veteran",   "color": 0x42A5F5},
    ASCENDANT: {"key": "ascendant", "name": "Ascendant", "emoji": "rank_ascendant", "color": 0xAB47BC},
    IMMORTAL:  {"key": "immortal",  "name": "Immortal",  "emoji": "rank_immortal",  "color": 0xFFC107},
}
TOP_RANK = IMMORTAL
BOTTOM_RANK = NEWBIE

# In-game titles a player can pick on /register
TITLES = ["No title", "Hero", "Legend"]

# ---------------------------------------------------------------- /challenge match options
TIERS = ["Tier-3", "Tier-2", "Tier-1"]
SHIP_CLASSES = ["Corvette", "Frigate", "Destroyer", "Cruiser", "Battleship", "Assault Landing Ship",
                "Ekranoplan", "Hovercraft", "Submarine", "Carrier", "Assault Carrier"]
# Picking one category allows it AND every category above it in the list
SHIP_CATEGORIES = ["Dollars", "Gold", "Battle Pass", "Ranked", "Gacha", "Bundle"]
EQUIPMENT_CATEGORIES = ["Dollars", "Gold", "Battle Pass", "Event Pass", "Community", "Ranked", "Gacha", "Bundle"]
MAPS = ["New Storm (2024)", "Arid Frontier", "Islands of Iceland", "Unexplored Rocks", "Arctic", "Lost City",
        "Polar Frontier", "Hidden Dragon", "Monstrous Maelstrom", "Two Samurai", "Stone Peaks", "Viking Bay",
        "Rising Fortress", "Greenlands", "Old Storm"]
RANDOM_MAP = "Random"
BEST_OF = [1, 3, 5]

# ---------------------------------------------------------------- store
STORE_ITEMS = {
    "vip":    {"name": "VIP",    "emoji": "vip"},
    "bundle": {"name": "Bundle", "emoji": "bundle"},
}

# ---------------------------------------------------------------- per-server settings
# Every value here can be changed per server with /admin config
DEFAULT_SETTINGS = {
<<<<<<< Updated upstream
    "wc_per_win": 100,
    "challenge_expiry_minutes": 0,   # 0 = challenges never expire (cancel them with the Cancel button)
    "result_timeout_hours": 72,
=======
    "wc_per_win": 0,                 # extra War Coins the bot pays per approved win (0 = the winner only takes the bets)
    "challenge_expiry_minutes": 0,   # 0 = challenges never expire (cancel them with the Cancel button)
    "result_timeout_hours": 0,       # 0 = accepted matches never expire (players use the Cancel match button)
>>>>>>> Stashed changes
    "pair_daily_limit": 2,
    "streak_to_move": 3,
    "price_vip": 1600,
    "price_bundle": 4000,
    "stock_vip": 3,
    "stock_bundle": 1,
    "redeem_limit_per_month": 1,
    "likes_amateur": 300,
    "likes_veteran": 1000,
    "likes_ascendant": 3000,
    "deadline_reminder_hours": 12,   # remind players this long before the result deadline
    "review_reminder_hours": 6,      # alert staff chat if a result waits this long for review
    "min_bet": 50,                   # every coin match needs a bet of at least this (0 = bets are optional)
    "max_bet": 0,                    # most War Coins a player can bet on one challenge (0 = no limit)
    "bailout_days": 7,               # a player below min_bet is topped up to min_bet at most once per this many days (0 = off)
    "cancel_wait_hours": 24,         # "Cancel match": the other player has this long to answer before it goes through
    "keep_days": 7,                  # finished matches + coin history are deleted from the database after this
}

# Roles and channels configured through /setup (stored per server)
ROLE_KEYS = ["role_judge", "role_org", "role_owner", "role_verified", "role_unverified", "role_player"]
# Built-in role ids for the Topgun server. Role ids are unique across Discord, so these
# only ever match in that server; other servers set their own with /setup roles.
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
RANK_ROLE_KEYS = {tier: f"role_rank_{RANKS[tier]['key']}" for tier in RANKS}
# key -> (label, what it's for). Order = how /setup view lists them.
CHANNELS = {
    "ch_arena":        ("Arena", "Players use /challenge and /result (if set, only allowed here)"),
    "ch_registration": ("Registration", "Players use /register (if set, only allowed here); welcome posts"),
    "ch_players":      ("Players Chat", "Players use /profile /history /matches /leaderboard /store /redeem /rules (if set, only allowed here)"),
    "ch_staff":        ("Staff Chat", "Registration approvals, dispute alerts, overdue review reminders"),
    "ch_review":       ("Result Review", "Judge -> Organizer result review cards (required)"),
    "ch_results":      ("Results", "Approved results with screenshots (required)"),
    "ch_announce":     ("Announcements", "Rank ups/downs and monthly store restock"),
    "ch_deadline":     ("Deadlines", "Expired challenges, result deadline reminders, closed matches"),
    "ch_transcript":   ("Transcripts", "HTML transcript of every closed match room (open in Chrome)"),
    "ch_orders":       ("Store Orders", "Store orders for Organizers to deliver"),
    "ch_leaderboard":  ("Leaderboard", "Auto-updating Top 10 boards"),
    "ch_logs":         ("Bot Log", "Coin changes, staff actions and bot errors"),
}
CHANNEL_KEYS = list(CHANNELS)
# Category where match tickets (private match rooms) are created (set with /setup channels ticket_category:)
MATCH_CATEGORY_KEY = "cat_matches"
# If a channel isn't set, its messages go to this one instead
CHANNEL_FALLBACK = {
    "ch_staff": "ch_review",
    "ch_orders": "ch_staff",
    "ch_announce": "ch_results",
}

# ---------------------------------------------------------------- emojis
# Custom emojis by id (application or server emojis). Checked at startup; anything
# the bot can't find falls back to EMOJI_FALLBACK below.
EMOJI_IDS = {
    "rank_immortal": 1578724538970275943,
    "rank_ascendant": 1578724793795092600,
    "rank_veteran": 1578725021713702952,
    "rank_amateur": 1578724296795095103,
    "war_coin": 1578745254272569554,
    "rank_up": 1578743128368873502,
    "rank_down": 1578743159020593162,
    "stats": 1578740350539800666,
    "store": 1578744534437863565,
    "vip": 1578740454181044234,
    "bundle": 1578746620013707376,
    "loss": 1578742004769357986,
    "win": 1578741918182023279,
    "trophy": 1578740562415190096,
    "pending": 1578740598775484456,
    "dispute": 1578740388280139836,
    "sold_out": 1578741257289605161,
    # still to come: rank_newbie, challenge (crossed swords)
}
# These reuse another emoji when it's available (Confirm/Reject buttons use Win/Lose)
EMOJI_ALIASES = {"accept": "win", "decline": "loss"}

# Upload application emojis with these names (Developer Portal -> your app -> Emojis).
# Anything missing falls back to the unicode emoji below.
EMOJI_FALLBACK = {
    "rank_immortal": "👑",
    "rank_ascendant": "💎",
    "rank_veteran": "🛡️",
    "rank_amateur": "⚔️",
    "rank_newbie": "🌱",
    "war_coin": "🪙",
    "challenge": "⚔️",
    "win": "✅",
    "loss": "❌",
    "streak_win": "🔥",
    "streak_loss": "🧊",
    "rank_up": "⬆️",
    "rank_down": "⬇️",
    "accept": "✅",
    "decline": "✖️",
    "pending": "⏳",
    "dispute": "⚠️",
    "trophy": "🏆",
    "stats": "📊",
    "store": "🛒",
    "vip": "🎟️",
    "bundle": "🎁",
    "sold_out": "🚫",
    "arena_logo": "🎯",
    "judge": "⚖️",
}
