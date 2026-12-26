import asyncio, json, logging, re
from html import escape
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, CallbackQuery,
                           InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Message,
                           ReactionTypeEmoji, WebAppInfo)
from backend import config, sheets

bot, dp, router = Bot(config.BOT_TOKEN), Dispatcher(), Router()
dp.include_router(router)
admin = F.from_user.id.in_(config.ADMIN_IDS)
phones, albums = {}, {}
PAID = "To'landi"
HINT = "Savolingiz bo'lsa, shu chatga yozing."
OPEN = (sheets.NEW, sheets.OK, sheets.ROAD)
PAY_TEXT = {"Kutilmoqda": "kutilmoqda", "Chek yuborildi": "chek keldi, tekshiring", PAID: "tasdiqlandi ✅"}
CODE = re.compile(r"\b(?:MX-\d{6}-[0-9A-F]{6}|M-\d+)\b")
ICONS = {sheets.NEW: "🟡", sheets.OK: "🔵", sheets.ROAD: "🟣", sheets.DONE: "🟢", sheets.CANCEL: "🔴"}
NOPAY = "🚫 <b>To'lov hali tushmagan.</b> Tekshirib, chekni qayta yuboring."

def web(text, query=""):
    return [Btn(text=text, web_app=WebAppInfo(url=config.WEBAPP_URL + "/" + query))]

def money(v):
    return f"{sheets.num(v):,.0f}".replace(",", " ")

def items_text(o):
    lines = [f"{escape(str(i['name']))}\n{i['qty']:g} {escape(str(i['unit']))} × {money(i['price'])} = <b>{money(i['sum'])}</b>"
             for i in json.loads(o["items_json"])]
    return f"<blockquote>{chr(10).join(lines)[:2500]}</blockquote>"

def order_text(o, note=""):
    """Adminning bitta kartasi."""
    e = lambda k: escape(str(o.get(k, "")))
    where = (f"🚕 <b>TAKSIDA YUBORISH</b>\n📍 {e('manzil')}" if o.get("yetkazish") == "Yetkaziladi"
             else "📞 <b>O'ZI OLIB KETADI</b>")
    pay = f"\nTo'lov: <b>{PAY_TEXT.get(o['tolov'], e('tolov'))}</b>" if o.get("tolov") else ""
    user = f", @{e('username')}" if o.get("username") else ""
    if o["holat"] == sheets.CANCEL and o.get("tolov") == PAID: note = "❗️ To'langan edi, pulni qaytaring."
    return ((f"{note}\n\n" if note else "") +
            f"{ICONS.get(o['holat'], '')} <b>{e('holat').upper()}</b>  <code>{e('raqam')}</code>\n{where}\n\n"
            f"<b>{e('mijoz')}</b>{user}\n📞 {e('telefon')}\n{items_text(o)}\n<b>JAMI: {money(o['jami'])} so'm</b>{pay}")

def client_text(o, note=""):
    """Mijozning bitta kartasi: holatga qarab o'zgaradi."""
    state, delivery = o["holat"], o.get("yetkazish") == "Yetkaziladi"
    title = {sheets.NEW: "Buyurtmangiz qabul qilindi ✅", sheets.OK: "Buyurtmangiz tasdiqlandi ✅", sheets.ROAD: "Buyurtmangiz yo'lda 🚕",
             sheets.DONE: "Buyurtma yakunlandi ✅", sheets.CANCEL: "Buyurtma bekor qilindi ❌"}[state]
    parts = [f"<b>{title}</b>\n<code>{o['raqam']}</code>", items_text(o),
             f"<b>Jami: {money(o['jami'])} so'm</b>\n{'🚕 Taksida yuboramiz' if delivery else '📞 Tayyor bo‘lgach siz bilan bog‘lanamiz'}"]
    if state == sheets.OK:
        if o.get("tolov") in ("Chek yuborildi", PAID):
            parts.append("🧾 Chekingiz qabul qilindi.")
        else:
            number = config.env("CARD_NUMBER", "")
            if number:
                parts.append(f"💳 Karta: <code>{escape(number)}</code>\n{escape(config.env('CARD_OWNER', ''))}\n"
                             "To'lagach, <b>chek skrinshotini shu yerga yuboring</b>.")
            if delivery:
                parts.append("Buyurtma to'lovdan keyin jo'natiladi. Taksi haqi haydovchiga alohida to'lanadi.")
    if state == sheets.ROAD: parts.append("Buyurtma qo'lingizga yetgach, pastdagi tugmani bosing.")
    if state == sheets.DONE: parts.append("Xaridingiz uchun rahmat!")
    if note: parts.append(note)
    parts.append(f"<i>{'Tez orada bog‘lanamiz. ' if state == sheets.NEW else ''}{HINT}</i>")
    return "\n\n".join(parts)

def client_cancel(oid, sure=False):
    row = ([Btn(text="Ha, bekor qilaman", callback_data=f"cy:{oid}"), Btn(text="Yo'q", callback_data=f"cn:{oid}")]
           if sure else [Btn(text="✖️ Buyurtmani bekor qilish", callback_data=f"cx:{oid}")])
    return Kb(inline_keyboard=[row])

def client_got(oid, sure=False):
    row = ([Btn(text="Ha, oldim", callback_data=f"gy:{oid}"), Btn(text="Yo'q", callback_data=f"gn:{oid}")]
           if sure else [Btn(text="✅ Buyurtmani oldim", callback_data=f"gx:{oid}")])
    return Kb(inline_keyboard=[row])

def client_buttons(o):
    if o["holat"] == sheets.NEW: return client_cancel(o["raqam"])
    if o["holat"] == sheets.ROAD: return client_got(o["raqam"])

def payment_row(oid):
    return [Btn(text="💵 To'lov keldi", callback_data=f"paid:{oid}"),
            Btn(text="🚫 To'lov tushmadi", callback_data=f"nopay:{oid}")]

def buttons(o):
    oid, state = o["raqam"], o["holat"]
    cancel = Btn(text="✖️ Bekor", callback_data=f"no:{oid}")
    give = Btn(text="📦 Berildi", callback_data=f"give:{oid}")
    if state == sheets.NEW:
        return Kb(inline_keyboard=[[Btn(text="✅ Tasdiqlash", callback_data=f"ok:{oid}"), cancel]])
    if state == sheets.ROAD:
        return Kb(inline_keyboard=[[Btn(text="✅ Yetib bordi, yopish", callback_data=f"done:{oid}"), cancel]])
    if state != sheets.OK: return None
    delivery = o.get("yetkazish") == "Yetkaziladi"
    if delivery: give = Btn(text="🚕 Taksiga berildi", callback_data=f"send:{oid}")
    if o.get("tolov") == PAID:
        return Kb(inline_keyboard=[[give, Btn(text="↩️ Orqaga", callback_data=f"undo:{oid}")], [cancel]])
    last = [cancel] if delivery else [give, cancel]
    return Kb(inline_keyboard=[payment_row(oid), last])

async def drop(chat, msg_id):
    """Eski kartani o'chiradi (48 soatdan eskisi o'chmasa, tugmalari olinadi)."""
    if not msg_id: return
    try: await bot.delete_message(chat, int(sheets.num(msg_id)))
    except Exception:
        try: await bot.edit_message_reply_markup(chat_id=chat, message_id=int(sheets.num(msg_id)), reply_markup=None)
        except Exception: pass

async def show_client(o, note=""):
    """Chek bo'lsa, chek rasmi va ma'lumot mijozda ham bitta xabarda."""
    text = client_text(o, note)
    kind, _, file_id = str(o.get("chek", "")).partition(":")
    kw = {"parse_mode": "HTML", "reply_markup": client_buttons(o)}
    try:
        if file_id and len(re.sub("<[^>]+>", "", text)) <= 1000:
            send = bot.send_document if kind == "d" else bot.send_photo
            msg = await send(o["user_id"], file_id, caption=text, **kw)
        else:
            msg = await bot.send_message(o["user_id"], text, **kw)
    except Exception:
        return False  # mijoz botni bloklagan
    await drop(o["user_id"], o.get("mijoz_msg"))
    o["mijoz_msg"] = msg.message_id
    await asyncio.to_thread(sheets.update, str(o["raqam"]), {"mijoz_msg": msg.message_id})
    return True

async def show_admin(o, note=""):
    """Admin kartasi. Chek bo'lsa, chek rasmi va ma'lumot bitta xabarda."""
    text, kb = order_text(o, note), buttons(o)
    kind, _, file_id = str(o.get("chek", "")).partition(":")
    args = {"chat_id": config.ADMIN_CHAT_ID, "parse_mode": "HTML", "reply_markup": kb}
    send = bot.send_document if kind == "d" else bot.send_photo
    if file_id and len(re.sub("<[^>]+>", "", text)) <= 1000:
        msg = await send(config.ADMIN_CHAT_ID, file_id, caption=text, parse_mode="HTML", reply_markup=kb)
    else:
        if file_id: await send(config.ADMIN_CHAT_ID, file_id, caption=str(o["raqam"]))
        msg = await bot.send_message(text=text, **args)
    await drop(config.ADMIN_CHAT_ID, o.get("admin_msg"))
    o["admin_msg"] = msg.message_id
    await asyncio.to_thread(sheets.update, str(o["raqam"]), {"admin_msg": msg.message_id, "admin_xabar": 1})

notify_lock = asyncio.Lock()  # bitta zakaz ikki marta ketmasligi uchun

async def notify_pending():
    async with notify_lock:
        for o in await asyncio.to_thread(sheets.orders):
            if o["holat"] == sheets.NEW and not o["admin_xabar"]:
                await show_admin(o)
                await show_client(o)

@router.message(CommandStart(), F.chat.type == "private")
async def start(m: Message):
    await m.answer("<b>METROX PROFILE</b>\n\nAssalomu alaykum! 👋\nProfil va mahkamlash vositalari, tayanch oyoqchalar, "
                   "yashirin petlyalar.\n\nTanlash uchun <b>Katalog</b>ni bosing 👇\n\n" + HINT, parse_mode="HTML",
                   reply_markup=Kb(inline_keyboard=[web("🛍 Katalog"), web("📋 Buyurtmalarim", "?view=orders")]))

@router.message(F.contact)
async def contact(m: Message):
    if m.contact.user_id == m.from_user.id:
        phones[m.from_user.id] = "+" + m.contact.phone_number.lstrip("+")
        try: await m.delete()  # raqam olindi, chatda qolmasin
        except Exception: pass

USER = re.compile(r"ID: (\d+)")

def replied(m: Message):
    """Admin bot yuborgan xabarga reply qildimi? Zakaz raqami yoki mijoz ID si kerak."""
    r = m.reply_to_message
    if not r or not r.from_user or r.from_user.id != bot.id: return False
    text = r.text or r.caption or ""
    uid, oid = USER.search(text), CODE.search(text)
    return {"uid": uid and int(uid[1]), "oid": oid and oid[0]} if uid or oid else False

@router.message(admin, F.chat.id == config.ADMIN_CHAT_ID, replied)
async def admin_reply(m: Message, uid: int | None, oid: str | None):
    if not uid:
        uid = next((o["user_id"] for o in await asyncio.to_thread(sheets.orders) if str(o["raqam"]) == oid), None)
    if not uid: return await m.reply("Buyurtma topilmadi")
    try:
        if m.text: await bot.send_message(uid, f"💬 <b>METROX:</b>\n{escape(m.text)}", parse_mode="HTML")
        else: await m.copy_to(uid)
    except Exception:
        return await m.reply("⚠️ Mijozga bormadi")
    try: await m.react([ReactionTypeEmoji(emoji="👍")])  # yuborildi belgisi, ortiqcha xabarsiz
    except Exception: pass

@router.message(F.photo, admin)
async def photo(m: Message):
    pid = (m.caption or "").strip()
    if pid.isdigit():
        if m.media_group_id: albums[m.media_group_id] = pid
    else:
        pid = albums.get(m.media_group_id) if m.media_group_id else None
    if not pid: return await m.answer("Rasm izohiga tovar id raqamini yozing, masalan: 14")
    count = await asyncio.to_thread(sheets.add_photo, pid, m.photo[-1].file_id)
    if count is None: return await m.answer("Bunday id topilmadi")
    if not count: return await m.answer("10 tadan ortiq rasm qo'yib bo'lmaydi")
    await m.answer(f"✅ {pid}-tovar: {count} ta rasm")

@router.message(Command("zakazlar"), admin, (F.chat.type == "private") | (F.chat.id == config.ADMIN_CHAT_ID))
async def open_orders(m: Message):
    found = [o for o in await asyncio.to_thread(sheets.orders) if o["holat"] in OPEN]
    if not found: return await m.answer("✨ Ochiq buyurtma yo'q")
    new = sum(o["holat"] == sheets.NEW for o in found)
    await m.answer(f"📋 Ochiq buyurtmalar: {len(found)}\n🟡 Yangi: {new}   🔵 Jarayonda: {len(found) - new}"
                   + ("\n\nOxirgi 10 tasi:" if len(found) > 10 else ""))
    for o in found[-10:]:
        await show_admin(o)

@router.message(Command("ochir"), admin)
async def clear_photos(m: Message, command: CommandObject):
    pid = (command.args or "").strip()
    if not pid.isdigit(): return await m.answer("Format: /ochir 14")
    ok = await asyncio.to_thread(sheets.set_product, pid, "photo_file_id", "")
    await m.answer("🗑 Rasmlar o'chirildi" if ok else "Bunday id topilmadi")

ACTIONS = {  # tugma: (qaysi holatdan, yangi holat)
    "ok": ((sheets.NEW,), sheets.OK), "paid": ((sheets.OK,), sheets.OK),
    "nopay": ((sheets.OK,), sheets.OK), "undo": ((sheets.OK,), sheets.OK),
    "give": ((sheets.OK,), sheets.DONE), "no": (OPEN, sheets.CANCEL),
    "send": ((sheets.OK,), sheets.ROAD), "done": ((sheets.ROAD,), sheets.DONE),
}

def checker(action):
    def check(o):
        if action in ("paid", "nopay") and o.get("tolov") == PAID: return "To'lov allaqachon tasdiqlangan"
        if action == "undo" and o.get("tolov") != PAID: return "To'lov tasdiqlanmagan"
        delivery = o.get("yetkazish") == "Yetkaziladi"
        if action == "give" and delivery: return "Yetkazib berishda \"Taksiga berildi\" tugmasini bosing"
        if action == "send" and (not delivery or o.get("tolov") != PAID): return "Avval to'lovni tasdiqlang"
    return check

@router.callback_query(F.data.regexp(r"^(ok|paid|nopay|undo|give|no|send|done):"))
async def decide(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, oid = c.data.split(":", 1)
    allowed, status = ACTIONS[action]
    extra = {"ok": {"tolov": "Kutilmoqda"}, "paid": {"tolov": PAID}, "give": {"tolov": PAID},
             "nopay": {"tolov": "Kutilmoqda"}, "undo": {"tolov": "Chek yuborildi"}}.get(action)
    await c.answer("Bajarilmoqda...")
    try: order, err = await asyncio.to_thread(sheets.change, oid, allowed, status, c.from_user.id, extra, checker(action))
    except Exception:
        await c.message.reply("⚠️ Sheets xatosi. Tugmani qayta bosing.")
        raise
    if not order: return await c.message.reply(f"⚠️ {err.replace('Allaqachon:', 'Buyurtma holati:')}")
    note = "Mijozga to'lov tushmagani aytildi." if action == "nopay" else ""
    edit = c.message.edit_text if c.message.text else c.message.edit_caption
    try: await edit(**{"text" if c.message.text else "caption": order_text(order, note)},
                    reply_markup=buttons(order), parse_mode="HTML")
    except Exception: logging.exception("Karta yangilanmadi: %s", oid)
    if action not in ("paid", "undo"):  # paid/undo faqat adminga ko'rinadi
        if not await show_client(order, NOPAY if action == "nopay" else ""):
            await c.message.reply("⚠️ Mijozga xabar bormadi.")

@router.callback_query(F.data.regexp(r"^(cx|cy|cn):"))
async def client_decide(c: CallbackQuery):
    action, oid = c.data.split(":", 1)
    if action != "cy":
        await c.answer()
        return await c.message.edit_reply_markup(reply_markup=client_cancel(oid, sure=action == "cx"))
    mine = lambda o: None if str(o["user_id"]) == str(c.from_user.id) else "Buyurtma topilmadi"
    order, err = await asyncio.to_thread(sheets.change, oid, (sheets.NEW,), sheets.CANCEL, "", None, mine)
    if not order:
        await c.message.edit_reply_markup(reply_markup=None)
        return await c.answer("Endi bu tugma bilan bekor qilib bo'lmaydi. Shu chatga yozing.", show_alert=True)
    await c.answer("Bekor qilindi")
    await show_client(order)
    await show_admin(order, "❗️ <b>Mijoz o'zi bekor qildi</b>")

@router.callback_query(F.data.regexp(r"^(gx|gy|gn):"))
async def client_received(c: CallbackQuery):
    action, oid = c.data.split(":", 1)
    if action != "gy":
        await c.answer()
        return await c.message.edit_reply_markup(reply_markup=client_got(oid, sure=action == "gx"))
    mine = lambda o: None if str(o["user_id"]) == str(c.from_user.id) else "Buyurtma topilmadi"
    order, err = await asyncio.to_thread(sheets.change, oid, (sheets.ROAD,), sheets.DONE, "", None, mine)
    if not order:
        await c.message.edit_reply_markup(reply_markup=None)
        return await c.answer("Bu buyurtma allaqachon yopilgan.", show_alert=True)
    await c.answer("Rahmat!")
    await show_client(order)
    await show_admin(order, "✅ <b>Mijoz buyurtmani oldi</b>")

@dp.startup()
async def set_menu():
    start_cmd = BotCommand(command="start", description="Katalogni ochish")
    menu = [start_cmd, BotCommand(command="zakazlar", description="Ochiq buyurtmalar"),
            BotCommand(command="ochir", description="Tovar rasmlarini o'chirish: /ochir 14")]
    try:
        await bot.delete_my_commands(scope=BotCommandScopeAllPrivateChats())
        await bot.set_my_commands([start_cmd])
        await bot.set_my_commands(menu, scope=BotCommandScopeChat(chat_id=config.ADMIN_CHAT_ID))
    except Exception:
        logging.exception("Menyu yangilanmadi")

# Eng oxirida: mijozning oddiy xabarlari va cheklari
@router.message(F.chat.type == "private", ~admin)
async def from_client(m: Message):
    if m.text and m.text.startswith("/"): return
    mine = [o for o in await asyncio.to_thread(sheets.orders) if str(o["user_id"]) == str(m.from_user.id)]
    active = [o for o in mine if o["holat"] in OPEN]
    waiting = [o for o in mine if o["holat"] == sheets.OK and o.get("tolov") != PAID]
    if waiting and (m.photo or m.document):  # chek
        o = waiting[-1]
        chek = f"p:{m.photo[-1].file_id}" if m.photo else f"d:{m.document.file_id}"
        order, _ = await asyncio.to_thread(sheets.change, str(o["raqam"]), (sheets.OK,), sheets.OK, "",
                                           {"tolov": "Chek yuborildi", "chek": chek},
                                           lambda x: "paid" if x.get("tolov") == PAID else None)
        if order:
            await show_admin(order, "🧾 <b>Chek keldi</b>")
            if await show_client(order):
                try: await m.delete()  # chek kartaning ichida turibdi
                except Exception: pass
        return
    order = (active or mine or [None])[-1]
    head = f"💬 {m.from_user.first_name}" + (f", {order['raqam']}" if order else ", buyurtmasiz") + f"\nID: {m.from_user.id}"
    tail = "\n\n↩️ Javob berish: Reply"
    if m.text:
        await bot.send_message(config.ADMIN_CHAT_ID, f"{head}\n\n{m.text[:3800]}{tail}")
    elif m.photo or m.document or m.voice or m.video or m.audio:
        await m.copy_to(config.ADMIN_CHAT_ID, caption=f"{head}\n\n{(m.caption or '')[:800]}{tail}")
    else:
        await bot.send_message(config.ADMIN_CHAT_ID, head + tail)
        await m.copy_to(config.ADMIN_CHAT_ID)
