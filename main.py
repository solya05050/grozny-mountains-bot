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
welcome_ready = asyncio.Event()
WELCOME_ROOM = "👋┃кто-зашел"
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
    print("GM top",g.me.top_role.position,"slots",[r.position for r in current if r in badges.values()],flush=True)
    if [r for r in reversed(current) if r in badges.values()] != list(badges.values()):
        # Move only display roles down. Never request a position near the bot's own rank.
        for target in badges.values():
            try:
                await g.edit_role_positions(positions={target:1},reason="Grozny Mountains • порядок групп")
            except d.HTTPException as exc:
                print("GM reorder failed",target.name,exc.code,flush=True)
                break
        current = sorted(await g.fetch_roles())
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
        welcome_ready.set()
        print("GM welcome mode=" + ("members" if intents.members else "system"), flush=True)
        if not intents.members and g.me.guild_permissions.manage_guild and g.system_channel is None:
            await g.edit(system_channel=rooms[WELCOME_ROOM])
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


async def welcome_member(member, system_channel=None):
    if member.bot or member.guild.id != GUILD:
        return
    await asyncio.wait_for(welcome_ready.wait(), timeout=120)
    assigned.discard(member.id)
    await assign_badge(member)
    channel = rooms[WELCOME_ROOM]
    if channel == system_channel:
        return  # Discord already greeted this join in the right channel.
    card = embed("👋 Добро пожаловать в Grozny Mountains!",
                 f"Привет, {member.mention}! Рады видеть тебя в Грозном.")
    await channel.send(embed=card)


@client.event
async def on_member_join(member):
    await welcome_member(member)


@client.event
async def on_message(m):
    if m.guild and m.guild.id == GUILD and m.type == d.MessageType.new_member:
        if not intents.members:
            member = m.author
            if not isinstance(member, d.Member):
                member = await m.guild.fetch_member(member.id)
            await welcome_member(member, m.channel)
        return
    if m.guild and m.guild.id==GUILD:
        await assign_badge(m.author)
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


# Owner-only Discord commands for the Grozny experience.
import aiohttp
import json
import re
from discord import app_commands as ac

UNIVERSE = 7066389515
PLACE = 94850792501867
CARS = [" Audi RS5","2000 Mercedes-Benz S600","2012 Opel astra OPC","2014 Nissan Sentra","2016 BMW M6 F12","2016 BMW M6 F13 HAMMAN","2018 Bugatti Chiron","2018 Rolls Royce Phantom","2018 Toyota Crown","2020 Brabus 900","2021 BMW M5 ASCO","2021 Dodge RAM TRX","2022 Mercedes Brabus P900 limited","2023 Kia Carnival","2024 Rolls Royce Culinan","Alfa Romeo Z","Audi A4 '98","Audi A6 '15","Audi A8 L","Audi Q7 '12","Audi RS 6 '08","Audi RS 6 '24","Audi RS4 '12","Audi RSQ8 '22","Audi Rs6 Z","Audi S3 '98","Audi S8 '16","BMW 7-series V12","BMW M340i","BMW M5 E39","BMW M5 E60 '05","BMW M5 E61 '05","BMW M5 F10 '15","BMW M5 F90","BMW M5 F90 '18","BMW M6 E63 '06","BMW M6 F13 '16","BMW X3M '22","BMW X5M F85 '15","Bmw M4 Z","Buggati Mistral","Cadillac DTS 2008","Ferrari Berlinetta","Ford C Max '08","Ford C Max beater '08","Ford F-450 SUPER DUTY","Ford Mondeo '02","Ford Mondeo sadgest","Honda Accord '10","Hyundai Sonata '15","Hyundai Tucson '23","Jeep SRT8","Jeep Wrangler","Kia Cerato '24","Kia Rio '15","Kia sorento","LS600","Lada Granta '13","Lada Priora '18","Lada Priora Black Edition '18","Lada Vesta NG '24","Lamborghini Huracan","Lamborgini Gallardo Hamman","Lexus IS F '14","Maserati Levanta","McLaren 765LT","Megane RS '24","Mercedes G63","Mercedes ML63 AMG '08","Mercedes-Benz CLS63 '14","Mercedes-Benz E63 '14","Mercedes-Benz G-Class '10","Mercedes-Benz GL63 '12","Mersedes-Benz CLS63 '17","Mersedes-Benz E320 4 Matic '99","Mitsubishi Lancer X '12","Nissan Almera '15","Nissan Qashqai '07","Nissan Teana '10","Nissan Tiida '04","Opel Astra J '12","Opel Omega B","Porsche 911","Porshe Caynne Trubo S '10","Porshe panamera '10","Renault Lattitude '10","Renault Logan '08","Renault Logan '16","Renault fluence '09","Saab","Scania R 730","Skoda Octavia '18","Skoda Octavia VRS '18","Skoda Rapid '14","Skoda octavia scout '12","Toyota Camry '07","Toyota Camry '16","Toyota Chaser","Toyota Chaser '00","Toyota Land Cruiser 200 '10","UAZ Patriot '20","VAZ 2105 '90","VAZ 2109 '90","VAZ 21099 '04","Volkswagen Polo '18","Volkswagen Touareg '15","Vw Tiguan R Line '22"]
ANNOUNCEMENTS = ["Обновление через 5 минут", "Перезапуск через минуту",
                 "Обновление установлено", "Мероприятие в центре города", "Технические работы завершены"]
CAUSES = ["Нарушение правил", "Оскорбления", "Спам", "Помехи игрокам", "Использование читов"]
PERIODS = {"5 минут":300,"15 минут":900,"1 час":3600,"1 день":86400,"7 дней":604800,"Навсегда":-1}
audit = sqlite3.connect(os.getenv("DB_PATH", "mountains.sqlite"))
audit.execute("CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, ts INTEGER, actor TEXT, action TEXT, payload TEXT, status TEXT)")
last_action = {}

async def check_cloud():
    key=os.getenv("ROBLOX_MESSAGING_KEY","").strip()
    if not key:
        print("GM messaging missing",flush=True)
        return
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(f"https://apis.roblox.com/cloud/v2/universes/{UNIVERSE}:publishMessage",
                    headers={"x-api-key":key},allow_redirects=False,
                    json={"topic":"GroznyHealthV1","message":"ping"}) as response:
                print("GM messaging HTTP",response.status,flush=True)
    except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
        print("GM messaging check unavailable",flush=True)

def authorized(i):
    return i.guild_id == GUILD and i.guild is not None and i.user.id == i.guild.owner_id and not i.user.bot

async def execute(i, action, fields):
    if not authorized(i):
        return await i.response.send_message("Доступ только у владельца Grozny Mountains.",ephemeral=True)
    if not i.response.is_done():
        await i.response.defer(ephemeral=True,thinking=True)
    now = int(time.time())
    wait = 120 if action=="shutdown" else 3
    if now-last_action.get(action,0)<wait:
        return await i.followup.send("Подождите перед повторной командой.",ephemeral=True)
    rid = str(i.id)
    data = dict(id=rid,at=now,by=str(i.user.id),guild=str(GUILD),action=action,**fields)
    raw = json.dumps(data,ensure_ascii=False,separators=(",",":"))
    with audit:
        if not audit.execute("INSERT OR IGNORE INTO actions VALUES(?,?,?,?,?,?)",
                (rid,now,str(i.user.id),action,raw,"pending")).rowcount:
            return await i.followup.send("Запрос уже зарегистрирован.",ephemeral=True)
    last_action[action]=now
    result = "Ответ не получен. Перед повтором проверьте игру."
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
            if action=="online":
                async with session.get("https://games.roblox.com/v1/games",params={"universeIds":str(UNIVERSE)}) as res:
                    if res.status==200:
                        entry=next(x for x in (await res.json())["data"] if x["id"]==UNIVERSE)
                        result=f"Сейчас в игре — **{entry['playing']}**"
                    else:
                        result=f"Статистика недоступна (HTTP {res.status})."
            else:
                restart=action=="shutdown"
                env="ROBLOX_RESTART_KEY" if restart else "ROBLOX_MESSAGING_KEY"
                key=os.getenv(env,"").strip()
                if not key:
                    result=f"В БотХосте не настроен {env}. Запрос не отправлен."
                    last_action.pop(action,None)
                else:
                    method="restartServers" if restart else "publishMessage"
                    body={"placeIds":[PLACE],"closeAllVersions":True} if restart else {"topic":"GroznyAdminV1","message":raw}
                    async with session.post(f"https://apis.roblox.com/cloud/v2/universes/{UNIVERSE}:{method}",
                            headers={"x-api-key":key},json=body,allow_redirects=False) as res:
                        if 200<=res.status<300:
                            result="Roblox принял запрос перезапуска." if restart else "Отправлено в Roblox. Доставка и выполнение не подтверждены."
                        else:
                            result=f"Roblox отклонил запрос (HTTP {res.status}). Проверьте права ключа."
    except (aiohttp.ClientError,asyncio.TimeoutError,ValueError,KeyError,StopIteration):
        pass
    with audit:
        audit.execute("UPDATE actions SET status=? WHERE id=?",(result,rid))
    logging.info("GM admin actor=%s request=%s action=%s target=%s result=%s",i.user.id,rid,action,fields.get("user","-"),result)
    await i.followup.send(result+"\nЗапрос "+rid,ephemeral=True)


class Approval(d.ui.View):
    def __init__(self, action, fields):
        super().__init__(timeout=45)
        self.action,self.fields,self.done=action,fields,False

    @d.ui.button(label="Подтвердить",style=d.ButtonStyle.danger)
    async def confirm(self,i:d.Interaction,button:d.ui.Button):
        if self.done or not authorized(i):
            return await i.response.send_message("Запрос недоступен.",ephemeral=True)
        self.done=True
        self.stop()
        await i.response.edit_message(content="Запрос подтверждён.",view=None)
        await execute(i,self.action,self.fields)

    @d.ui.button(label="Отмена",style=d.ButtonStyle.secondary)
    async def cancel(self,i:d.Interaction,button:d.ui.Button):
        self.done=True
        self.stop()
        await i.response.edit_message(content="Отменено.",view=None)


async def request_action(i,action,summary,**fields):
    if not authorized(i):
        return await i.response.send_message("Доступ только владельцу.",ephemeral=True)
    if "user" in fields and not re.fullmatch(r"[a-zA-Z0-9_]{1,20}",fields["user"]):
        return await i.response.send_message("Укажите логин Roblox без @ и пробелов.",ephemeral=True)
    if action=="car" and fields["value"] not in CARS:
        return await i.response.send_message("Выберите авто из подсказок.",ephemeral=True)
    name=fields.get("user")
    line=f"Игрок онлайн • `{name}`\n" if name else ""
    await i.response.send_message(f"**Grozny Mountains  /  {action}**\n{line}{summary}\nПодтверждение действует 45 секунд.",
                                  view=Approval(action,fields),ephemeral=True)


def admin_commands(bot):
    tree=ac.CommandTree(bot)
    guild=d.Object(id=GUILD)
    def command(name,description):
        def bind(fn):
            return tree.command(name=name,description=description,guild=guild)(ac.default_permissions(administrator=True)(fn))
        return bind

    @command("online","Узнать онлайн Grozny Mountains")
    async def online(i:d.Interaction):
        await execute(i,"online",{})

    @command("money","Выдать рубли игроку онлайн по логину Roblox")
    async def money(i:d.Interaction,player:str,amount:ac.Range[int,1,1000000000]):
        await request_action(i,"money",f"Начислить {amount:,} ₽",user=player,value=amount)

    @command("vip","Выдать игровой VIP игроку онлайн")
    async def vip(i:d.Interaction,player:str):
        await request_action(i,"vip","Активировать VIP",user=player)

    @command("car","Выдать машину из гаража игры по логину Roblox")
    async def car(i:d.Interaction,player:str,model:str):
        await request_action(i,"car",f"Выдать {model}",user=player,value=model)

    @car.autocomplete("model")
    async def search(i:d.Interaction,current:str):
        if not authorized(i):
            return []
        return [ac.Choice(name=n.strip(),value=n) for n in CARS if current.casefold() in n.casefold()][:25]

    reasons=[ac.Choice(name=n,value=j) for j,n in enumerate(CAUSES,1)]

    @command("kick","Отключить игрока по логину Roblox")
    @ac.choices(reason=reasons)
    async def kick(i:d.Interaction,player:str,reason:ac.Choice[int]):
        await request_action(i,"kick",reason.name,user=player,cause=reason.value,duration=300)

    @command("ban","Заблокировать игрока онлайн в этой игре")
    @ac.choices(reason=reasons,period=[ac.Choice(name=n,value=v) for n,v in PERIODS.items()])
    async def ban(i:d.Interaction,player:str,reason:ac.Choice[int],period:ac.Choice[int]):
        await request_action(i,"ban",reason.name+" • "+period.name,user=player,cause=reason.value,duration=period.value)

    @command("announce","Отправить объявление во все активные серверы")
    @ac.choices(message=[ac.Choice(name=n,value=j) for j,n in enumerate(ANNOUNCEMENTS,1)])
    async def announce(i:d.Interaction,message:ac.Choice[int]):
        await request_action(i,"announce",message.name,value=message.value)

    @command("shutdown","Перезапустить все серверы плейса Грозный")
    async def shutdown(i:d.Interaction):
        await request_action(i,"shutdown","Перезапустить ВСЕ серверы Грозного. Текущие поездки прервутся.")

    return tree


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
        tree=admin_commands(client)
        await client.login(token)
        try:
            scope=d.Object(id=GUILD)
            existing=await tree.fetch_commands(guild=scope)
            if any(not tree.get_command(c.name,guild=scope,type=c.type) for c in existing):
                raise RuntimeError("Other guild commands exist, skipping overwrite")
            synced=await tree.sync(guild=scope)
            print("GM commands synced",len(synced),flush=True)
        except Exception:
            logging.exception("GM command sync failed")
        await check_cloud()
        await client.connect()


if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
