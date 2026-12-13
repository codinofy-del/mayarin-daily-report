"""Mayarin daily report bot.

Mon-Fri 17:00 (Asia/Jakarta): ping the team role in the report channel with a
button. Click -> modal -> report shown in the channel and saved as a row in a
Notion database. Fridays 17:00: weekly recap of who reported this week.
"""
import os
import datetime as dt
from zoneinfo import ZoneInfo

import discord
import httpx
from aiohttp import web
from discord import app_commands
from discord.ext import tasks

TOKEN = os.environ["DISCORD_TOKEN"]
GUILD_ID = int(os.environ["GUILD_ID"])
CHANNEL_ID = int(os.environ["CHANNEL_ID"])
ROLE_ID = int(os.environ["ROLE_ID"])
NOTION_TOKEN = os.environ["NOTION_TOKEN"]
NOTION_DB = os.environ["NOTION_DATABASE_ID"]
TZ = ZoneInfo(os.getenv("TZ_NAME", "Asia/Jakarta"))
REPORT_TIME = dt.time(17, 0, tzinfo=TZ)
BLUE = 0x2563EB

NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_TOKEN}",
    "Notion-Version": "2022-06-28",
    "Content-Type": "application/json",
}

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
GREETINGS = [
    "New week, fresh start. Write down what you got done today and what you're chasing tomorrow.",
    "Day two. Log today's progress before you forget, however small.",
    "Midweek check-in. Stuck on something? Put it in blockers so the team can help.",
    "Two days left. Tie up loose ends and write tomorrow's plan.",
    "Friday, week's end. Write what you shipped today, then check the weekly recap below.",
]


def fmt_date(d: dt.date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}"


def rich(text: str) -> list[dict]:
    """Notion rich_text items are capped at 2000 chars each."""
    text = text or "-"
    return [{"type": "text", "text": {"content": text[i:i + 2000]}} for i in range(0, len(text), 2000)]


# ---------- Notion ----------

async def save_to_notion(user: discord.abc.User, done: str, blocker: str, plan: str) -> None:
    today = dt.datetime.now(TZ).date().isoformat()
    name = getattr(user, "display_name", user.name)
    body = {
        "parent": {"database_id": NOTION_DB},
        "properties": {
            "Name": {"title": rich(f"{name} - {today}")},
            "Date": {"date": {"start": today}},
            "Author": {"rich_text": rich(name)},
            "Discord ID": {"rich_text": rich(str(user.id))},
            "Done": {"rich_text": rich(done)},
            "Blocker": {"rich_text": rich(blocker)},
            "Plan": {"rich_text": rich(plan)},
        },
    }
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post("https://api.notion.com/v1/pages", headers=NOTION_HEADERS, json=body)
        r.raise_for_status()


def plain(prop: dict, key: str) -> str:
    items = prop.get(key) or []
    return "".join(i.get("plain_text", "") for i in items).strip()


async def fetch_week_reports(monday: dt.date, friday: dt.date) -> list[dict]:
    """All Notion rows with Date between monday and friday (inclusive)."""
    payload: dict = {
        "filter": {"and": [
            {"property": "Date", "date": {"on_or_after": monday.isoformat()}},
            {"property": "Date", "date": {"on_or_before": friday.isoformat()}},
        ]},
        "page_size": 100,
    }
    rows: list[dict] = []
    async with httpx.AsyncClient(timeout=20) as client:
        while True:
            r = await client.post(
                f"https://api.notion.com/v1/databases/{NOTION_DB}/query", headers=NOTION_HEADERS, json=payload
            )
            r.raise_for_status()
            data = r.json()
            rows.extend(data["results"])
            if not data.get("has_more"):
                return rows
            payload["start_cursor"] = data["next_cursor"]


async def build_recap_embed() -> discord.Embed:
    today = dt.datetime.now(TZ).date()
    monday = today - dt.timedelta(days=today.weekday())
    friday = monday + dt.timedelta(days=4)
    rows = await fetch_week_reports(monday, friday)

    people: dict[str, dict] = {}  # discord id -> {"name", "days"}
    for row in rows:
        props = row["properties"]
        date = ((props.get("Date") or {}).get("date") or {}).get("start")
        if not date:
            continue
        uid = plain(props.get("Discord ID", {}), "rich_text") or plain(props.get("Author", {}), "rich_text")
        name = plain(props.get("Author", {}), "rich_text") or uid
        entry = people.setdefault(uid, {"name": name, "days": set()})
        entry["days"].add(date[:10])

    embed = discord.Embed(title=f"Weekly Recap - {fmt_date(monday)} to {fmt_date(friday)}", color=BLUE)
    if not people:
        embed.description = "No reports submitted this week yet."
    else:
        ranked = sorted(people.values(), key=lambda p: (-len(p["days"]), p["name"].lower()))
        lines = []
        for p in ranked:
            n = len(p["days"])
            lines.append(f"`{'█' * n}{'░' * (5 - n)}` **{p['name']}** - {n}/5 days")
        total = sum(len(p["days"]) for p in people.values())
        embed.description = (
            f"**{len(people)} people** reported this week, **{total} reports** in total.\n\n" + "\n".join(lines)
        )
    embed.set_footer(text="Friday counts up to this time. One person counts once per day.")
    return embed


# ---------- Discord UI ----------

def report_embed(user: discord.abc.User, done: str, blocker: str, plan: str) -> discord.Embed:
    now = dt.datetime.now(TZ)
    embed = discord.Embed(
        title=f"Daily Report - {DAYS[now.weekday()]}, {fmt_date(now.date())}",
        description=f"**What I did today**\n{done}",
        color=BLUE,
    )
    embed.add_field(name="Blockers", value=blocker.strip() or "-", inline=False)
    embed.add_field(name="Plan for tomorrow", value=plan, inline=False)
    embed.set_author(name=getattr(user, "display_name", user.name), icon_url=user.display_avatar.url)
    return embed


class ReportModal(discord.ui.Modal, title="Daily Report"):
    done = discord.ui.TextInput(label="What did you do today?", style=discord.TextStyle.paragraph, max_length=1500)
    blocker = discord.ui.TextInput(label="Blockers (if any)", style=discord.TextStyle.paragraph, required=False, max_length=1000, placeholder="-")
    plan = discord.ui.TextInput(label="Plan for tomorrow", style=discord.TextStyle.paragraph, max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        # 1) Show it in the channel first so the whole team can read it.
        try:
            await interaction.channel.send(
                embed=report_embed(interaction.user, self.done.value, self.blocker.value, self.plan.value),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception as e:  # noqa: BLE001
            print("channel post error:", repr(e))
            await interaction.followup.send("Couldn't post your report in the channel. Please try again.", ephemeral=True)
            return
        # 2) Then save it to Notion.
        try:
            await save_to_notion(interaction.user, self.done.value, self.blocker.value, self.plan.value)
        except Exception as e:  # noqa: BLE001
            print("notion error:", repr(e))
            await interaction.followup.send(
                "Your report is in the channel, but saving to Notion failed. Don't resubmit, ping an admin.",
                ephemeral=True,
            )
            return
        await interaction.followup.send("Report posted in the channel and saved to Notion. Thanks!", ephemeral=True)


class ReportView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Fill in Daily Report", style=discord.ButtonStyle.primary, custom_id="daily_report:open")
    async def open_modal(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ReportModal())


class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        self.add_view(ReportView())
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        app = web.Application()
        app.add_routes([web.get("/", health), web.get("/health", health)])
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "7860"))).start()
        daily_ping.start()
        self.loop.create_task(catch_up())


async def health(_):
    return web.Response(text="ok")


bot = Bot()


async def get_channel() -> discord.abc.Messageable:
    return bot.get_channel(CHANNEL_ID) or await bot.fetch_channel(CHANNEL_ID)


async def post_prompt():
    now = dt.datetime.now(TZ)
    day = now.weekday()
    embed = discord.Embed(
        title=f"Daily Report - {DAYS[day]}, {fmt_date(now.date())}",
        description=(
            f"{GREETINGS[day] if day < 5 else GREETINGS[0]}\n\n"
            "Three quick things: **what you did**, **blockers**, and **tomorrow's plan**. Takes 2 minutes."
        ),
        color=BLUE,
    )
    channel = await get_channel()
    await channel.send(
        f"<@&{ROLE_ID}> it's 5 PM, time to wrap up the day.",
        embed=embed,
        view=ReportView(),
        allowed_mentions=discord.AllowedMentions(roles=True),
    )


async def post_recap():
    channel = await get_channel()
    await channel.send(embed=await build_recap_embed())


# ---------- Jadwal ----------

@tasks.loop(time=REPORT_TIME)
async def daily_ping():
    now = dt.datetime.now(TZ)
    if now.weekday() >= 5:  # weekend off
        return
    try:
        await post_prompt()
    except Exception as e:  # noqa: BLE001 - keep the loop alive
        print("daily prompt error:", repr(e))
    if now.weekday() == 4:
        try:
            await post_recap()
        except Exception as e:  # noqa: BLE001
            print("weekly recap error:", repr(e))


@daily_ping.before_loop
async def _wait_ready():
    await bot.wait_until_ready()


async def catch_up():
    """If the bot (re)starts after 17:00 on a weekday and today's prompt is missing, post it now."""
    await bot.wait_until_ready()
    now = dt.datetime.now(TZ)
    if now.weekday() >= 5 or now.time() < dt.time(17, 0):
        return
    try:
        channel = await get_channel()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        has_prompt = has_recap = False
        async for m in channel.history(after=midnight, limit=100):
            if m.author.id != bot.user.id:
                continue
            if f"<@&{ROLE_ID}>" in m.content:
                has_prompt = True
            if m.embeds and (m.embeds[0].title or "").startswith("Weekly Recap"):
                has_recap = True
        if not has_prompt:
            await post_prompt()
        if now.weekday() == 4 and not has_recap:
            await post_recap()
    except Exception as e:  # noqa: BLE001
        print("catch-up error:", repr(e))


# ---------- Slash commands ----------

@bot.tree.command(name="send-daily-report", description="Post the daily report prompt now (test)")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def send_now(interaction: discord.Interaction):
    await post_prompt()
    await interaction.response.send_message("Sent.", ephemeral=True)


@bot.tree.command(name="weekly-recap", description="Post this week's recap now")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def recap_now(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await post_recap()
    await interaction.followup.send("Recap sent.", ephemeral=True)


@bot.tree.command(name="clear-chat", description="Delete the last N messages in this channel")
@app_commands.describe(amount="Number of messages to delete (1-100)")
@app_commands.default_permissions(manage_messages=True)
@app_commands.guild_only()
async def clear_chat(interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100]):
    await interaction.response.defer(ephemeral=True)
    try:
        deleted = await interaction.channel.purge(limit=amount)
    except discord.Forbidden:
        await interaction.followup.send(
            "I need the Manage Messages and Read Message History permissions in this channel.", ephemeral=True
        )
        return
    await interaction.followup.send(f"Deleted {len(deleted)} messages.", ephemeral=True)


if __name__ == "__main__":
    bot.run(TOKEN)
