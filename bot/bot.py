import asyncio, json, logging, re
from html import escape
from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Message, WebAppInfo
from backend import config, sheets

bot, dp, router = Bot(config.BOT_TOKEN), Dispatcher(), Router()
dp.include_router(router)
admin = F.from_user.id.in_(config.ADMIN_IDS)
phones = {}

def web(text, query=""):
    return [Btn(text=text, web_app=WebAppInfo(url=config.WEBAPP_URL + "/" + query))]

def money(v):
    return f"{sheets.num(v):,.0f}".replace(",", " ")

PAID = "To'landi"
HINT = "💬 Bog'lanmoqchi bo'lsangiz, shu chatga yozing."
CODE = re.compile(r"\b(?:MX-\d{6}-[0-9A-F]{6}|M-\d+)\b")
ICONS = {sheets.NEW: "🟡", sheets.OK: "🔵", sheets.DONE: "🟢", sheets.CANCEL: "🔴"}

def items_text(o, numbered=False):
    blocks = []
    for n, i in enumerate(json.loads(o["items_json"]), 1):
        name = f"{n}. {i['name']}" if numbered else i["name"]
        blocks.append(f"{escape(str(name))}\n{i['qty']:g} {escape(str(i['unit']))} × {money(i['price'])} = <b>{money(i['sum'])}</b>")
    return ("\n" if numbered else "\n\n").join(blocks)[:2500]

def order_text(o):
    e = lambda k: escape(str(o.get(k, "")))
    where = (f"🚚 <b>YETKAZIB BERISH</b>\n📍 {e('manzil')}" if o.get("yetkazish") == "Yetkaziladi"
             else "🏬 <b>MIJOZ O'ZI OLIB KETADI</b>")
    pay = f"\nTo'lov: <b>{e('tolov')}</b>" if o.get("tolov") else ""
    user = f", @{e('username')}" if o.get("username") else ""
    return (f"{ICONS.get(o['holat'], '')} <b>{e('holat').upper()}</b>  <code>{e('raqam')}</code>\n{where}\n\n"
            f"<b>{e('mijoz')}</b>{user}\n📱 {e('telefon')}\n\n{items_text(o, True)}\n\n"
            f"<b>JAMI: {money(o['jami'])} so'm</b>{pay}")

def received_text(o):
    where = "Yetkazib berish" if o.get("yetkazish") == "Yetkaziladi" else "Olib ketish"
    return (f"<b>Buyurtmangiz qabul qilindi</b> ✅\n<code>{o['raqam']}</code>\n\n{items_text(o)}\n\n"
            f"<b>Jami: {money(o['jami'])} so'm</b>\n{where}\n\n"
            "<i>Tez orada bog'lanamiz. Savolingiz bo'lsa, shu chatga yozing.</i>")

def client_cancel(oid, sure=False):
    row = ([Btn(text="Ha, bekor qilaman", callback_data=f"cy:{oid}"), Btn(text="Yo'q", callback_data=f"cn:{oid}")]
           if sure else [Btn(text="✖️ Buyurtmani bekor qilish", callback_data=f"cx:{oid}")])
    return Kb(inline_keyboard=[row])

def buttons(o):
    oid, state = o["raqam"], o["holat"]
    if state == sheets.NEW:
        row = [Btn(text="✅ Tasdiqlash", callback_data=f"ok:{oid}")]
    elif state == sheets.OK:
        cancel = Btn(text="✖️ Bekor", callback_data=f"no:{oid}")
        give = Btn(text="📦 Berildi", callback_data=f"give:{oid}")
        if o.get("tolov") == PAID:
            return Kb(inline_keyboard=[[give, Btn(text="↩️ Orqaga", callback_data=f"undo:{oid}")], [cancel]])
        rows = [payment_row(oid)]
        rows.append([cancel] if o.get("yetkazish") == "Yetkaziladi" else [give, cancel])
        return Kb(inline_keyboard=rows)
    else:
        return None
    return Kb(inline_keyboard=[row + [Btn(text="✖️ Bekor", callback_data=f"no:{oid}")]])

def payment_row(oid):
    return [Btn(text="💵 To'lov keldi", callback_data=f"paid:{oid}"),
            Btn(text="🚫 To'lov tushmadi", callback_data=f"nopay:{oid}")]

notify_lock = asyncio.Lock()  # bitta zakaz ikki marta ketmasligi uchun

async def notify_pending():
    async with notify_lock:
        for o in await asyncio.to_thread(sheets.orders):
            if o["holat"] == sheets.NEW and not o["admin_xabar"]:
                await bot.send_message(config.ADMIN_CHAT_ID, order_text(o), reply_markup=buttons(o), parse_mode="HTML")
                await asyncio.to_thread(sheets.mark_sent, str(o["raqam"]))
                await to_client(o["user_id"], received_text(o), client_cancel(o["raqam"]))

async def to_client(uid, text, kb=None):
    try:
        await bot.send_message(uid, text, parse_mode="HTML", reply_markup=kb)
        return True
    except Exception:
        return False  # mijoz botni bloklagan

def replied_order(m: Message):
    """Admin bot yuborgan zakaz xabariga reply qildimi?"""
    r = m.reply_to_message
    if not r or not r.from_user or r.from_user.id != bot.id: return False
    found = CODE.search(r.text or r.caption or "")
    return {"oid": found[0]} if found else False

@router.message(CommandStart(), F.chat.type == "private")
async def start(m: Message):
    await m.answer("<b>METROX PROFILE</b>\n\nAssalomu alaykum! 👋\nProfil va mahkamlash vositalari, tayanch oyoqchalar, yashirin petlyalar.\n\nTanlash uchun <b>Katalog</b>ni bosing 👇\n\n" + HINT, parse_mode="HTML", reply_markup=Kb(inline_keyboard=[
        web("🛍 Katalog"), web("📋 Buyurtmalarim", "?view=orders")]))

@router.message(F.contact)
async def contact(m: Message):
    if m.contact.user_id == m.from_user.id:
        phones[m.from_user.id] = "+" + m.contact.phone_number.lstrip("+")
        try: await m.delete()  # raqam olindi, chatda qolmasin
        except Exception: pass

albums = {}  # albom: tovar id

@router.message(admin, F.chat.id == config.ADMIN_CHAT_ID, replied_order)
async def admin_reply(m: Message, oid: str):
    o = next((o for o in await asyncio.to_thread(sheets.orders) if str(o["raqam"]) == oid), None)
    if not o: return await m.reply("Buyurtma topilmadi")
    if m.text: ok = await to_client(o["user_id"], f"💬 <b>Operator:</b>\n{escape(m.text)}")
    else:
        try: ok = await m.copy_to(o["user_id"])
        except Exception: ok = False
    await m.reply("✓ Mijozga yuborildi" if ok else "⚠️ Mijozga bormadi")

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
    found = [o for o in await asyncio.to_thread(sheets.orders) if o["holat"] in (sheets.NEW, sheets.OK)]
    if not found: return await m.answer("✨ Ochiq buyurtma yo'q")
    new = sum(o["holat"] == sheets.NEW for o in found)
    await m.answer(f"📋 Ochiq buyurtmalar: {len(found)}\n🆕 Yangi: {new}   ✅ Tasdiqlangan: {len(found) - new}"
                   + ("\n\nOxirgi 10 tasi:" if len(found) > 10 else ""))
    for o in found[-10:]:
        await m.answer(order_text(o), reply_markup=buttons(o), parse_mode="HTML")

@router.message(Command("ochir"), admin)
async def clear_photos(m: Message, command: CommandObject):
    pid = (command.args or "").strip()
    if not pid.isdigit(): return await m.answer("Format: /ochir 14")
    ok = await asyncio.to_thread(sheets.set_product, pid, "photo_file_id", "")
    await m.answer("🗑 Rasmlar o'chirildi" if ok else "Bunday id topilmadi")

def card_info(o):
    number = config.env("CARD_NUMBER", "")
    delivery = o.get("yetkazish") == "Yetkaziladi"
    lines = [f"✅ <b>Buyurtma tasdiqlandi</b>\n<code>{o['raqam']}</code>\n", f"💰 Tovarlar: <b>{money(o['jami'])} so'm</b>"]
    if number:
        lines.append(f"💳 Karta: <code>{escape(number)}</code>\n{escape(config.env('CARD_OWNER', ''))}\n\n"
                     "To'lagach, <b>chek skrinshotini shu yerga yuboring</b>.")
    if delivery: lines.append("🚚 Yuk to'lovdan keyin yuboriladi. Yetkazish narxi operator bilan alohida kelishiladi.")
    else: lines.append("🏬 Kelganda to'lasangiz ham bo'ladi.")
    lines.append("\n" + HINT)
    return "\n".join(lines)

ACTIONS = {  # tugma: (qaysi holatdan, yangi holat)
    "ok": ((sheets.NEW,), sheets.OK), "paid": ((sheets.OK,), sheets.OK),
    "nopay": ((sheets.OK,), sheets.OK), "undo": ((sheets.OK,), sheets.OK),
    "give": ((sheets.OK,), sheets.DONE), "no": ((sheets.NEW, sheets.OK), sheets.CANCEL),
}

def checker(action):
    def check(o):
        if action in ("paid", "nopay") and o.get("tolov") == PAID: return "To'lov allaqachon tasdiqlangan"
        if action == "undo" and o.get("tolov") != PAID: return "To'lov tasdiqlanmagan"
        if action == "give" and o.get("yetkazish") == "Yetkaziladi" and o.get("tolov") != PAID:
            return "Yetkazishda avval to'lov tasdiqlanishi kerak"
    return check

@router.callback_query(F.data.regexp(r"^(ok|paid|nopay|undo|give|no):"))
async def decide(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, oid = c.data.split(":", 1)
    allowed, status = ACTIONS[action]
    extra = {"ok": {"tolov": "Kutilmoqda"}, "paid": {"tolov": PAID},
             "nopay": {"tolov": "Kutilmoqda"}, "undo": {"tolov": "Chek yuborildi"}, "give": {"tolov": PAID}}.get(action)
    await c.answer("Bajarilmoqda...")
    try: order, err = await asyncio.to_thread(sheets.change, oid, allowed, status, c.from_user.id, extra, checker(action))
    except Exception:
        await c.message.reply("⚠️ Sheets xatosi. Tugmani qayta bosing.")
        raise
    if not order: return await c.message.reply(f"⚠️ {err}")
    try:
        if c.message.text:
            await c.message.edit_text(order_text(order), reply_markup=buttons(order), parse_mode="HTML")
        else:  # chek rasmi ostidagi tugma
            await c.message.edit_reply_markup(reply_markup=None)
            await c.message.reply(order_text(order), reply_markup=buttons(order), parse_mode="HTML")
    except TelegramBadRequest:
        pass  # karta o'zgarmagan
    text = {"ok": card_info(order),
            "nopay": f"🚫 <code>{oid}</code>: to'lov hali tushmagan. Tekshirib, chekni qayta yuboring.\n\n{HINT}",
            "give": f"📦 <code>{oid}</code>: topshirildi. Xaridingiz uchun rahmat!\n\n{HINT}",
            "no": f"❌ <code>{oid}</code>: buyurtma bekor qilindi.\n\n{HINT}"}.get(action)
    if text and not await to_client(order["user_id"], text):  # paid/undo faqat adminga ko'rinadi
        await c.message.reply("⚠️ Mijozga xabar bormadi.")
    elif action == "nopay":
        await c.message.reply("✓ Mijozga aytildi")
    if action == "no" and order.get("tolov") == PAID:
        await c.message.reply("❗️ Bu zakaz to'langan edi, pulni qaytaring.")

@router.callback_query(F.data.regexp(r"^(cx|cy|cn):"))
async def client_decide(c: CallbackQuery):
    action, oid = c.data.split(":", 1)
    if action != "cy":
        await c.answer()
        return await c.message.edit_reply_markup(reply_markup=client_cancel(oid, sure=action == "cx"))
    await c.answer("Bajarilmoqda...")
    mine = lambda o: None if str(o["user_id"]) == str(c.from_user.id) else "Buyurtma topilmadi"
    order, err = await asyncio.to_thread(sheets.change, oid, (sheets.NEW,), sheets.CANCEL, "", None, mine)
    await c.message.edit_reply_markup(reply_markup=None)
    if not order:
        return await c.message.answer("Buyurtmani endi bu tugma bilan bekor qilib bo'lmaydi. Shu chatga yozing.")
    await c.message.answer(f"<code>{oid}</code>: buyurtmangiz bekor qilindi.", parse_mode="HTML")
    await bot.send_message(config.ADMIN_CHAT_ID, "❗️ <b>Mijoz o'zi bekor qildi</b>\n\n" + order_text(order), parse_mode="HTML")

@dp.startup()
async def set_menu():
    start = BotCommand(command="start", description="Katalogni ochish")
    admin_menu = [start, BotCommand(command="zakazlar", description="Ochiq buyurtmalar"),
                  BotCommand(command="ochir", description="Tovar rasmlarini o'chirish: /ochir 14")]
    try:
        await bot.delete_my_commands(scope=BotCommandScopeAllPrivateChats())
        await bot.set_my_commands([start])
        await bot.set_my_commands(admin_menu, scope=BotCommandScopeChat(chat_id=config.ADMIN_CHAT_ID))
    except Exception:
        logging.exception("Menyu yangilanmadi")

# Eng oxirida: mijozning oddiy xabarlari va cheklari
@router.message(F.chat.type == "private", ~admin)
async def from_client(m: Message):
    if m.text and m.text.startswith("/"): return
    mine = [o for o in await asyncio.to_thread(sheets.orders)
            if str(o["user_id"]) == str(m.from_user.id)]
    if not mine:
        return await m.answer("Avval Katalogdan buyurtma bering.", reply_markup=Kb(inline_keyboard=[web("🛍 Katalog")]))
    active = [o for o in mine if o["holat"] in (sheets.NEW, sheets.OK)]
    waiting = [o for o in mine if o["holat"] == sheets.OK and o.get("tolov") != PAID]
    receipt = bool(waiting) and bool(m.photo or m.document)
    o = (waiting if receipt else active or mine)[-1]
    oid = str(o["raqam"])
    head = f"{'🧾 Chek' if receipt else '💬 Mijoz'}: {m.from_user.first_name}\n{oid}"
    if receipt: head += f"\n💰 {money(o['jami'])} so'm"
    kb = Kb(inline_keyboard=[payment_row(oid)]) if receipt else None
    if m.text:
        await bot.send_message(config.ADMIN_CHAT_ID, f"{head}\n\n{m.text}"[:4096])
    elif m.photo or m.document or m.voice or m.video or m.audio:
        await m.copy_to(config.ADMIN_CHAT_ID, caption=f"{head}\n\n{m.caption or ''}"[:1024], reply_markup=kb)
    else:
        await bot.send_message(config.ADMIN_CHAT_ID, head)
        await m.copy_to(config.ADMIN_CHAT_ID)
    if receipt:
        await asyncio.to_thread(sheets.change, oid, (sheets.OK,), sheets.OK, "", {"tolov": "Chek yuborildi"},
                                lambda x: "paid" if x.get("tolov") == PAID else None)
        await m.answer(f"🧾 Chek qabul qilindi, tekshirilmoqda.\n\n{HINT}")
