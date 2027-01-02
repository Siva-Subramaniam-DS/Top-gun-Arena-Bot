# ⚔️ Arena Bot

A Discord bot for **1v1 challenges** in a mobile naval warfare game, with private match tickets, a two-step staff review, **War Coins**,
coin bets, **ranks** that move on win/loss streaks (the built-in 5, or each server's own ladder of 3–7), a monthly redeem **store**, and **HTML match transcripts**.
Players register with one screenshot of their in-game profile, and **Google Gemini** reads the details.

> **Private to Topgun.** The bot only works in the Topgun server. If someone adds it to any other server, it
> DMs the Topgun owner and the bot developer (`ALERT_USER_IDS` in `arena/config.py`) with the server's name,
> owner and who added it, then **leaves that server** straight away (also at startup, for servers added while
> it was offline). Commands used there are refused. A test server can be allowed with `ALLOWED_GUILD_IDS` in `.env`.

The code still keeps every server's data apart: its own name and logo (on every card, and on the
bot itself in that server), players, coins, ranks, stock, settings and timezone.

* Running a server and want the arena? Read **[Add it to your server](#add-it-to-your-server)**.
* Hosting the bot yourself? Start at **[section 2](#2-what-you-need)**.
* What the bot stores: **[PRIVACY.md](PRIVACY.md)** · Rules for using it: **[TERMS.md](TERMS.md)**

---

## Add it to your server

1. Open the bot's invite link and pick your server (you need **Manage Server**).
2. The bot posts a short checklist in your system channel (or DMs the server owner). Then:
   * **`/setup role-setup`**: Judge and Organizer roles, a Player role, 3–7 rank roles (or keep the built-in five),
     your **arena name**, **logo** and **timezone**. Defaults: "*your server name* Arena" and your server icon.
   * **`/setup channels`**: at least **Result Review** and **Results**, plus a category for match tickets.
     Then **`/setup channel-access`** lets your verified role use the player channels and read the result channels.
   * **`/setup view`**: everything ✅? Tell players to use `/register`.
3. Move the bot's role **above** your rank roles and the Player role (Server Settings → Roles).

`/help` explains every feature inside Discord. Until steps 1–2 are done, `/register` and `/challenge` answer
"The arena isn't set up yet" and list what's missing.

**Your data:** the bot stores what the arena needs (players' in-game details, coins, ranks, matches, your
settings and logo). Screenshots stay in Discord. If you remove the bot, your server's data is **deleted after
30 days** (add it back before then and everything is still there). Details in [PRIVACY.md](PRIVACY.md).

---

## Contents

0. [Add it to your server](#add-it-to-your-server)
1. [Features](#1-features)
2. [What you need](#2-what-you-need)
3. [Create the bot in the Discord Developer Portal](#3-create-the-bot-in-the-discord-developer-portal)
4. [Install and run](#4-install-and-run)
5. [Set up a server](#5-set-up-a-server)
6. [How a match works](#6-how-a-match-works)
7. [Player guide](#7-player-guide)
8. [Staff guide](#8-staff-guide)
9. [Commands](#9-commands)
10. [Settings](#10-settings)
11. [Registration with Google Gemini](#11-registration-with-google-gemini)
12. [Match tickets and HTML transcripts](#12-match-tickets-and-html-transcripts)
13. [Data, backups and the database](#13-data-backups-and-the-database)
14. [Custom emojis](#14-custom-emojis)
15. [Project files](#15-project-files)
16. [Troubleshooting](#16-troubleshooting)

---

## 1. Features

| Area | What it does |
|---|---|
| **Registration** | `/register` with a profile screenshot. Gemini reads the Player ID, name, clan tag, title and likes. The player confirms or edits, then staff approve. One game account per player. `/update-profile` for a new name, clan, title or likes (staff approve, rank and coins stay). |
| **Challenges** | `/challenge` with tier, class, ship and equipment categories, map (or random), best-of, tournament name, extra rules and a **War Coin bet** (50 WC minimum). Pick an opponent, or post an **open challenge**: anyone can request it and the poster approves or rejects each request. Any rank can bet against any rank, no bet limit. **2 matches per player per day.** Nothing expires; either player can press **Cancel match** and a **Judge** confirms it (the other player's challenge is then posted again). One match at a time. |
| **Match tickets** | Each accepted challenge gets a **private ticket channel** with the rules, pinging both players and the Judges (Organizers can see it but aren't pinged). |
| **Results** | The winner submits 1–10 screenshots. **Judge** confirms, then an **Organizer** gives final approval. The loser can **dispute**. |
| **Transcripts** | `/close` saves the whole match (rules, result, screenshots, timeline, ticket chat) as one **`.html` file** that opens in Chrome. |
| **War Coins** | The winner takes both bets (players pick the amount). New players start with 100 WC; anyone too low to bet gets 100 WC free with **`/daily`** (once every 24h). **`/wallet`** shows every coin change. The leaderboard ranks **total earned**. |
| **Ranks** | Built in: Newbie → Amateur → Veteran → Ascendant → Immortal. Or a server's **own ladder of 3–7 ranks**, named after its Discord roles (`/setup role-setup`). 3 wins in a row = up, 3 losses = down. Rank roles and the player role (Arena Warrior) sync automatically. |
| **Store** | VIP and Bundle with monthly stock and a monthly limit per player. Organizers deliver and can refund. |
| **Automation** | Reminders for cancel requests and results that wait too long for staff, monthly restock, daily backups and daily database cleanup. Optional challenge expiry and result deadlines (off by default). |
| **Your arena's look** | Every card shows **your arena's name and logo** (`/setup role-setup arena_name: logo:`), and the bot uses them as its nickname and avatar in your server. Custom emojis, no hidden replies, errors remove themselves after 20 seconds. |
| **Help** | `/help` explains every feature in-app, with a topic menu and this server's real settings. |

---

## 2. What you need

* **Python 3.11 or newer**
* A **Discord bot token** (section 3)
* A **Google Gemini API key**: free, optional (section 11)
* A host that keeps the bot running, for example **bot-hosting.net** (Pterodactyl panel)

Python packages (installed from `requirements.txt`): `discord.py`, `python-dotenv`, `tzdata`, `google-genai`, `Pillow`.

---

## 3. Create the bot in the Discord Developer Portal

1. Go to https://discord.com/developers/applications → **New Application** → name it `Arena Bot`.
   **General Information**: set the app icon (the bot's global avatar), a short description, and the
   **Privacy Policy URL** and **Terms of Service URL** (links to `PRIVACY.md` and `TERMS.md`, e.g. on GitHub).
2. **Bot** tab → **Reset Token** → copy the token. You'll put it in `.env`.
   No privileged intents are needed, so leave all three switches **off**.
   Turn **Public Bot** on so other servers can add it (off = only you can invite it).
3. **Installation** / **OAuth2 → URL Generator**:
   * Scopes: `bot`, `applications.commands`
   * Bot permissions:

     | Permission | Used for |
     |---|---|
     | Manage Channels | Creating and deleting match tickets |
     | Manage Roles | Giving rank roles, and setting ticket permissions |
     | View Channels, Send Messages, Send Messages in Threads | Everything |
     | Embed Links, Attach Files | Cards, screenshots, transcripts |
     | Read Message History | Reading the ticket chat for transcripts |
     | Mention Everyone | Pinging the Judge / Organizer roles |
     | Change Nickname | Showing the arena name as the bot's nickname in each server |
   * Open the generated link and invite the bot.
4. Optional: **Emojis** tab → upload custom emojis (section 14). The bot also copies the custom emojis it can see there by itself.

---

## 4. Install and run

### The `.env` file

Copy `.env.example` to `.env` and fill it in. **Never share `.env` or upload it to GitHub.** It's already in `.gitignore`.

| Variable | Example | Meaning |
|---|---|---|
| `DISCORD_TOKEN` | `MTQ…` | The bot token from step 3 |
| `OWNER_IDS` | `123456789012345678` | Your Discord user ID (comma separated for more). Allows `/admin backup` and full powers |
| `TIMEZONE` | `Asia/Kolkata` | Daily backups, and the default for servers that haven't picked one (`/setup role-setup timezone:`) |
| `DB_PATH` | `data/arena.db` | Where the database file lives |
| `GEMINI_API_KEY` | `AIza…` | Optional. Turns on screenshot reading for `/register` |
| `GEMINI_MODEL` | `gemini-2.5-flash,gemini-2.5-flash-lite,gemini-flash-latest` | Optional. Models to try, in order |
| `GEMINI_API_VERSION` | `v1beta` | Optional. Gemini API version (keep `v1beta`: the `-latest` models only exist there) |
| `READER_DAILY_LIMIT` | `50` | Optional. Screenshot reads per server per day (0 = no limit). After that, players type their details |

### Run on your PC

```bash
pip install -r requirements.txt
python main.py
```

The console shows `Synced 17 slash commands` and `Logged in as Arena Bot#…`.
**Run only one copy at a time.** Stop the PC copy before starting the hosted one, or players get double replies.

### Run on bot-hosting (Pterodactyl)

1. Create a **Python** server with Python 3.11+.
2. Upload `main.py`, `requirements.txt`, the `arena/` folder (including `arena/assets/help/`, the /help GIFs, and `arena/Topgun logo.png`) and your `.env` (in **Files**).
3. Set the startup file to `main.py`. Most panels install `requirements.txt` automatically.
   If not, run `pip install -r requirements.txt` in the console.
4. Press **Start** and watch the console for `Logged in as …`.

The database is created on first start. After updating files, press **Restart**.
Columns added by updates are filled in automatically, with no data lost.

---

## 5. Set up a server

Run these as a server admin (**Manage Server**):

```
/setup role-setup  judge:@Judge organizer:@Organizer server_owner:@Owner verified:@verified
                   unverified:@Unverified player:@Arena Warrior
                   rank_1:@Immortal rank_2:@Ascendant rank_3:@Veteran rank_4:@Amateur rank_5:@Newbie
                   arena_name:Sea Wolves Arena logo:<image> timezone:Asia/Kolkata
                   ← every role, your arena's name, logo and timezone in one go;
                     replies with a ✅ / ❌ / ⚠️ check of all of them
/setup channels    arena:#arena registration:#registration players_chat:#players-chat
                   ticket_category:<Match Tickets category> staff_chat:#staff-chat
                   result_review:#result-review results:#results announcements:#announcements
                   deadlines:#deadlines transcripts:#transcripts store_orders:#store-orders
                   leaderboard:#leaderboard bot_log:#bot-log
/setup channel-access role:@verified   ← players can use the player channels, read the result channels
/setup view        ← check that everything is set
```

You can set things a few at a time and run the command again to change one. `/setup clear-channel` unsets a channel.

### Channels

| Channel | Who should see it | What goes there | If not set |
|---|---|---|---|
| **Arena** | Everyone | `/challenge`, challenge cards, short results | Commands work anywhere |
| **Registration** | Everyone | `/register`, "New challenger!" posts | `/register` works anywhere |
| **Players Chat** | Everyone | Players use `/profile` `/history` `/matches` `/leaderboard` `/store` `/redeem` `/rules` here (staff can use them anywhere; `/help` works everywhere) | Those commands work anywhere |
| **Ticket category** | Bot only (each ticket gets its own permissions) | One private **match ticket** per accepted challenge: rules embed, pings both players + the Judge role | Tickets open next to the Arena channel |
| **Staff Chat** | Staff | Registration approvals, dispute alerts, overdue-review pings | Uses Result Review |
| **Result Review** ⭐ | Staff | Judge → Organizer review cards with screenshots | **Required** |
| **Results** ⭐ | Everyone | Approved results with all screenshots | **Required** |
| **Announcements** | Everyone | Rank ups/downs, monthly restock | Uses Results |
| **Deadlines** | Everyone | Expired challenges, deadline reminders, matches closed for no result | Players still get DMs |
| **Transcripts** | Staff | `.html` transcript of every closed match ticket | **Required for `/close`** |
| **Store Orders** | Staff | Orders with **Delivered / Refund** buttons | Uses Staff Chat |
| **Leaderboard** | Everyone | Two auto-updating Top 10 boards | Not posted |
| **Bot Log** | Staff | Coin changes, staff actions, errors | Not posted |

### Roles

| Bot role | Can do |
|---|---|
| **Judge** | Approve registrations, stage 1 result check |
| **Organizer** | Approve registrations, stage 2 final approval, `/close`, store orders, `/admin` |
| **Server Owner** | Everything |
| **verified** | Required to play (`/register`, `/challenge`, `/redeem`) |
| **Unverified** | Blocked from playing |
| **Player** (Arena Warrior) | Given automatically to every approved player, removed on `/admin unregister` |
| **Rank roles** | One per rank. The bot gives the right one on approval and every rank change, and removes the others |

### Rank ladder (built-in or your own)

Every server starts on the **built-in five ranks**: Newbie → Amateur → Veteran → Ascendant → Immortal, with
placement from the profile's title and likes.

A server can use **its own ladder of 3–7 ranks** instead: fill `rank_1` (the **top** rank) down to `rank_3` …
`rank_7` in `/setup role-setup`. Each rank is the Discord role in that slot and takes the role's **name and
colour** (rename the role in Discord and the rank follows). A rank whose name contains a built-in name (e.g.
"Immortal") keeps that rank's emoji; the others get 🎖️.

| | Built-in ranks | Own ladder |
|---|---|---|
| Ranks | 5, fixed names | 3–7, named after the roles |
| Starting rank | From title / likes (below) | Everyone starts at the bottom rank |
| Staff placement | **Change placement** menu on the registration card | Same |
| Top rank | Only won, never given by placement | Same |
| Coins | Any rank vs any rank | Same |

Changing the ladder when players already exist:

* A rank whose **role is still in the ladder** keeps its players, even if it moved to another slot.
* Otherwise players keep their **slot from the top**; if that slot is gone (e.g. 7 → 5 ranks), they go to the new
  bottom rank. Open matches move the same way.
* The bot then syncs everyone's rank roles and removes roles that are no longer ranks.

| To… | Use |
|---|---|
| Add or swap ranks | `/setup role-setup rank_<n>:@Role` |
| Take ranks off the bottom | `/setup role-setup rank_count:<3-7>` |
| Go back to the built-in five | `/setup reset-ranks confirm:True` |

### Arena name, logo and timezone

| Option of `/setup role-setup` | Default | Where it shows |
|---|---|---|
| `arena_name` (up to 32 characters) | "*server name* Arena" | Every card's footer, `/help`, `/rules`, DMs, leaderboards, transcripts, and the bot's **nickname** in your server |
| `logo` (an image) | Your server icon | Footer icon and thumbnail on `/help` `/rules` `/setup`, transcripts, and the bot's **avatar** in your server |
| `use_server_icon:True` | | Go back to the server icon as the logo |
| `timezone` (pick from the list) | `TIMEZONE` from `.env` | Monthly store restock and times in transcripts |

The logo is saved in the database as a 512×512 PNG (Discord's own image links expire). The name and logo are
put on the bot only when they change. If Discord refuses the avatar for a moment, it's tried again at the next restart.

The Topgun server's original role ids (once written in the code) are moved into its settings automatically
on the first start of this version, with the name "Topgun Arena", the Topgun logo and its own `/help` animations
(`arena/topgun.py`). Nothing it already had set is overwritten.

After updating the bot, run `/setup sync-roles` once so players who registered earlier get their roles.

Members with **Manage Server** and the IDs in `OWNER_IDS` always count as Server Owner.

### Checklist

- [ ] The bot's role is **above all rank roles and the player role** (Server Settings → Roles), and it has **Manage Roles**, or it can't give them.
- [ ] The bot can ping the rank roles for open challenges: either the roles are mentionable, or the bot has **Mention @everyone, @here and All Roles** in the Arena channel.
- [ ] The bot has **Manage Channels** and **Manage Roles** in the ticket category.
- [ ] In every arena channel the bot has **View, Send, Embed Links, Attach Files** (`/setup channels` warns you).
- [ ] Organizers can use `/admin`: Server Settings → Integrations → Arena Bot → `/admin` → add the Organizer and Server Owner roles.
- [ ] The bot has **Change Nickname** (it shows your arena name). `/setup role-setup` tells you if it couldn't.
- [ ] `/setup view` says **Arena is ready**.

---

## 6. How a match works

```
/register ──► staff approve ──► /challenge (rules + bet)
                                     │
            direct: opponent Accept / Decline (DM)
            open:   players press Request to fight, poster Approves one
                    (Reject keeps the challenge open)
                                     │ accept: both bets taken (no bet if ranks 2+ apart)
                                     ▼
                     🔒 match ticket opens (rules + pings)
                                     │ play  (can't? Cancel match → Judge confirms → re-posted)
                     winner: /result + 1–10 screenshots
                                     │
            Judge (stage 1) ──► Organizer (stage 2) ──► approved
               ▲     │                                   │ coins + bet paid, ranks, posts, DMs
     dispute ──┘     └─ reject: winner can resubmit       ▼
                       5 min later (or Organizer: /close) ──► HTML transcript, ticket deleted
```

| Step | Who | What happens |
|---|---|---|
| Register | Player | `/register` + screenshot → confirm/edit → card in Staff Chat |
| Placement | Judge / Organizer | **Approve** (rank from title/likes) or **Reject** with a reason |
| Challenge | Player | `/challenge` in Arena. Direct: the opponent gets the full rules with Accept/Decline (Decline deletes it). Open: the card pings the Player role; anyone can press **Request to fight** |
| Request | Poster | Gets each request in DMs (rank + record). **Approve** starts the match, **Reject** keeps the challenge open for others |
| Accept | Opponent / poster | Both bets are taken and the ticket opens. Any other challenge or request either player had waiting is withdrawn |
| Cancel match | Either player, then a Judge (or Organizer) | The player gives a reason; Judges are pinged with **Confirm cancel / Keep match**. Confirm: bets refunded, ticket closed with transcript, the other player's challenge re-posted |
| Submit | Winner | `/result` in the ticket with 1–10 screenshots. The loser gets a **Dispute** button |
| Stage 1 | Judge | Confirm Winner · Other Player Won · Reject |
| Stage 2 | Organizer (not the Judge) | Final Approve · Reject |
| Approved | Bot | Pays coins and the bet, updates ranks and roles, posts in Arena, ticket and Results, DMs both, refreshes leaderboards. The ticket says when it closes by itself (no ping) |
| Close | Bot / Organizer | `auto_close_minutes` (5) after approval the bot saves the HTML transcript in Transcripts and deletes the ticket. An Organizer can `/close` sooner (ticket deleted 10 seconds later) |

---

## 7. Player guide

### Register

`/register screenshot:` your **profile screen**. The bot shows what it read:
**Confirm** · **Edit** · **Cancel** (or **Enter details** if it couldn't read the image).
Staff then approve you, and you get a DM.

Your starting rank (built-in ranks; on a server's own ladder everyone starts at the bottom rank):

| Rank | Requirement |
|---|---|
| 💎 Ascendant | **Legend** title, or 3,000+ likes |
| 🛡️ Veteran | **Hero** title, or 1,000+ likes |
| ⚔️ Amateur | 300+ likes |
| 🌱 Newbie | Everyone else |
| 👑 Immortal | Only earned by winning |

Staff can place you in a different rank (never the top one) when they approve you.

One game account (Player ID) can only be registered once.

### Challenge

`/challenge` in the Arena channel:

| Option | Required | Choices |
|---|---|---|
| `tier` | ✅ | Tier-3, Tier-2, Tier-1 |
| `class` | ✅ | Corvette, Frigate, Destroyer, Cruiser, Battleship, Assault Landing Ship, Ekranoplan, Hovercraft, Submarine, Carrier, Assault Carrier |
| `opponent` | | The player you want to fight. **Leave it empty for an open challenge** |
| `ship` | | +Dollars, +Gold, +Battle Pass, +Ranked, +Gacha, +Bundle |
| `equipment` | | +Dollars, +Gold, +Battle Pass, +Event Pass, +Community, +Ranked, +Gacha, +Bundle |
| `map` | | Random, New Storm (2024), Arid Frontier, Islands of Iceland, Unexplored Rocks, Arctic, Lost City, Polar Frontier, Hidden Dragon, Monstrous Maelstrom, Two Samurai, Stone Peaks, Viking Bay, Rising Fortress, Greenlands, Old Storm |
| `betting` | | War Coins each player bets (empty = the 50 WC minimum) |
| `best-of` | | Best of 1, 3 or 5 |
| `tour-name` | | Tournament name |
| `additional-rules` | | Any extra rules |

* **Ship and equipment categories include everything above the pick.** `ship: +Ranked` allows Dollars, Gold, Battle Pass and Ranked ships.
* **Any rank can bet against any rank, with no upper limit** (`max_bet` 0). An Immortal and a Newbie can play for 5,000 WC each if both have it. (To bring back "coins only within one rank", set `COIN_RANK_GAP = 1` in `arena/services/players.py`.)
* **2 matches per player per day** (`player_daily_limit`), counted from when each match starts, resetting at midnight in the server's timezone. Both players are checked on `/challenge`, on Request, on Accept and on Approve. Cancelled and voided matches don't count.
* **Open challenge:** leave `opponent` empty. The card is posted in Arena with **Request to fight** and pings the Player role (every rank can take it). Anyone can request (same checks: registered, verified, not banned, not playing, enough coins for the bet, pair limit). The poster gets each request in DMs and presses **Approve** (the match starts, other requests are closed) or **Reject** (the challenge stays open; that player can't request it again). Requesters can withdraw.
* **Direct challenge:** the opponent presses **Accept** or **Decline**. Decline deletes the challenge.
* **Challenges wait 1 hour** to be accepted (`challenge_expiry_minutes`, set to 60 on Topgun). If nobody accepts in time, the bot closes it: the card shows **Expired**, the opponent's DM and any requests are closed, the challenger gets a DM (or a reply under the card if their DMs are closed) and the Deadlines channel gets a note. No coins move. The challenger can still cancel any time before it's accepted. `0` = challenges never expire.
* **One match at a time:** you can't send or accept a challenge while you're playing one. Results waiting for staff don't count.
* **One waiting challenge at a time.** When you join a match, your waiting challenge is withdrawn automatically.
* A maximum of 2 matches against the same player per 24h (`pair_daily_limit`), on top of the 2 a day per player.

### Play and submit

When the challenge is accepted, a private ticket `#match-12-you-vs-them` opens. Sort out the lobby there.
The **winner** runs `/result` in the ticket with 1–10 screenshots. There's **no time limit**.
**Can't play, or don't want to play this opponent?** Either player presses **Cancel match** (in the ticket or on the card) and gives a reason. The bot pings the **Judges** (not the Organizers) with three buttons:

* **Confirm cancel** (Judge or Organizer): the match is cancelled, both bets are refunded, the ticket is closed with its transcript, and the **other player's challenge is posted again** in Arena as an open challenge with the same rules and bet, pinging the Player role. The player who cancelled can't take it.
* **Keep match** (Judge or Organizer): the match stays on.
* **Take back** (the player who asked).

Staff can't decide on their own match. If no one answers within `review_reminder_hours`, the Judges are pinged again in Staff Chat. The other player can still submit `/result` if they already won (that drops the cancel request).
An admin can bring back a result deadline with `/admin config result_timeout_hours 72`.

If a result is wrong, the loser presses **Dispute** in their DM and it goes back to the Judges.

### Coins, bets and store

* **You play for the bets.** Every coin match has a bet of at least **50 WC** from each player (players choose more with `betting:`). Both bets are taken on accept and the **winner gets both**. Voided or cancelled matches refund both. There's no fixed reward per win (an admin can add one with `wc_per_win`).
* **Starting coins and `/daily`:** approved players start with **100 WC**. A player below the minimum bet (50 WC) uses **`/daily`** to get **100 WC** free, once every 24 hours. It doesn't work while they can still bet, or while a bet of theirs is in play. There is no automatic top-up.
* **`/wallet`** shows the balance, coins in play (held bets) and the last 10 coin changes with reasons (bet taken, bet won, refund, daily, store…). Staff can add `player:`.
* **Every coin change is in the ledger.** Result cards, the ticket and the DMs show `+100 WC (both bets) → balance` for the winner and `−50 WC (bet lost) → balance` for the loser.
* `/store` shows stock. `/redeem` buys. **VIP 1,600 WC** (3 per month) and **Bundle 4,000 WC** (1 per month), with 1 item per player per month. An Organizer delivers it in-game.

### Ranks and stats

3 wins in a row = rank up, 3 losses in a row = rank down. The streak resets after a rank change.
`/profile` · `/history` · `/matches` · `/leaderboard` (War Coins earned / Most Wins) · `/rules` · `/help`
If your server has a **Players Chat** channel, use these commands there (`/help` works anywhere).

*(The numbers above are the defaults. Your server may change them with `/admin config`, and `/help` always shows the real values.)*

---

## 8. Staff guide

### Judges and Organizers: registrations (Staff Chat)

The card shows the screenshot and the details. **How the details were filled** tells you what the bot read
(🤖) and what the player changed (✏️), including what the screenshot said. Check they match, then **Approve** or
**Reject** (the reason is DMed to the player). To place the player in another rank, pick it in the **Change
placement** menu first (the Approve button updates to match; the top rank isn't in the list). After approval,
use `/admin setrank`.

### Results (Result Review)

| Stage | Who | Buttons |
|---|---|---|
| 1 | **Judge** | **Confirm Winner** · **Other Player Won** (swaps winner) · **Reject** (with reason) |
| 2 | **Organizer** | **Final Approve** · **Reject** |

* Nobody can review their own match, and the Organizer must be a different person from the Judge (admins excepted).
* A dispute sends the result back to stage 1 and alerts Staff Chat.
* A rejected result returns the match to "in progress" and the winner can resubmit.
* Results waiting longer than 6 hours ping the right role in Staff Chat.

### Organizers: closing tickets

**Approved matches close by themselves** `auto_close_minutes` (default 5) after the final approval: the bot posts the
HTML transcript in Transcripts and deletes the ticket. Set it to 0 to always close by hand.
When a match is voided or timed out, the ticket says so (without pinging anyone). Run **`/close`** in the ticket
(or `/close match:12` anywhere) to close it, or to close an approved one sooner. The bot posts the HTML transcript in
Transcripts and deletes the ticket 10 seconds later.
To stop a match that's still running, use `/admin void` first.

### Organizers: store orders (Store Orders)

Deliver the item in-game, then press **Delivered**. **Refund** gives the coins back and returns the stock.

---

## 9. Commands

Every reply is public. Error replies delete themselves after 20 seconds. The only private reply is `/admin backup`.

### Players

| Command | What it does |
|---|---|
| `/help [topic]` | The full in-app guide with a topic menu |
| `/register screenshot` | Join the arena |
| `/update-profile screenshot` | New in-game name, clan, title or likes. Staff approve; rank, coins and stats stay |
| `/challenge tier class [opponent] […]` | Start a 1v1, or an open challenge without `opponent` (see the option table above) |
| `/result screenshot1 [match] [screenshot2–5]` | Winner submits the result (in the match ticket, `match` isn't needed) |
| `/matches` | Your open challenges and matches |
| `/profile [player]` | Rank, coins, record, win rate, streaks |
| `/history [player]` | Recent completed matches, with coins won or lost |
| `/wallet` | Your coins, coins in play and last 10 coin changes (staff: `player:`) |
| `/daily` | 100 WC free once every 24h, only when you're below the minimum bet |
| `/leaderboard [board]` | Top 10: War Coins earned or Most Wins |
| `/store` | Prices and this month's stock |
| `/redeem item` | Buy VIP or Bundle |
| `/rules` | Short rules |

### Organizers

| Command | What it does |
|---|---|
| `/close [match]` | Close a finished match ticket and save the HTML transcript |
| `/admin coins player amount reason` | Add or remove War Coins (negative removes) |
| `/admin setrank player rank` | Set a rank (resets the streak) |
| `/admin ban player reason` · `/admin unban player` | Block or allow a player |
| `/admin void match reason` | Cancel an unfinished match. No coins are paid and bets are refunded |
| `/admin unregister player` | Remove a player. Their open matches are voided, the opponent's bet is refunded and their arena roles are removed |
| `/admin edit-player player [name] [clan] [title] [likes] [player-id]` | Fix a player's details directly. Rank, coins and stats stay |
| `/admin restock` | Refill the store to the monthly amounts |
| `/admin stock item amount` | Set how many are left this month |
| `/admin config setting value` | Change a setting (section 10) |
| `/admin backup` | Download the database (bot owner only, private) |
| `/admin announce [target] [image]` | **Bot owner only.** Write an announcement (title + message, optional picture) in a pop-up, check the private preview, then **Send**: it's posted in the **Bot Log** channel of every server (or `target:This server only`). Servers with no Bot Log channel are skipped and listed. No pings |

### Server admins

| Command | What it does |
|---|---|
| `/setup role-setup` | **Every role in one go**: Judge, Organizer, Server Owner, verified, unverified, player and `rank_1` … `rank_7` (your own ladder, top first; `rank_count` takes ranks off the bottom), plus `arena_name`, `logo`, `use_server_icon` and `timezone`. Checks everything and shows ✅ set · ❌ not set · ⚠️ deleted, plus what to fix (bot role too low, rank roles not mentionable, a role used twice). Any error = nothing is saved. **Sync roles now** button |
| `/setup reset-ranks confirm:True` | Go back to the built-in five ranks (players move to the matching rank) |
| `/setup roles` | Only Judge, Organizer, Server Owner, verified, unverified, player (Arena Warrior) |
| `/setup rank-roles` | A Discord role per **built-in** rank (on an own ladder, use `/setup role-setup`) |
| `/setup sync-roles` | Give every registered player their rank role and player role now |
| `/setup channels` | All arena channels, Players Chat and the ticket category |
| `/setup clear-channel` | Unset one channel |
| `/setup channel-access [role]` | Let a role (default: Verified; `@everyone` works too) **use** Arena, Registration and Players Chat (view, send, use commands, attach files) and **read** Results, Announcements, Leaderboard and Deadlines (view, no sending). Keeps the role's other permissions there; staff channels are never touched. Needs **Manage Permissions** in those channels |
| `/setup view` | Show the setup and settings |
| `/setup post-leaderboard` | Re-post the live Top 10 boards |

---

## 10. Settings

Change with `/admin config setting value`. Each server has its own.

| Setting | Default | Meaning |
|---|---|---|
| `wc_per_win` | 0 | Extra War Coins the bot pays per approved coin-match win (0 = the winner only takes the bets) |
| `min_bet` | 50 | Smallest bet in a coin match; `/daily` works below this (0 = bets optional, `/daily` only at 0 WC) |
| `daily_coins` | 100 | What `/daily` gives (once every 24h) and the starting coins of a new player (0 = off) |
| `challenge_expiry_minutes` | 0 (Topgun: 60) | How long a challenge waits for Accept, then it closes by itself (0 = never expires) |
| `result_timeout_hours` | 0 | Accepted matches with no result are closed after this (0 = never) |
| `deadline_reminder_hours` | 12 | Remind players this long before the result deadline |
| `review_reminder_hours` | 6 | Ping Judge/Organizer if a result waits this long |
| `auto_close_minutes` | 5 | Approved match tickets close by themselves (transcript saved) this long after approval (0 = Organizer uses `/close`) |
| `pair_daily_limit` | 2 | Max matches vs the same player per 24h (0 = no limit) |
| `player_daily_limit` | 2 | Max matches each player plays per day, server time (0 = no limit) |
| `streak_to_move` | 3 | Wins / losses in a row to move rank |
| `max_bet` | 0 | Max War Coins bet per challenge (0 = no limit) |
| `price_vip` / `price_bundle` | 1600 / 4000 | Store prices |
| `stock_vip` / `stock_bundle` | 3 / 1 | Monthly stock (restocks on the 1st) |
| `redeem_limit_per_month` | 1 | Items one player can buy per month (0 = no limit) |
| `likes_amateur` / `likes_veteran` / `likes_ascendant` | 300 / 1000 / 3000 | Placement thresholds |
| `keep_days` | 7 | Days finished matches and coin history stay in the database (0 = forever) |

Arena name, logo and timezone are set with `/setup role-setup` (section 5).
Game options (tiers, classes, categories, maps) are lists at the top of `arena/config.py`, the same for every server. Edit them there and restart.

---

## 11. Registration with Google Gemini

`/register` sends the screenshot to Google Gemini, which reads the **Player ID, name, clan tag, title and likes**.

1. Get a free key at https://aistudio.google.com/apikey
2. Put it in `.env` as `GEMINI_API_KEY=...`, both on your PC and on bot-hosting. Then restart.
3. Optional: `GEMINI_MODEL` lists the models to try in order. If one is busy, the next is used; if all are busy, the first is tried once more after 3 seconds.

* Registration never breaks. With no key, Google down, or an unreadable screenshot, the player types the details instead.
* Each player gets 3 automatic reads per hour, and each server `READER_DAILY_LIMIT` (50) per day, so one busy
  server can't use up your Gemini quota. After that, players type their details for the rest of the day.
* Screenshots are only stored in Discord (the Staff Chat card). The database keeps the details.
* **Privacy:** on Google's free tier, Google may use images to improve its products. Use a paid key if that matters.
* If the key leaks, delete it in AI Studio and make a new one.

---

## 12. Match tickets and HTML transcripts

* **Ticket:** created when the challenge is **accepted**, as `#match-<number>-<player>-vs-<player>` in the ticket category (`/setup channels ticket_category:`). Visible only to the two players, Judges, Organizers and the Server Owner. The first message is the **rules embed** (with the **Cancel match** button), and it **pings both players and the Judge role** (not the Organizers).
* **Inside the ticket:** players chat and the winner uses `/result`. The bot posts the rejection, approval or void notices there.
* **Auto close:** `auto_close_minutes` (5) after a result is approved, the bot saves the transcript and deletes the ticket by itself.
* **`/close` (Organizer):** only for finished matches (approved, voided, expired). The bot reads the whole ticket and builds the transcript.
* **Transcript:** one `.html` file posted in Transcripts with a summary card. **Download it and open it in Chrome.** It contains:
  * players, ranks and the winner
  * all match rules
  * the result: reward, bet, Judge and Organizer
  * the result screenshots (click to zoom)
  * the full timeline
  * the ticket chat, including images and embeds
* **Images are built into the file**, so it keeps working after Discord's links expire. Large images are shrunk automatically to stay under Discord's upload limit.
* **A ticket deleted by hand** is noticed. A running match then carries on in the Arena channel.

---

## 13. Data, backups and the database

Everything is in one SQLite file: `data/arena.db`.

### What is kept

| Kept forever | Deleted after `keep_days` (7) |
|---|---|
| **Players:** coins, total earned, rank, wins/losses, streaks, in-game details | Finished matches whose ticket is closed (or that never had one) and their timeline |
| Server settings, arena name and logo, store stock | Coin history (`transactions`) |
| Running matches, and finished ones whose ticket isn't closed yet | Delivered/refunded orders from earlier months (this month's are kept for the monthly limit) |
| | Rejected registrations |

**Servers that remove the bot:** all of that server's data is deleted **30 days** later (`LEFT_GUILD_KEEP_DAYS`
in `config.py`). Adding the bot back before then keeps everything. Removals while the bot was offline are noticed at startup.

The cleanup runs once a day and then shrinks the file. The full story of each match stays in Discord:
the Results post and the HTML transcript. As a result, `/history` and `/matches` only show the last 7 days.

### Backups

* **Automatic:** `backups/arena_YYYY-MM-DD.db` every day. The last 7 are kept.
* **Manual:** `/admin backup` (bot owner) sends you the file privately.
* Download `data/arena.db` from the bot-hosting file manager now and then, to keep your own copy.

### Looking inside

1. **VS Code:** install the **SQLite Viewer** extension, then click the `.db` file.
2. **[DB Browser for SQLite](https://sqlitebrowser.org)** (free): open the file → **Browse Data**.
3. **Terminal:** `python tools/view_db.py` (list tables), `python tools/view_db.py players`, or `python tools/view_db.py --sql "SELECT …"`. It opens the file read-only.
4. **Demo data:** `python tools/make_demo_db.py` builds `demo/arena_demo.db` with sample players and matches.

| Table | One row per | Main columns |
|---|---|---|
| `players` | player per server | `rank` (0 = bottom rank: 0 Newbie … 4 Immortal on the built-in ladder), `coins`, `total_earned`, `wins`, `losses`, `streak`, `status`, `banned`, `ingame_id`, `ingame_name`, `clan_tag`, `title`, `likes`, `reg_source`, `pending_update` (/update-profile waiting for staff), `daily_at` (last `/daily`), `bailout_at` (old, unused) |
| `matches` | challenge | `status`, rules (`tier`, `ship_class`, `ship_cat`, `equip_cat`, `map`, `best_of`, `tour_name`, `rules`), `bet`, `bet_held`, `open_call` (open challenge: `opponent_id` is 0 until accepted), `no_coins` (ranks 2+ apart), `cancel_req_by` / `cancel_req_at` / `cancel_reason` / `cancel_note_*` / `cancel_reminded` (Cancel match waiting for a Judge), `winner_id`, `judge_id`, `approver_id`, `room_channel_id`, `closed_at`, `transcript_message_id` |
| `match_requests` | request to take an open challenge | `match_id`, `user_id`, `status` (pending / approved / rejected / withdrawn / closed), where the poster's request card is |
| `match_events` | thing that happened in a match | `event`, `actor_id`, `detail` (the transcript timeline) |
| `transactions` | coin change | `amount`, `balance_after`, `reason` (match_win, bet_stake, bet_win, bet_return, bet_refund, daily, starting_coins, bailout (old), store_purchase, store_refund, admin_adjust) |
| `orders` | store purchase | `item`, `price`, `month`, `status` |
| `store_stock` | item per server | `remaining` |
| `guild_settings` | setting per server | channel/role IDs, `/admin config` values, `rank_ladder` (a server's own ladder: JSON, top rank first), `arena_name`, `timezone`, `help_gifs` (`topgun` = the Topgun animations), `welcome_sent` |
| `guild_logos` | server | `image` (the arena logo, 512×512 PNG) |
| `guild_presence` | server that removed the bot | `left_at` (its data is deleted 30 days later) |
| `reader_usage` | server per day | `count` (screenshot reads today, for `READER_DAILY_LIMIT`) |

Match status flow: `pending → accepted → submitted → judged → approved`, or `declined / expired / cancelled / void`.
IDs are Discord IDs. Times are Unix seconds (`datetime(created_at, 'unixepoch')` in SQL).
**Don't edit the live file while the bot is running.** Use `/admin` commands instead.

---

## 14. Custom emojis

The custom emojis are set by ID in `arena/config.py` → `EMOJI_IDS`. On startup the bot **copies each one it can
see into its application emojis** (Developer Portal → your app → Emojis), named after its key, so they show in every
server, not only the one that owns them. The console lists any it can't find; those show the normal emoji instead.

Not set yet: `rank_newbie` and `challenge` (crossed swords). Optional: `streak_win`, `streak_loss`, `judge`, `arena_logo`.
Instead of IDs, you can upload application emojis with these exact names (128×128 PNG, under 256 KB):

| Name | Fallback | Name | Fallback |
|---|---|---|---|
| `rank_immortal` | 👑 | `accept` (uses `win`) | ✅ |
| `rank_ascendant` | 💎 | `decline` (uses `loss`) | ✖️ |
| `rank_veteran` | 🛡️ | `pending` | ⏳ |
| `rank_amateur` | ⚔️ | `dispute` | ⚠️ |
| `rank_newbie` | 🌱 | `judge` | ⚖️ |
| `war_coin` | 🪙 | `trophy` | 🏆 |
| `challenge` | ⚔️ | `stats` | 📊 |
| `win` | ✅ | `store` | 🛒 |
| `loss` | ❌ | `vip` | 🎟️ |
| `streak_win` | 🔥 | `bundle` | 🎁 |
| `streak_loss` | 🧊 | `sold_out` | 🚫 |
| `rank_up` | ⬆️ | `arena_logo` | 🎯 |
| `rank_down` | ⬇️ | | |

---

## 15. Project files

```
main.py                  starts the bot, loads the cogs, syncs slash commands
requirements.txt         Python packages
.env.example             template for .env (secrets)
arena/
  config.py              ranks, game options, maps, default settings, channels, emoji IDs
  db.py                  SQLite tables, migrations, cleanup, backup
  utils.py               permissions, channels, DMs, embed replies
  ui.py                  all cards (challenge, review, result, profile, rules)
  buttons.py             persistent buttons and menus that survive restarts
  ladder.py              each server's rank ladder (built-in 5 or its own 3-7)
  brand.py               each server's arena name + logo (footers, bot nickname/avatar)
  topgun.py              one-time move of the Topgun server's built-in role ids into its settings
  emojis.py              custom emoji lookup with fallbacks, copies emojis to the application
  services/
    reader.py            Gemini screenshot reader
    bets.py              holding, paying and refunding bets
    economy.py           every War Coin change (with ledger)
    transcript.py        HTML transcript builder
    players.py           placement and rank rules, rank roles
    leaderboard.py       Top 10 boards
    store.py             prices, stock, restock
  cogs/
    register.py          /register + registration review
    challenge.py         /challenge (direct + open), requests, Accept/Decline/Cancel, Cancel match
    rooms.py             match tickets + /close (transcript, then delete)
    results.py           /result, Judge/Organizer review, disputes, payouts
    profile.py           /profile /history /matches /leaderboard /rules
    store_cog.py         /store /redeem + order buttons
    admin.py             /admin …
    setup_cog.py         /setup …
    tasks.py             background jobs (expiry, reminders, restock, backups, cleanup)
    guilds.py            joining / leaving servers: welcome checklist, branding at startup
    help_cog.py          /help (one page per topic, with an animated GIF on 7 of them)
  assets/help/           the /help GIFs: <topic>.gif (delete one and that page simply has no animation)
  assets/help/topgun/    Topgun's own versions (servers with help_gifs=topgun get these first)
  Topgun logo.png        the Topgun logo (saved into its settings on first start)
PRIVACY.md / TERMS.md    privacy policy and terms (link them in the Developer Portal)
tools/
  view_db.py             read-only database viewer
  make_demo_db.py        builds a demo database
```

---

## 16. Troubleshooting

| Problem | Fix |
|---|---|
| Slash commands don't show | Wait a minute and restart Discord (Ctrl+R). Check that the invite used the `applications.commands` scope |
| "The application did not respond" | The bot is offline or two copies are running. Check the console, and run only one copy |
| No match ticket is created | Give the bot **Manage Channels** and **Manage Roles** in the ticket category. Matches still work in the Arena channel |
| "Please use this command in #players-chat" | Players Chat is set, so player commands only work there. Unset it with `/setup clear-channel` |
| `/close` says to set Transcripts | `/setup channels transcripts:#transcripts` |
| `/close` says the match isn't finished | Approve the result first, or `/admin void` it |
| Rank roles aren't given | Move the bot's role **above** the rank roles and the player role, then run `/setup sync-roles`. `/setup role-setup` (no options) lists what's wrong |
| Open challenges don't ping anyone | Set the rank roles (`/setup role-setup`), and let the bot mention them (mentionable roles, or **Mention All Roles** permission) |
| "Rank slot 3 has no role" | An own ladder needs a role in every slot from `rank_1` down. Fill the gap, or lower `rank_count` |
| A player changed their in-game name | They use `/update-profile` with a new screenshot. Staff can also use `/admin edit-player`. Don't unregister them: that wipes coins and stats |
| `/admin` is missing for Organizers | Server Settings → Integrations → Arena Bot → `/admin` → allow the Organizer role |
| `/register` always asks to type details | Check `GEMINI_API_KEY` in `.env` and restart. The console shows Gemini errors. "Used all of today's automatic screenshot reads" = the server hit `READER_DAILY_LIMIT` |
| "The arena isn't set up yet" | It lists what's missing: `/setup role-setup` (Judge, Organizer) and `/setup channels` (Result Review, Results) |
| The bot's nickname / avatar didn't change | Give it **Change Nickname**. Discord limits how often avatars change: it tries again at the next restart. The cards show the new name and logo right away |
| Emojis show as plain unicode | See section 14. The console lists the missing emoji IDs |
| A transcript has no images | The images were too large together, so the bot dropped them to fit Discord's upload limit. Screenshots are always tried first |
| Accept fails with "needs X WC" | One player doesn't have enough coins for the bet any more. The challenge stays open |
| A player has 0 WC and can't bet | `/daily` (100 WC, once every 24h). Until then staff can use `/admin coins` |
| "I won but didn't get coins" | The winner gets both bets, nothing extra (`wc_per_win` is 0). `/wallet` shows the exact changes |
| "You've already played 2 matches today" | The per-player daily limit (`player_daily_limit`). It resets at midnight, server time |
| A live match is stuck (nobody plays) | Either player presses **Cancel match**; a Judge confirms it. Staff can always `/admin void` it |
