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
DISPLAY = {
    "Владелец": 0x0E0404,
    "Комьюнити Менеджер": 0x1E1692,
    "Разработчик": 0xAD1457,
    "Модератор": 0x04EC61,
    "FAME": 0x369876,
    "Игрок": 0x7B76B1,
}
ROLES = {**DISPLAY, "Администратор": 0xDE565B, "Медиа": 0xBB80FA}
badges = {}
assigned = set()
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
            owner = u if uid == u.id else g.get_member(uid)
            if owner is None:
                try:
                    owner = await g.fetch_member(uid)
                except d.NotFound:
                    pass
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


async def assign_badge(member):
    if not isinstance(member,d.Member) or member.guild.id != GUILD or member.bot:
        return
    name = "Владелец" if member.id == member.guild.owner_id else "Игрок"
    role = badges.get(name)
    if not role or member.id in assigned:
        return
    if role.permissions.value or role.managed:
        logging.warning("Badge skipped: non-cosmetic role %s", name)
        return
    try:
        if role not in member.roles:
            await member.add_roles(role, reason="Grozny Mountains • группа участника")
        assigned.add(member.id)
    except d.HTTPException as exc:
        logging.warning("GM badge failed %s code=%s",name,exc.code)


async def sync_badges(g, roles):
    assigned.clear()
    badges.clear()
    for name,color in DISPLAY.items():
        role = roles[name]
        if role.managed or role >= g.me.top_role:
            logging.warning("GM role above bot: %s",name)
            continue
        if not role.hoist or role.colour.value != color:
            role = await role.edit(hoist=True, colour=d.Colour(color),reason="Grozny Mountains • оформление")
        badges[name] = role
    # Discord can give several newly created roles the same numeric position.
    # Use the actual sorted hierarchy and settle one role at a time from the top.
    current = sorted(await g.fetch_roles())
    slots = [idx for idx,r in enumerate(current) if r in badges.values()]
    desired = current.copy()
    for idx,role in zip(reversed(slots), badges.values()):
        desired[idx] = role
    for _ in range(2):
        if not slots:
            break
        for idx in range(max(slots),min(slots)-1,-1):
            target = desired[idx]
            if current[idx] == target or target.managed or target >= g.me.top_role:
                continue
            result = await g.edit_role_positions(positions={target:idx},reason="Grozny Mountains • порядок групп")
            current = sorted(result)
        current = sorted(await g.fetch_roles())
        if [r for r in current if r in badges.values()] == list(reversed(badges.values())):
            break
    ordered = sorted((r for r in current if r in badges.values()),reverse=True)
    verified = [r.name for r in ordered if r.hoist and r.colour.value==DISPLAY[r.name]]
    print("GM display verified",len(verified),"order",verified==list(DISPLAY),flush=True)
    print("GM layout",','.join(f"{list(DISPLAY).index(r.name)}@{r.position}" for r in ordered),flush=True)
    owner = g.owner or await g.fetch_member(g.owner_id)
    await assign_badge(owner)
    for member in g.members:
        await assign_badge(member)
    if len(assigned)+sum(m.bot for m in g.members) < (g.member_count or 0):
        try:
            async for member in g.fetch_members(limit=None):
                await assign_badge(member)
        except (d.ClientException,d.HTTPException):
            logging.warning("GM member list unavailable. Enable Server Members Intent and WELCOME=1")
    print("GM owner",g.owner_id in assigned,"players",len(assigned-{g.owner_id}),
          "members",g.member_count,"cachedBots",sum(m.bot for m in g.members),flush=True)


async def setup(g):
    community = "COMMUNITY" in g.features
    staff = {}
    roles = {}
    for name,color in ROLES.items():
        role = d.utils.get(g.roles, name=name)
        if not role:
            role = await g.create_role(name=name, colour=d.Colour(color), permissions=d.Permissions.none())
        roles[name] = role
        if name in ("Администратор","Модератор"):
            staff[role] = d.PermissionOverwrite(send_messages=True, manage_messages=True)
    try:
        await sync_badges(g,roles)
    except d.HTTPException:
        logging.exception("GM role setup failed")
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
    await assign_badge(member)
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
    await assign_badge(member)
    if member.guild.id==GUILD and not member.bot and "👋┃кто-зашел" in rooms:
        await rooms["👋┃кто-зашел"].send(embed=embed("Добро пожаловать в Grozny Mountains!",member.mention))


@client.event
async def on_message(m):
    if m.guild and m.guild.id==GUILD:
        await assign_badge(m.author)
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
    global client
    token = os.environ["DISCORD_BOT_TOKEN"]
    if "WELCOME" not in os.environ:
        async with d.Client(intents=d.Intents.none()) as probe:
            await probe.login(token)
            flags = probe.application.flags
            intents.members = flags.gateway_guild_members or flags.gateway_guild_members_limited
        if intents.members:
            client = d.Client(intents=intents,allowed_mentions=d.AllowedMentions.none())
            for event in (on_ready,on_guild_join,on_voice_state_update,on_member_join,on_message):
                client.event(event)
    async with client:
        for mode in ("ticket","voice","close"):
            client.add_view(Controls(mode))
        await client.start(token)


if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
