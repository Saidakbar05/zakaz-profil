import asyncio
from html import escape
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Message, WebAppInfo
from backend import config, sheets

bot, dp, router = Bot(config.BOT_TOKEN), Dispatcher(), Router()
dp.include_router(router)
admin = F.from_user.id.in_(config.ADMIN_IDS)
phones = {}

def web(text, query=""):
    return [Btn(text=text, web_app=WebAppInfo(url=config.WEBAPP_URL + "/" + query))]

def money(v):
    return f"{sheets.num(v):,.0f}".replace(",", " ")

ICONS = {sheets.NEW: "🆕", sheets.OK: "✅", sheets.DONE: "📦", sheets.CANCEL: "❌"}

def order_text(o):
    e = lambda k: escape(str(o[k]))
    return (f"{ICONS.get(o['holat'], '')} <b>{e('holat').upper()}</b>\n<code>{e('raqam')}</code>\n\n"
            f"👤 {e('mijoz')} {('@' + e('username')) if o['username'] else ''}\n📞 {e('telefon')}\n\n"
            f"<blockquote>{escape(str(o['tovarlar'])[:3000])}</blockquote>\n💰 <b>Jami: {money(o['jami'])} so'm</b>")

def buttons(o):
    step = {sheets.NEW: ("✅ Tasdiqlash", "ok"), sheets.OK: ("📦 Berildi", "give")}.get(o["holat"])
    if not step: return None
    return Kb(inline_keyboard=[[Btn(text=step[0], callback_data=f"{step[1]}:{o['raqam']}"),
                                Btn(text="❌ Bekor qilish", callback_data=f"no:{o['raqam']}")]])

notify_lock = asyncio.Lock()  # bitta zakaz ikki marta ketmasligi uchun

async def notify_pending():
    async with notify_lock:
        for o in await asyncio.to_thread(sheets.orders):
            if o["holat"] == sheets.NEW and not o["admin_xabar"]:
                await bot.send_message(config.ADMIN_CHAT_ID, order_text(o), reply_markup=buttons(o), parse_mode="HTML")
                await asyncio.to_thread(sheets.mark_sent, str(o["raqam"]))

@router.message(CommandStart(), F.chat.type == "private")
async def start(m: Message):
    await m.answer("<b>METROX PROFILE</b>\n\nAssalomu alaykum! 👋\nProfil va mahkamlash vositalari, tayanch oyoqchalar, yashirin petlyalar.\n\nTanlash uchun <b>Katalog</b>ni bosing 👇", parse_mode="HTML", reply_markup=Kb(inline_keyboard=[
        web("🛍 Katalog"), web("📋 Buyurtmalarim", "?view=orders")]))

@router.message(F.contact)
async def contact(m: Message):
    if m.contact.user_id == m.from_user.id:
        phones[m.from_user.id] = "+" + m.contact.phone_number.lstrip("+")

albums = {}  # albom: tovar id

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

@router.message(Command("ochir"), admin)
async def clear_photos(m: Message, command: CommandObject):
    pid = (command.args or "").strip()
    if not pid.isdigit(): return await m.answer("Format: /ochir 14")
    ok = await asyncio.to_thread(sheets.set_product, pid, "photo_file_id", "")
    await m.answer("🗑 Rasmlar o'chirildi" if ok else "Bunday id topilmadi")

ACTIONS = {  # tugma: (qaysi holatdan, yangi holat, mijozga xabar)
    "ok": ((sheets.NEW,), sheets.OK, "✅ tasdiqlandi, olib ketishingiz mumkin."),
    "give": ((sheets.OK,), sheets.DONE, "📦 topshirildi. Xaridingiz uchun rahmat!"),
    "no": ((sheets.NEW, sheets.OK), sheets.CANCEL, "❌ bekor qilindi."),
}

@router.callback_query(F.data.regexp(r"^(ok|give|no):"))
async def decide(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, oid = c.data.split(":", 1)
    allowed, status, text = ACTIONS[action]
    await c.answer("Bajarilmoqda...")
    try: order, err = await asyncio.to_thread(sheets.change, oid, allowed, status, c.from_user.id)
    except Exception:
        await c.message.reply("⚠️ Sheets xatosi. Tugmani qayta bosing.")
        raise
    if not order: return await c.message.reply(f"⚠️ {err}")
    await c.message.edit_text(order_text(order), reply_markup=buttons(order), parse_mode="HTML")
    if action == "ok": text += f"\n📍 {config.env('SHOP_ADDRESS', '')}"
    try: await bot.send_message(order["user_id"], f"<b>Buyurtma</b> <code>{oid}</code>\n\n{escape(text)}\n💰 {money(order['jami'])} so'm", parse_mode="HTML")
    except Exception: await c.message.reply("⚠️ Mijozga xabar bormadi (botni bloklagan bo'lishi mumkin).")
