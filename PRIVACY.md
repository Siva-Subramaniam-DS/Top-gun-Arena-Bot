# Arena Bot · Privacy Policy

*Last updated: 17 December 2026*

Arena Bot ("the bot") runs 1v1 arenas in Discord servers. This page explains what it stores, why, and for how long.
The bot is run by its owner (see **Contact** below). It is not made by, or connected to, Discord or any game developer.

## What the bot stores

| Data | Why |
|---|---|
| Discord IDs of users, servers, channels, roles and messages | To know who is who, where to post, and which cards to update |
| Players' in-game details: player ID, in-game name, clan tag, title, like count | To register players and place them in a rank |
| Arena data: rank, War Coins, wins, losses, streaks, bets, matches, store orders, coin history | To run the arena |
| Server settings: chosen roles and channels, arena name, logo image, timezone, rank ladder, `/admin config` values | To set up each server's arena |
| A count of screenshot reads per server per day | To limit automatic reading |

It also keeps text typed into its commands where the arena needs it, such as match rules, a cancel reason or a
rejection reason.

The bot does **not** store passwords, email addresses, payment details or the chat messages in your channels.
It does not use the privileged Discord intents (members, presence, message content).

## Screenshots

* `/register` and `/update-profile` screenshots are posted to the server's staff channel, so staff can check them.
  The bot's database does not keep the image.
* If the bot owner turned on automatic reading, the screenshot is sent to **Google Gemini** to read the details.
  On Google's free tier, Google may use what it receives to improve its products
  (see https://ai.google.dev/gemini-api/terms). Players can always type their details instead.
* Result screenshots are posted in the server's Results channel and in the match transcript.

## Match transcripts

When staff close a match ticket, the bot saves that ticket's messages and images, the match rules and the result
into one `.html` file and posts it in the server's Transcripts channel. That file lives in Discord, not in the
bot's database.

## How long data is kept

* Finished matches and coin history: deleted after the server's `keep_days` setting (7 days by default).
  Results and transcripts stay in Discord.
* Player profiles (rank, coins, record, in-game details): kept while the player is registered. Staff can remove a
  player with `/admin unregister`, which deletes their profile (their past matches stay until the `keep_days` cleanup).
* **If a server removes the bot, all of that server's data is deleted 30 days later.** Adding the bot back before
  then keeps it.
* Daily backups of the database are kept for 7 days, so deleted data is fully gone after that.

## Who can see it

* People in your server see what the bot posts there (cards, results, leaderboards, transcripts) as allowed by
  your channel permissions.
* The bot owner can read the database to run and fix the bot.
* Nothing is sold or shared, apart from screenshots sent to Google Gemini as described above.

## Your choices

* **Players:** ask your server's staff to unregister you, or contact the bot owner to have your data deleted.
* **Server admins:** remove the bot from your server; your server's data is deleted 30 days later. For faster
  deletion, contact the bot owner.

## Contact

Questions or deletion requests: contact the bot owner through the bot's support server or the contact shown on
the bot's profile.

## Changes

If this policy changes, the date at the top changes too. Using the bot after a change means you accept the new version.
