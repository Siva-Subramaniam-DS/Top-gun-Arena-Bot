"""HTML match transcripts: one self-contained .html file per closed match room.

Open it in Chrome (download from Discord, double-click). Screenshots and chat images are
built into the file, because Discord attachment links expire after a while.
"""
import base64
import contextvars
import html
import io
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import discord

from .. import brand, config, db, ladder, ui, utils
from ..emojis import rank_label

log = logging.getLogger("arena.transcript")

try:  # shrinks images so the file stays under Discord's upload limit
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

EVENT_TEXT = {
    "created": "Challenge sent",
    "accepted": "Challenge accepted",
    "declined": "Challenge declined",
    "cancelled": "Challenge cancelled",
    "expired": "Challenge expired (no answer)",
    "reminder": "Deadline reminder sent",
    "room_opened": "Match ticket opened",
    "submitted": "Result submitted",
    "judge_confirmed": "Judge confirmed the winner",
    "judge_swapped": "Judge decided the OTHER player won",
    "rejected": "Result rejected",
    "disputed": "Loser disputed the result",
    "approved": "Organizer gave final approval",
    "voided": "Match voided",
    "bet_refunded": "Bet refunded to both players",
    "closed": "Match closed automatically",
    "room_closed": "Match ticket closed",
}
STATUS_TEXT = {"approved": "Completed", "void": "Voided", "declined": "Declined", "expired": "Expired",
               "cancelled": "Cancelled", "accepted": "In progress", "submitted": "Waiting for Judge",
               "judged": "Waiting for Organizer", "pending": "Waiting for opponent"}
# (longest side in px, JPEG quality): tried in order until the file fits
QUALITY_STEPS = [(1600, 82), (1280, 72), (960, 62), (720, 50)]
MAX_IMAGE_DOWNLOAD = 25 * 1024 * 1024


# The page is built in a worker thread, where the database can't be used: page_info() reads
# everything it needs from the database first, on the main thread.
_ZONE: contextvars.ContextVar[ZoneInfo | None] = contextvars.ContextVar("transcript_zone", default=None)


def page_info(m) -> dict:
    gid = m["guild_id"]
    ranks = {r for r in (m["challenger_rank"], m["opponent_rank"]) if r is not None}
    return {"name": brand.name(gid), "logo": brand.logo_data_uri(gid, size=96), "tz": utils.tz_name(gid),
            "ranks": {r: ladder.name(gid, r) for r in ranks}}


# ---------------------------------------------------------------- small helpers
def _when(unix: int | float, fmt: str = "%d %b %Y, %H:%M") -> str:
    return datetime.fromtimestamp(unix, _ZONE.get() or utils.owner_tz()).strftime(fmt)


def _name(guild: discord.Guild | None, user_id: int | None) -> str:
    if not user_id:
        return "System"
    member = guild.get_member(user_id) if guild else None
    return member.display_name if member else f"User {user_id}"


def _avatar(guild: discord.Guild | None, user_id: int | None) -> str:
    member = guild.get_member(user_id) if guild and user_id else None
    return member.display_avatar.replace(size=64).url if member else ""


def shrink(data: bytes, max_side: int, quality: int) -> tuple[bytes, str]:
    """Resize + re-encode as JPEG. Returns (bytes, mime). Falls back to the original."""
    if Image is None:
        return data, "image/png"
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            im.thumbnail((max_side, max_side))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=quality, optimize=True)
            return out.getvalue(), "image/jpeg"
    except Exception:  # not an image Pillow understands
        return data, "image/png"


def data_uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


# ---------------------------------------------------------------- Discord markdown -> HTML
def md(text: str | None, guild: discord.Guild | None) -> str:
    if not text:
        return ""
    t = html.escape(text, quote=False)

    def link(mt):
        url = mt.group(1)
        tail = ""
        if url.endswith("&gt;"):
            url, tail = url[:-4], "&gt;"
        return f'<a href="{url}" target="_blank" rel="noopener">{url}</a>{tail}'

    t = re.sub(r"(https?://[^\s<]+)", link, t)
    t = re.sub(r"&lt;(a?):(\w+):(\d+)&gt;", lambda mt: (
        f'<img class="emoji" alt=":{mt[2]}:" title=":{mt[2]}:" '
        f'src="https://cdn.discordapp.com/emojis/{mt[3]}.{"gif" if mt[1] else "png"}?size=44">'), t)
    t = re.sub(r"&lt;@!?(\d+)&gt;", lambda mt: f'<span class="mention">@{html.escape(_name(guild, int(mt[1])))}</span>', t)

    def role(mt):
        r = guild.get_role(int(mt[1])) if guild else None
        return f'<span class="mention">@{html.escape(r.name) if r else "role"}</span>'

    def chan(mt):
        c = guild.get_channel(int(mt[1])) if guild else None
        return f'<span class="mention">#{html.escape(c.name) if c else "channel"}</span>'

    t = re.sub(r"&lt;@&amp;(\d+)&gt;", role, t)
    t = re.sub(r"&lt;#(\d+)&gt;", chan, t)
    t = re.sub(r"&lt;t:(\d+)(?::\w)?&gt;", lambda mt: f'<span class="time">{_when(int(mt[1]))}</span>', t)
    t = re.sub(r"```(?:\w*\n)?(.+?)```", lambda mt: f"<pre>{mt[1]}</pre>", t, flags=re.S)
    t = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t, flags=re.S)
    t = re.sub(r"__(.+?)__", r"<u>\1</u>", t, flags=re.S)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)
    t = re.sub(r"~~(.+?)~~", r"<s>\1</s>", t)
    t = re.sub(r"(?m)^#{1,3} (.+)$", r'<span class="h">\1</span>', t)
    t = re.sub(r"(?m)^(?:•|-) ", "• ", t)
    return t.replace("\n", "<br>")


def _embed_html(e: discord.Embed, guild: discord.Guild | None) -> str:
    color = f"#{e.color.value:06x}" if e.color else "#4f545c"
    parts = [f'<div class="embed" style="border-color:{color}">']
    if e.author and e.author.name:
        parts.append(f'<div class="e-author">{html.escape(e.author.name)}</div>')
    if e.title:
        parts.append(f'<div class="e-title">{md(e.title, guild)}</div>')
    if e.description:
        parts.append(f'<div class="e-desc">{md(e.description, guild)}</div>')
    if e.fields:
        parts.append('<div class="e-fields">')
        for f in e.fields:
            cls = "e-field inline" if f.inline else "e-field"
            parts.append(f'<div class="{cls}"><div class="e-fname">{md(f.name, guild)}</div>'
                         f'<div class="e-fval">{md(f.value, guild)}</div></div>')
        parts.append("</div>")
    if e.footer and e.footer.text:
        parts.append(f'<div class="e-footer">{html.escape(e.footer.text)}</div>')
    parts.append("</div>")
    return "".join(parts)


# ---------------------------------------------------------------- collect the room's chat
async def _download(att: discord.Attachment) -> bytes | None:
    if att.size > MAX_IMAGE_DOWNLOAD:
        return None
    try:
        return await att.read()
    except discord.HTTPException:
        return None


def _is_image(att: discord.Attachment) -> bool:
    return (att.content_type or "").startswith("image/") or att.filename.lower().endswith(
        (".png", ".jpg", ".jpeg", ".webp", ".gif"))


async def collect_chat(channel: discord.abc.Messageable, limit: int = 3000) -> list[dict]:
    """Every message in the room, oldest first, with images downloaded."""
    out = []
    async for msg in channel.history(limit=limit, oldest_first=True):
        images, files = [], []
        for att in msg.attachments:
            data = await _download(att) if _is_image(att) else None
            if data:
                images.append({"name": att.filename, "raw": data})
            else:
                files.append(att.filename)
        out.append({
            "author": msg.author.display_name, "author_id": msg.author.id,
            "avatar": msg.author.display_avatar.replace(size=64).url,
            "bot": msg.author.bot, "at": msg.created_at.timestamp(),
            "content": msg.content, "embeds": list(msg.embeds), "images": images, "files": files,
        })
    return out


async def collect_proofs(client: discord.Client, m) -> list[dict]:
    """The result screenshots from the review card (the latest submission)."""
    msg = await utils.fetch_message(client, m["review_channel_id"], m["review_message_id"])
    if msg is None:
        return []
    proofs = []
    for att in msg.attachments:
        data = await _download(att)
        if data:
            proofs.append({"name": att.filename, "raw": data})
    return proofs


# ---------------------------------------------------------------- the page
CSS = """
*{box-sizing:border-box}body{margin:0;background:#1e1f22;color:#dbdee1;font:15px/1.45 "gg sans","Segoe UI",Roboto,Arial,sans-serif}
.wrap{max-width:980px;margin:0 auto;padding:28px 20px 60px}
.brand .logo{width:32px;height:32px;border-radius:50%;object-fit:cover}
.brand{display:flex;align-items:center;gap:12px;color:#e8a33d;font-weight:800;letter-spacing:.5px;font-size:14px;text-transform:uppercase}
h1{margin:6px 0 4px;font-size:30px;color:#fff}.sub{color:#949ba4;font-size:13px}
.badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;margin-left:8px;vertical-align:middle}
.b-approved{background:#3ba55d33;color:#57f287}.b-void,.b-declined,.b-expired,.b-cancelled{background:#ed424533;color:#ff7b7e}.b-other{background:#faa61a33;color:#fbbf4a}
.card{background:#2b2d31;border-radius:12px;padding:18px 20px;margin-top:18px}
.card h2{margin:0 0 12px;font-size:13px;text-transform:uppercase;letter-spacing:.6px;color:#b5bac1}
.vs{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:14px}
.player{display:flex;align-items:center;gap:12px;background:#1e1f22;border-radius:10px;padding:12px}
.player.right{flex-direction:row-reverse;text-align:right}
.player img{width:48px;height:48px;border-radius:50%}.player b{color:#fff;font-size:16px;display:block}
.player.win{outline:2px solid #57f287}.tag{font-size:11px;font-weight:700;color:#57f287}
.vsx{font-weight:900;color:#e8a33d;font-size:20px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}
.kv{background:#1e1f22;border-radius:8px;padding:10px 12px}.kv span{display:block;font-size:11px;text-transform:uppercase;color:#949ba4;letter-spacing:.4px}.kv b{color:#fff;font-weight:600}
.timeline{list-style:none;margin:0;padding:0}.timeline li{display:flex;gap:14px;padding:7px 0;border-bottom:1px solid #3f4147}
.timeline li:last-child{border:0}.timeline time{color:#949ba4;font-size:13px;min-width:140px}.timeline small{color:#949ba4;display:block}
.gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}
.gallery img,.msg .imgs img{width:100%;border-radius:8px;cursor:zoom-in;background:#111}
.msg{display:flex;gap:14px;padding:8px 4px}.msg:hover{background:#2e3035}
.msg>img,.noav{width:40px;height:40px;border-radius:50%;flex:none}
.noav{background:#5865f2;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700}.msg .body{min-width:0;flex:1}
.msg .who{font-weight:600;color:#fff}.msg .who em{font-style:normal;font-size:10px;background:#5865f2;color:#fff;border-radius:3px;padding:1px 4px;margin-left:6px;vertical-align:middle}
.msg time{color:#949ba4;font-size:12px;margin-left:8px}.msg .text{word-wrap:break-word}
.msg .imgs{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,320px));gap:8px;margin-top:6px}
.file{display:inline-block;margin-top:6px;background:#1e1f22;border:1px solid #3f4147;border-radius:6px;padding:6px 10px;color:#949ba4;font-size:13px}
.embed{background:#232428;border-left:4px solid;border-radius:6px;padding:10px 14px;margin-top:6px;max-width:560px}
.e-author{font-size:13px;font-weight:600;color:#fff}.e-title{font-weight:700;color:#fff;margin-bottom:4px}.e-desc{font-size:14px}
.e-fields{display:flex;flex-wrap:wrap;gap:8px 16px;margin-top:8px}.e-field{flex:1 1 100%}.e-field.inline{flex:1 1 150px}
.e-fname{font-size:13px;font-weight:700;color:#fff}.e-fval{font-size:14px}.e-footer{font-size:12px;color:#949ba4;margin-top:8px}
.mention{background:#5865f23d;color:#c9cdfb;border-radius:3px;padding:0 2px}.emoji{width:20px;height:20px;vertical-align:-4px}
code{background:#1e1f22;border-radius:4px;padding:1px 4px;font-size:13px}pre{background:#1e1f22;border-radius:6px;padding:8px;white-space:pre-wrap}
.h{font-weight:700;font-size:17px;color:#fff}a{color:#00a8fc}.time{background:#ffffff14;border-radius:3px;padding:0 3px}
.empty{color:#949ba4;font-style:italic}.foot{margin-top:30px;color:#6d6f78;font-size:12px;text-align:center}
#lb{position:fixed;inset:0;background:#000d;display:none;align-items:center;justify-content:center;cursor:zoom-out;z-index:9}
#lb img{max-width:95vw;max-height:95vh;border-radius:6px}
"""

JS = """document.addEventListener('click',function(e){var lb=document.getElementById('lb');
if(e.target.dataset&&e.target.dataset.zoom!==undefined){lb.querySelector('img').src=e.target.src;lb.style.display='flex';}
else if(e.target.closest('#lb')){lb.style.display='none';}});"""


def _kv(label: str, value: str) -> str:
    return f'<div class="kv"><span>{html.escape(label)}</span><b>{value}</b></div>'


def build_html(guild: discord.Guild | None, m, events: list, chat: list[dict], proofs: list[dict],
               closed_by: int | None, step: int = 0, chat_images: bool = True, info: dict | None = None) -> str:
    """The full page. `step` picks the image quality (see QUALITY_STEPS). `info` comes from page_info()
    (needed when this runs in a worker thread)."""
    info = info or page_info(m)
    _ZONE.set(ZoneInfo(info["tz"]))
    brand_name = info["name"]
    max_side, quality = QUALITY_STEPS[min(step, len(QUALITY_STEPS) - 1)]
    esc = html.escape
    status = m["status"]
    badge = f"b-{status}" if status in ("approved", "void", "declined", "expired", "cancelled") else "b-other"

    def player(uid, rank, side):
        won = status == "approved" and m["winner_id"] == uid
        role = "Challenger" if uid == m["challenger_id"] else "Opponent"
        av = _avatar(guild, uid)
        img = f'<img src="{av}" alt="">' if av else ""
        return (f'<div class="player {side}{" win" if won else ""}">{img}<div><b>{esc(_name(guild, uid))}</b>'
                f'{esc(role)} · {esc(info["ranks"].get(rank, "?"))}'
                f'{"<div class=tag>WINNER</div>" if won else ""}</div></div>')

    h = [f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
         f'<meta name="viewport" content="width=device-width,initial-scale=1">'
         f'<title>Match #{m["id"]} · {esc(brand_name)}</title><style>{CSS}</style></head><body><div class="wrap">',
         '<div class="brand">'
         + (f'<img class="logo" src="{info["logo"]}" alt="">' if info["logo"] else "🎯")
         + f' {esc(brand_name)} · Match transcript</div>',
         f'<h1>Match #{m["id"]}<span class="badge {badge}">{esc(STATUS_TEXT.get(status, status))}</span></h1>',
         f'<div class="sub">{esc(guild.name if guild else "")} · started {_when(m["created_at"])}'
         + (f' · closed {_when(m["closed_at"] or db.now())}' if closed_by else "") + "</div>"]

    # players
    h.append('<div class="card"><h2>Players</h2><div class="vs">'
             + player(m["challenger_id"], m["challenger_rank"], "left") + '<div class="vsx">VS</div>'
             + player(m["opponent_id"], m["opponent_rank"], "right") + "</div></div>")

    # rules
    rows = ui.rules_rows(m, md=False)
    if rows:
        h.append('<div class="card"><h2>Match rules</h2><div class="grid">'
                 + "".join(_kv(k, esc(v)) for k, v in rows) + "</div></div>")

    # result
    res = []
    if status == "approved":
        res += [_kv("Winner", esc(_name(guild, m["winner_id"]))), _kv("Loser", esc(_name(guild, m["loser_id"]))),
                _kv("Reward", f'{m["coins_awarded"] or 0:,} WC')]
        if m["bet"]:
            res.append(_kv("Bet won", f'{m["bet"]:,} WC'))
        res += [_kv("Judge", esc(_name(guild, m["judge_id"]))), _kv("Approved by", esc(_name(guild, m["approver_id"])))]
    elif m["reject_reason"]:
        res.append(_kv("Reason", esc(m["reject_reason"])))
    if closed_by:
        res.append(_kv("Ticket closed by", esc(_name(guild, closed_by))))
    if res:
        h.append('<div class="card"><h2>Result</h2><div class="grid">' + "".join(res) + "</div></div>")

    # proof screenshots
    if proofs:
        imgs = []
        for p in proofs:
            data, mime = shrink(p["raw"], max_side, quality)
            imgs.append(f'<img data-zoom src="{data_uri(data, mime)}" alt="{esc(p["name"])}" title="{esc(p["name"])}">')
        h.append(f'<div class="card"><h2>Result screenshots ({len(proofs)})</h2><div class="gallery">'
                 + "".join(imgs) + "</div></div>")

    # timeline
    items = []
    for e in events:
        who = f' · by {esc(_name(guild, e["actor_id"]))}' if e["actor_id"] else ""
        detail = f'<small>{esc(e["detail"])}</small>' if e["detail"] else ""
        items.append(f'<li><time>{_when(e["at"])}</time><div>{esc(EVENT_TEXT.get(e["event"], e["event"]))}{who}{detail}</div></li>')
    h.append('<div class="card"><h2>Timeline</h2>'
             + (f'<ul class="timeline">{"".join(items)}</ul>' if items else '<div class="empty">No events recorded.</div>')
             + "</div>")

    # chat
    msgs = []
    for c in chat:
        body = f'<div class="text">{md(c["content"], guild)}</div>' if c["content"] else ""
        body += "".join(_embed_html(e, guild) for e in c["embeds"])
        if c["images"]:
            if chat_images:
                tiles = []
                for img in c["images"]:
                    data, mime = shrink(img["raw"], max_side, quality)
                    tiles.append(f'<img data-zoom src="{data_uri(data, mime)}" alt="{esc(img["name"])}">')
                body += f'<div class="imgs">{"".join(tiles)}</div>'
            else:
                body += "".join(f'<div class="file">🖼️ {esc(i["name"])} (too large to include)</div>' for i in c["images"])
        body += "".join(f'<div class="file">📎 {esc(f)}</div>' for f in c["files"])
        bot = "<em>BOT</em>" if c["bot"] else ""
        av = (f'<img src="{esc(c["avatar"])}" alt="">' if c["avatar"]
              else f'<div class="noav">{esc(c["author"][:1].upper())}</div>')
        msgs.append(f'<div class="msg">{av}<div class="body">'
                    f'<span class="who">{esc(c["author"])}{bot}</span><time>{_when(c["at"])}</time>{body}</div></div>')
    h.append(f'<div class="card"><h2>Match ticket chat ({len(chat)} messages)</h2>'
             + ("".join(msgs) if msgs else '<div class="empty">No messages.</div>') + "</div>")

    h.append(f'<div class="foot">Generated by {esc(brand_name)} on {_when(db.now())} · times in {esc(info["tz"])}</div>'
             f'</div><div id="lb"><img alt=""></div><script>{JS}</script></body></html>')
    return "".join(h)


def load_events(match_id: int) -> list:
    """Read the timeline on the main thread (SQLite connections can't cross threads)."""
    return [dict(r) for r in db.all_("SELECT * FROM match_events WHERE match_id=? ORDER BY at, id", (match_id,))]


def build_fitting(guild: discord.Guild | None, m, events: list, chat: list[dict], proofs: list[dict],
                  closed_by: int | None, limit_bytes: int, info: dict | None = None) -> bytes:
    """Lower image quality step by step until the file fits under Discord's upload limit.
    Pure CPU work (no database), so it can run in a worker thread."""
    target = int(limit_bytes * 0.92)
    last = len(QUALITY_STEPS) - 1
    for step in range(len(QUALITY_STEPS)):
        page = build_html(guild, m, events, chat, proofs, closed_by, step, info=info).encode("utf-8")
        if len(page) <= target:
            return page
    page = build_html(guild, m, events, chat, proofs, closed_by, last, chat_images=False, info=info).encode("utf-8")
    if len(page) <= target:
        return page
    return build_html(guild, m, events, chat, [], closed_by, last, chat_images=False, info=info).encode("utf-8")


# ---------------------------------------------------------------- post it
def summary_embed(m, closed_by: int | None) -> discord.Embed:
    status = STATUS_TEXT.get(m["status"], m["status"])
    color = config.COLOR_OK if m["status"] == "approved" else 0x4F545C
    embed = discord.Embed(title=f"📜 Transcript · Match #{m['id']} · {status}", color=color,
                          description="Download the **.html** file below and open it in **Chrome** "
                                      "to see the full match: rules, screenshots, timeline and ticket chat.")
    embed.add_field(name="Players", inline=False, value=(
        f"<@{m['challenger_id']}> {rank_label(m['guild_id'], m['challenger_rank'])} (challenger)\n"
        f"<@{m['opponent_id']}> {rank_label(m['guild_id'], m['opponent_rank'])}"))
    if m["status"] == "approved":
        gain = (m["coins_awarded"] or 0) + 2 * (m["bet"] or 0)
        won = f"<@{m['winner_id']}> (+{gain:,} WC" + (", both bets" if m["bet"] else "") + ")"
        embed.add_field(name="Winner", value=won, inline=True)
        embed.add_field(name="Judge", value=f"<@{m['judge_id']}>", inline=True)
        embed.add_field(name="Approved by", value=f"<@{m['approver_id']}>", inline=True)
    elif m["reject_reason"]:
        embed.add_field(name="Reason", value=m["reject_reason"][:1000], inline=False)
    rules = ui.rules_text(m)
    if rules != "Standard 1v1":
        embed.add_field(name="Rules", value=rules[:1024], inline=False)
    if closed_by:
        embed.add_field(name="Closed by", value=f"<@{closed_by}>", inline=True)
    if m["result_channel_id"] and m["result_message_id"]:
        embed.add_field(name="Result post", inline=False,
                        value=f"https://discord.com/channels/{m['guild_id']}/{m['result_channel_id']}/{m['result_message_id']}")
    brand.footer(embed, guild_id=m["guild_id"])
    embed.timestamp = discord.utils.utcnow()
    return embed


async def post(guild: discord.Guild, m, page: bytes, closed_by: int | None) -> discord.Message | None:
    channel = utils.guild_channel(guild, "ch_transcript")
    if channel is None:
        return None
    file = discord.File(io.BytesIO(page), filename=f"match-{m['id']}-transcript.html")
    try:
        msg = await channel.send(embed=summary_embed(m, closed_by), file=file,
                                 allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as exc:
        log.warning("Transcript post failed for match %s: %s", m["id"], exc)
        return None
    db.run("UPDATE matches SET transcript_channel_id=?, transcript_message_id=? WHERE id=?", (channel.id, msg.id, m["id"]))
    return msg
