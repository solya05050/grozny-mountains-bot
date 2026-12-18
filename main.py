import asyncio
import logging
import os
import sqlite3
import time

import discord as d

GUILD = 1583527234105385063
LAYOUT = {
    None: ["👋┃кто-зашел", "🏅┃повышения-уровня"],
    "Community": ["✅┃правила", "📢┃новости", "🔨┃обновления", "💻┃коды",
                  "📸┃видео", "📎┃ссылки", "💎┃бустеры"],
    "Поддержка": ["⚠️┃жалобы", "🎫┃создать-тикет", "🏹┃набор-в-модерацию"],
    "Улучшения-игры": ["💡┃предложения", "🐞┃баги", "❓┃вопросы"],
    "Text": ["🎉┃розыгрыш", "💬┃чат", "🎥┃медиа", "💸┃трейд", "🤖┃команды", "Ожидание"],
    "Приватные войсы": ["управление", "Создать войс [+]"]
}
ROLES = {"Администратор": 0xDE565B, "Модератор": 0x528AFF, "Медиа": 0xBB80FA}
rooms = {}
lock = asyncio.Lock()
db = sqlite3.connect(os.getenv("DB_PATH", "mountains.sqlite"))
db.execute("CREATE TABLE IF NOT EXISTS xp (uid INTEGER PRIMARY KEY, score INTEGER, stamp INTEGER)")
db.execute("CREATE TABLE IF NOT EXISTS voices (cid INTEGER PRIMARY KEY, uid INTEGER UNIQUE)")
intents = d.Intents.none()
intents.guilds = intents.guild_messages = intents.voice_states = True
intents.members = os.getenv("WELCOME", "0") == "1"
client = d.Client(intents=intents, allowed_mentions=d.AllowedMentions.none())


def embed(title, description):
    return d.Embed(title=title, description=description, color=0x488BFF).set_footer(text="GROZNY MOUNTAINS  /  COMMUNITY")


def voice_owner(cid):
    row = db.execute("SELECT uid FROM voices WHERE cid=?", (cid,)).fetchone()
    return row and row[0]


class Controls(d.ui.View):
    def __init__(self, mode):
        super().__init__(timeout=None)
        actions = {
            "ticket": [("open", "Создать тикет", "🎫")],
            "close": [("close", "Закрыть тикет", "🔒")],
            "voice": [("lock", "Закрыть вход", "🔒"), ("unlock", "Открыть", "🔓"),
                      ("less", "−1 место", "➖"), ("more", "+1 место", "➕")]
        }
        for key, label, icon in actions[mode]:
            button = d.ui.Button(label=label, emoji=icon, custom_id="gm:"+key,
                                 style=d.ButtonStyle.primary if key=="open" else d.ButtonStyle.secondary)
            button.callback = self.handle
            self.add_item(button)

    async def handle(self, i):
        if i.guild_id != GUILD:
            return
        await i.response.defer(ephemeral=True, thinking=True)
        async with lock:
            try:
                result = await self.perform(i, i.data["custom_id"][3:])
            except d.HTTPException:
                logging.exception("Discord action failed")
                result = "Не удалось выполнить действие. Проверьте права бота."
        await i.followup.send(result, ephemeral=True)

    async def perform(self, i, key):
        g, u = i.guild, i.user
        if key == "open":
            topic = f"gm-ticket-{u.id}"
            ch = d.utils.get(g.text_channels, topic=topic)
            if not ch:
                access = d.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
                rules = {g.default_role:d.PermissionOverwrite(view_channel=False), u:access, g.me:access}
                for name in ("Администратор", "Модератор"):
                    role = d.utils.get(g.roles, name=name)
                    if role:
                        rules[role] = access
                ch = await g.create_text_channel(f"тикет-{u.id}", topic=topic,
                                                 category=i.channel.category, overwrites=rules)
            await panel(ch, "close", "Обращение в поддержку", "Укажите ник, время события и опишите ситуацию. Не отправляйте пароли или токены.")
            return f"Ваше обращение — {ch.mention}"
        if key == "close":
            ch = i.channel
            if not (ch.topic or "").startswith("gm-ticket-"):
                return "Это не тикет."
            uid = int(ch.topic.split("-")[-1])
            if uid != u.id and not i.permissions.manage_channels and not any(
                r.name in ("Администратор","Модератор") and ch.overwrites_for(r).view_channel is True
                for r in u.roles
            ):
                return "Нет доступа."
            owner = g.get_member(uid) or d.utils.get(ch.overwrites, id=uid)
            if owner:
                await ch.set_permissions(owner, overwrite=None)
            await ch.edit(name=f"закрыт-{ch.id}", topic=f"gm-closed-{uid}")
            return "Тикет закрыт и сохранён у поддержки."
        ch = u.voice and u.voice.channel
        if not ch or voice_owner(ch.id) != u.id:
            return "Сначала зайдите в «Создать войс [+]» и оставайтесь в своей комнате."
        if key in ("lock","unlock"):
            await ch.set_permissions(g.default_role, connect=key=="unlock")
            return "Вход закрыт." if key=="lock" else "Вход открыт."
        limit = max(1,min(99,ch.user_limit + (1 if key=="more" else -1)))
        await ch.edit(user_limit=limit)
        return f"Лимит участников — {limit}"


async def panel(channel, mode, title, body):
    async for msg in channel.history(limit=20):
        if msg.author == client.user and msg.embeds and msg.embeds[0].title == title:
            return
    await channel.send(embed=embed(title,body), view=Controls(mode))


async def setup(g):
    community = "COMMUNITY" in g.features
    staff = {}
    for name,color in ROLES.items():
        role = d.utils.get(g.roles, name=name)
        if not role:
            role = await g.create_role(name=name, colour=d.Colour(color), permissions=d.Permissions.none())
        if name != "Медиа":
            staff[role] = d.PermissionOverwrite(send_messages=True, manage_messages=True)
    for section, names in LAYOUT.items():
        cat = None
        if section:
            cat = d.utils.get(g.categories,name=section) or await g.create_category(section)
        for name in names:
            ch = d.utils.get(g.channels,name=name,category=cat)
            if not ch:
                options = dict(category=cat)
                if name in ("Ожидание","Создать войс [+]"):
                    ch = await g.create_voice_channel(name, **options)
                else:
                    if section in (None,"Community","Поддержка","Приватные войсы") or "розыгрыш" in name:
                        options["overwrites"] = {**staff, g.me:d.PermissionOverwrite(send_messages=True),
                            g.default_role:d.PermissionOverwrite(send_messages=False, create_public_threads=False,
                                create_private_threads=False,send_messages_in_threads=False)}
                    if community and section=="Улучшения-игры":
                        ch = await g.create_forum(name, **options)
                    else:
                        news = community and name in ("📢┃новости","🔨┃обновления")
                        ch = await g.create_text_channel(name, news=news, **options)
            rooms[name] = ch
    for name in ("🎫┃создать-тикет","⚠️┃жалобы","🏹┃набор-в-модерацию"):
        await panel(rooms[name],"ticket",name.split("┃")[1].capitalize(),
                    "Откройте личное обращение. Его увидите только вы и команда поддержки.")
    await panel(rooms["управление"],"voice","Приватные комнаты",
                "Зайдите в «Создать войс [+]». Управляйте входом и числом мест здесь. Пустая комната удалится автоматически.")


async def cleanup(g,cid):
    ch = g.get_channel(cid)
    if ch and (ch.members or ch.voice_states):
        return
    if ch and ch.name.startswith("🔊・") and ch.category == rooms["Создать войс [+]"].category:
        await ch.delete(reason="Пустая временная комната")
    with db:
        db.execute("DELETE FROM voices WHERE cid=?", (cid,))


@client.event
async def on_ready():
    g = client.get_guild(GUILD)
    if not g:
        logging.warning("Invite the bot to Grozny Mountains")
        return
    async with lock:
        await setup(g)
        if not intents.members and g.me.guild_permissions.manage_guild and g.system_channel is None:
            await g.edit(system_channel=rooms["👋┃кто-зашел"])
        for cid, in db.execute("SELECT cid FROM voices").fetchall():
            await cleanup(g,cid)
    print("Grozny Mountains ready", len(rooms), flush=True)


@client.event
async def on_guild_join(g):
    if g.id == GUILD:
        await on_ready()


@client.event
async def on_voice_state_update(member,before,after):
    if member.guild.id != GUILD or member.bot or before.channel==after.channel:
        return
    lobby = rooms.get("Создать войс [+]")
    if not lobby:
        return
    async with lock:
        g = member.guild
        if before.channel and voice_owner(before.channel.id):
            await cleanup(g,before.channel.id)
        if after.channel != lobby or not member.voice or member.voice.channel != lobby:
            return
        row = db.execute("SELECT cid FROM voices WHERE uid=?", (member.id,)).fetchone()
        ch = row and g.get_channel(row[0])
        if not ch:
            ch = await g.create_voice_channel("🔊・"+member.display_name,category=lobby.category,user_limit=5,
                overwrites={member:d.PermissionOverwrite(connect=True),g.me:d.PermissionOverwrite(connect=True)})
            with db:
                db.execute("INSERT OR REPLACE INTO voices VALUES(?,?)",(ch.id,member.id))
        try:
            await member.move_to(ch)
        except d.HTTPException:
            await cleanup(g,ch.id)
            raise


@client.event
async def on_member_join(member):
    if member.guild.id==GUILD and not member.bot and "👋┃кто-зашел" in rooms:
        await rooms["👋┃кто-зашел"].send(embed=embed("Добро пожаловать в Grozny Mountains!",member.mention))


@client.event
async def on_message(m):
    if (m.guild and m.guild.id==GUILD and not intents.members and m.type==d.MessageType.new_member
            and "👋┃кто-зашел" in rooms and m.channel!=rooms["👋┃кто-зашел"]):
        await rooms["👋┃кто-зашел"].send(embed=embed("Добро пожаловать в Grozny Mountains!",m.author.mention))
        return
    if not m.guild or m.guild.id!=GUILD or m.author.bot or m.channel!=rooms.get("💬┃чат"):
        return
    now = int(time.time())
    with db:
        score,stamp = db.execute("SELECT score,stamp FROM xp WHERE uid=?",(m.author.id,)).fetchone() or (0,0)
        if now-stamp<60:
            return
        score += 1
        db.execute("INSERT OR REPLACE INTO xp VALUES(?,?,?)",(m.author.id,score,now))
    if score%20==0:
        await rooms["🏅┃повышения-уровня"].send(embed=embed("Новый уровень",f"{m.author.mention} • Уровень {score//20}"))


async def main():
    async with client:
        for mode in ("ticket","voice","close"):
            client.add_view(Controls(mode))
        await client.start(os.environ["DISCORD_BOT_TOKEN"])


if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
