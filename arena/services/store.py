"""Monthly stock for the redeem store."""
from .. import config, db, utils


def price(guild_id: int, item: str) -> int:
    return db.get_int(guild_id, f"price_{item}")


def monthly_stock(guild_id: int, item: str) -> int:
    return db.get_int(guild_id, f"stock_{item}")


def remaining(guild_id: int, item: str) -> int:
    row = db.one("SELECT remaining FROM store_stock WHERE guild_id=? AND item=?", (guild_id, item))
    return row["remaining"] if row else 0


def set_remaining(guild_id: int, item: str, amount: int) -> None:
    db.run(
        "INSERT INTO store_stock (guild_id, item, remaining) VALUES (?, ?, ?) "
        "ON CONFLICT(guild_id, item) DO UPDATE SET remaining=excluded.remaining",
        (guild_id, item, max(0, amount)),
    )


def restock(guild_id: int) -> None:
    """Reset every item to its monthly amount (leftovers do not carry over)."""
    for item in config.STORE_ITEMS:
        set_remaining(guild_id, item, monthly_stock(guild_id, item))
    db.set_setting(guild_id, "last_restock", utils.current_month(guild_id))


def restock_if_new_month(guild_id: int) -> bool:
    if db.get_setting(guild_id, "last_restock") != utils.current_month(guild_id):
        restock(guild_id)
        return True
    return False
