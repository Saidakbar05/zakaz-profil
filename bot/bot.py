import asyncio, json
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

async def tell_admin(o):
    lines = "\n".join(f"• {i['name']}: {i['qty']:g} {i['unit']} = {i['sum']:,}" for i in json.loads(o["items_json"]))
    text = (f"🆕 {o['order_id']}\n👤 {o['name']} @{o['username'] or '-'}\n📞 {o['phone']}\n\n{lines}\n\n"
            f"💰 {o['grand_total']:,} so'm")
    kb = Kb(inline_keyboard=[[Btn(text="✅ Tasdiqlash", callback_data=f"ok:{o['order_id']}"),
                              Btn(text="❌ Rad etish", callback_data=f"no:{o['order_id']}")]])
    await bot.send_message(config.ADMIN_CHAT_ID, text[:4000], reply_markup=kb)

async def add_request(pid, user):
    p = next((p for p in await asyncio.to_thread(sheets.products) if str(p["id"]) == pid), None)
    if not p: return
    def f():
        if any(str(r["user_id"]) == str(user["id"]) and str(r["product_id"]) == pid and not r["done"]
               for r in sheets.rows("Requests")):
            return False
        sheets.append("Requests", {"date": sheets.now(), "user_id": user["id"], "product_id": pid,
                                   "name": user.get("first_name", "")})
        return True
    if await asyncio.to_thread(sheets.retry, f):
        await bot.send_message(config.ADMIN_CHAT_ID,
            f"🔔 {user.get('first_name', '')} @{user.get('username', '-')} shu tovarni kutyapti:\n#{pid} {p['name_short']}")

async def restocked():
    reqs = await asyncio.to_thread(sheets.retry, lambda: sheets.rows("Requests"))
    if all(r["done"] for r in reqs): return
    prods = {str(p["id"]): p for p in await asyncio.to_thread(sheets.products, True)}
    for i, r in enumerate(reqs):
        pid = str(r["product_id"])
        p = prods.get(pid)
        if r["done"] or not p or sheets.num(p["stock_qty"]) <= 0: continue
        try: await bot.send_message(r["user_id"], f"✅ Keldi: {p['name_short']}", reply_markup=Kb(inline_keyboard=[web("🛍 Katalog")]))
        except Exception: pass  # mijoz botni bloklagan
        await asyncio.to_thread(sheets.retry, lambda: sheets.sheet("Requests").update_cell(i + 2, list(r).index("done") + 1, 1))

@router.message(CommandStart(), F.chat.type == "private")
async def start(m: Message):
    await m.answer("METROX PROFILE do'koniga xush kelibsiz!", reply_markup=Kb(inline_keyboard=[
        web("🛍 Katalog"), web("📋 Buyurtmalarim", "?view=orders")]))

@router.message(F.contact)
async def contact(m: Message):
    if m.contact.user_id == m.from_user.id:
        phones[m.from_user.id] = "+" + m.contact.phone_number.lstrip("+")

@router.message(Command("stock"), admin)
async def stock(m: Message, command: CommandObject):
    args = (command.args or "").split()
    if len(args) != 2 or not args[1].isdigit(): return await m.answer("Format: /stock 5 100")
    ok = await asyncio.to_thread(sheets.set_product, args[0], "stock_qty", int(args[1]))
    await m.answer("✅ Saqlandi" if ok else "Bunday id topilmadi")
    if ok: await restocked()

@router.message(F.photo, F.caption.regexp(r"^\d+$"), admin)
async def photo(m: Message):
    ok = await asyncio.to_thread(sheets.set_product, m.caption, "photo_file_id", m.photo[-1].file_id)
    await m.answer("✅ Rasm saqlandi" if ok else "Bunday id topilmadi")

@router.callback_query(F.data.regexp(r"^(ok|no):"))
async def decide(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, oid = c.data.split(":", 1)
    await c.answer("Bajarilmoqda...")
    status = "approved" if action == "ok" else "rejected"
    try: order, err = await asyncio.to_thread(sheets.change, oid, ("waiting_admin",), status, c.from_user.id)
    except Exception:
        await c.message.reply("⚠️ Sheets xatosi. Tugmani qayta bosing.")
        raise
    if not order: return await c.message.reply(f"⚠️ {err}")
    done = "✅ Tasdiqlandi" if status == "approved" else "❌ Rad etildi"
    await c.message.edit_text(f"{c.message.text}\n\n{done}"[:4096])
    text = (f"✅ tasdiqlandi, olib ketishingiz mumkin.\n📍 {config.env('SHOP_ADDRESS', '')}"
            if status == "approved" else "❌ rad etildi")
    await bot.send_message(order["user_id"], f"{oid}: {text}")
