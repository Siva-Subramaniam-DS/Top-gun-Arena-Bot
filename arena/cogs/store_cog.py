"""/store, /redeem and order delivery buttons for Organizers."""
import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, utils
from ..buttons import ReasonModal, btn, handler, make_view
from ..emojis import E, coins
from ..services import economy, leaderboard, store
from ..utils import ts


def order_card(o, state_note: str | None = None) -> discord.Embed:
    item = config.STORE_ITEMS[o["item"]]
    color = {"pending": config.COLOR_WARN, "delivered": config.COLOR_OK, "refunded": config.COLOR_BAD}[o["status"]]
    embed = discord.Embed(title=f"{E('store')} Order #{o['id']} · {E(item['emoji'])} {item['name']}", color=color)
    embed.add_field(name="Player", value=f"<@{o['user_id']}>", inline=True)
    embed.add_field(name="Paid", value=coins(o["price"]), inline=True)
    embed.add_field(name="Ordered", value=ts(o["created_at"]), inline=True)
    p = db.get_player(o["guild_id"], o["user_id"])
    if p is not None:
        embed.add_field(name="In-game", value=f"{p['ingame_name'] or '—'} · ID `{p['ingame_id'] or '—'}`", inline=False)
    status = {"pending": f"{E('pending')} Waiting for an Organizer to deliver in-game",
              "delivered": f"{E('accept')} Delivered by <@{o['handled_by']}>",
              "refunded": f"{E('decline')} Refunded by <@{o['handled_by']}>"}[o["status"]]
    embed.description = status + (f"\n{state_note}" if state_note else "")
    embed.set_footer(text=config.BOT_NAME)
    return embed


class Store(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="store", description="See the War Coin store and this month's stock")
    @app_commands.guild_only()
    async def store_cmd(self, interaction: discord.Interaction):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        gid = interaction.guild_id
        store.restock_if_new_month(gid)
        p = db.get_player(gid, interaction.user.id)
        embed = discord.Embed(title=f"{E('store')} {config.BOT_NAME} Store", color=config.COLOR_MAIN,
                              description="Spend your War Coins on real in-game rewards.\n"
                                          "Limited stock, first come first served. Restocks on the 1st of every month.")
        for key, item in config.STORE_ITEMS.items():
            left = store.remaining(gid, key)
            stock = f"{left} left" if left > 0 else f"{E('sold_out')} **Sold out**"
            embed.add_field(name=f"{E(item['emoji'])} {item['name']}",
                            value=f"{coins(store.price(gid, key))}\n{stock}", inline=True)
        if p is not None and p["status"] == "active":
            embed.add_field(name="Your balance", value=coins(p["coins"]), inline=False)
        embed.set_footer(text=f"{config.BOT_NAME} · buy with /redeem · limit "
                              f"{db.get_int(gid, 'redeem_limit_per_month')} per player per month")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="redeem", description="Buy a store item with War Coins")
    @app_commands.guild_only()
    @app_commands.choices(item=[app_commands.Choice(name=v["name"], value=k) for k, v in config.STORE_ITEMS.items()])
    async def redeem(self, interaction: discord.Interaction, item: app_commands.Choice[str]):
        if err := utils.players_channel_error(interaction):
            await utils.say(interaction, err, "error")
            return
        guild = interaction.guild
        gid, uid, key = guild.id, interaction.user.id, item.value
        if err := utils.verification_error(interaction.user, gid):
            await utils.say(interaction, err, "error")
            return
        orders_ch = utils.guild_channel(guild, "ch_orders")
        if orders_ch is None:
            await utils.say(interaction, "The store isn't open yet (no orders channel set).", "error")
            return
        store.restock_if_new_month(gid)
        month = utils.current_month()
        cost = store.price(gid, key)
        limit = db.get_int(gid, "redeem_limit_per_month")

        error = None
        order_id = None
        with db.transaction() as c:
            p = c.execute("SELECT * FROM players WHERE guild_id=? AND user_id=?", (gid, uid)).fetchone()
            stock = c.execute("SELECT remaining FROM store_stock WHERE guild_id=? AND item=?", (gid, key)).fetchone()
            bought = c.execute("SELECT COUNT(*) AS n FROM orders WHERE guild_id=? AND user_id=? AND month=? AND status!='refunded'",
                               (gid, uid, month)).fetchone()["n"]
            if p is None or p["status"] != "active":
                error = "You need to be a registered arena player. Use `/register`."
            elif p["banned"]:
                error = "You're banned from the arena."
            elif not stock or stock["remaining"] <= 0:
                error = f"{E('sold_out')} **{item.name}** is sold out this month. Check back after the restock!"
            elif limit > 0 and bought >= limit:
                error = f"You've reached the limit of {limit} item(s) this month."
            elif p["coins"] < cost:
                error = f"Not enough War Coins. You have {coins(p['coins'])}, need {coins(cost)}."
            else:
                c.execute("UPDATE store_stock SET remaining=remaining-1 WHERE guild_id=? AND item=?", (gid, key))
                cur = c.execute("INSERT INTO orders (guild_id, user_id, item, price, month, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                                (gid, uid, key, cost, month, db.now()))
                order_id = cur.lastrowid
                economy.change_coins(c, gid, uid, -cost, "store_purchase", ref=f"order:{order_id}", actor_id=uid)

        if error:
            await utils.say(interaction, error, "error")
            return

        o = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
        org_role = utils.guild_role_id(guild, "role_org")
        ping, allowed = (f"<@&{org_role}>", discord.AllowedMentions(roles=True)) if org_role \
            else (None, discord.AllowedMentions.none())
        view = make_view(btn("ord_done", order_id, "Mark Delivered", discord.ButtonStyle.success, E("accept")),
                         btn("ord_refund", order_id, "Refund", discord.ButtonStyle.danger, E("decline")))
        try:
            msg = await orders_ch.send(content=ping, embed=order_card(o), view=view, allowed_mentions=allowed)
            db.run("UPDATE orders SET channel_id=?, message_id=? WHERE id=?", (orders_ch.id, msg.id, order_id))
        except discord.HTTPException:
            pass

        left = store.remaining(gid, key)
        p = db.get_player(gid, uid)
        await utils.say(interaction, f"{E('accept')} You bought **{item.name}** for {coins(cost)}! Order **#{order_id}**.\n"
            f"An Organizer will deliver it in-game and you'll get a DM. New balance: {coins(p['coins'])}", "ok")
        await utils.log_event(guild, f"{E('store')} Order #{order_id}: <@{uid}> bought {item.name} for {cost} WC ({left} left)")
        await leaderboard.refresh(guild)


# ---------------------------------------------------------------- Organizer buttons
def _org_guard(interaction: discord.Interaction, o) -> str | None:
    if o is None or interaction.guild is None:
        return "Order not found."
    if not utils.is_org(interaction.user, o["guild_id"]):
        return "Only **Organizers** can handle orders."
    if o["status"] != "pending":
        return "This order was already handled."
    return None


@handler("ord_done")
async def order_delivered(interaction: discord.Interaction, order_id: int):
    o = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
    err = _org_guard(interaction, o)
    if err:
        await utils.say(interaction, err, "error")
        return
    cur = db.run("UPDATE orders SET status='delivered', handled_by=?, handled_at=? WHERE id=? AND status='pending'",
                 (interaction.user.id, db.now(), order_id))
    if cur.rowcount == 0:
        await utils.say(interaction, "This order was already handled.", "error")
        return
    o = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
    await interaction.response.edit_message(embed=order_card(o), view=None)
    item = config.STORE_ITEMS[o["item"]]
    await utils.safe_dm(interaction.client, o["user_id"], embed=discord.Embed(
        title=f"{E(item['emoji'])} {item['name']} delivered!", color=config.COLOR_OK,
        description=f"Your order **#{order_id}** in **{interaction.guild.name}** has been delivered in-game. Enjoy!"))
    await utils.log_event(interaction.guild, f"{E('accept')} Order #{order_id} delivered by {interaction.user.mention}")


@handler("ord_refund")
async def order_refund(interaction: discord.Interaction, order_id: int):
    o = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
    err = _org_guard(interaction, o)
    if err:
        await utils.say(interaction, err, "error")
        return

    async def done(inter: discord.Interaction, reason: str):
        with db.transaction() as c:
            cur = c.execute("UPDATE orders SET status='refunded', handled_by=?, handled_at=? WHERE id=? AND status='pending'",
                            (inter.user.id, db.now(), order_id))
            if cur.rowcount == 0:
                ok = False
            else:
                ok = True
                economy.change_coins(c, o["guild_id"], o["user_id"], o["price"], "store_refund",
                                     ref=f"order:{order_id}", actor_id=inter.user.id)
                if o["month"] == utils.current_month():  # put the item back on the shelf
                    c.execute("UPDATE store_stock SET remaining=remaining+1 WHERE guild_id=? AND item=?",
                              (o["guild_id"], o["item"]))
        if not ok:
            await utils.say(inter, "This order was already handled.", "error")
            return
        o2 = db.one("SELECT * FROM orders WHERE id=?", (order_id,))
        await inter.response.edit_message(embed=order_card(o2, f"Reason: {reason}"), view=None)
        await utils.safe_dm(inter.client, o["user_id"], embed=discord.Embed(
            title=f"{E('decline')} Order #{order_id} refunded", color=config.COLOR_WARN,
            description=f"{coins(o['price'])} were returned to your balance.\nReason: {reason}"))
        await utils.log_event(inter.guild, f"{E('decline')} Order #{order_id} refunded by {inter.user.mention}: {reason}")
        await leaderboard.refresh(inter.guild)

    await interaction.response.send_modal(ReasonModal(f"Refund order #{order_id}", "Reason (sent to the player)", done))


async def setup(bot: commands.Bot):
    await bot.add_cog(Store(bot))
