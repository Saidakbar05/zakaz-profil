import asyncio, json, logging, re, textwrap
import requests
from html import escape, unescape
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, CallbackQuery,
                           KeyboardButton, ReplyKeyboardMarkup,
                           ReplyKeyboardRemove, ErrorEvent, ForceReply, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Message,
                           ReactionTypeEmoji, WebAppInfo)
from backend import config, sheets
from backend.logic import pick_sign

bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(link_preview_is_disabled=True))
dp, router = Dispatcher(), Router()
dp.include_router(router)
admin = F.from_user.id.in_(config.ADMIN_IDS)
phones, albums = {}, {}
starts = {}  # chat -> oxirgi /start va unga javob (xotirada)
PAID = "To'landi"
HINT = "Savolingiz bo'lsa, shu chatga yozing."
OPEN = (sheets.NEW, sheets.OK, sheets.ROAD)
MAP_LINK = re.compile(r"https?://(?:maps\.app\.goo\.gl|goo\.gl/maps|(?:www\.)?google\.[a-z.]+/maps|maps\.google\.[a-z.]+|yandex\.[a-z.]+/maps|maps\.yandex\.[a-z.]+)\S*")
NOPAY = ("<blockquote>⚠️ To'lovingiz hozircha bizga kelib tushmadi. Iltimos, tekshirib ko'ring "
         "va chekni shu chatga qayta yuboring. Rahmat!</blockquote>")

def web(text, query=""):
    return [Btn(text=text, web_app=WebAppInfo(url=config.WEBAPP_URL + "/" + query))]

def money(v):
    return f"{sheets.num(v):,.0f}".replace(",", " ")

def items_text(o, stock=None, link="", held=False):
    items, blocks, size = json.loads(o["items_json"]), [], 0
    for n, i in enumerate(items, 1):
        block = (f"<b>{n}. {escape(str(i['name']))}</b>\n\u2003\u2003{i['qty']:g} {escape(str(i['unit']))} × "
                 f"{money(i['price'])} = {money(i['sum'])}"
                 + stock_note(i, stock, link, held)
                 + ("\n\u2003\u2003Oldindan buyurtma" if i.get("preorder") else ""))
        size += len(block)
        if size > 2500:
            blocks.append(f"… va yana {len(items) - n + 1} ta tovar (to'liq ro'yxat mini appda)")
            break
        blocks.append(block)
    return f"<blockquote>{(chr(10) * 2).join(blocks)}</blockquote>"

def stock_note(item, stock, link, held):
    """Faqat admin kartasida: shu qatorning yonida ombordagi qoldiq (havola bo'lgani uchun ko'k)."""
    free = (stock or {}).get(str(item.get("id")))
    if free is None: return ""
    # band qilingan zakazda hisob ko'rinadi: 49 − 1 = 48
    # omborda yo'q tovar ayirilmaydi: 0 bo'lsa 0 bo'lib turaveradi
    before, free = max(0, free + item['qty']) if held else 0, max(0, free)
    math = f"{before:g} − {before - free:g} = " if before else ""
    text = f"Omborda: {math}{free:g} {escape(str(item['unit']))}"
    return " · " + (f'<a href="{escape(link)}">{text}</a>' if link else text)

def pick_url(oid):
    """"Zakaz" yig'ish sahifasi. MINIAPP_LINK bo'lsa Telegram ichida, bo'lmasa oddiy sahifa."""
    key = f"{oid}_{pick_sign(str(oid))}"
    link = config.env("MINIAPP_LINK", "").strip()
    return f"{link}?startapp={key}" if link else f"{config.WEBAPP_URL}/yig.html?k={key}"

async def stock_info(o):
    try: o["ombor"] = await asyncio.to_thread(sheets.free_stock)
    except Exception: logging.exception("Qoldiq olinmadi")  # qoldiqsiz bo'lsa ham karta ketadi

def fits(text):
    """Rasm ostiga 1024 belgidan ko'p yozib bo'lmaydi."""
    return len(unescape(re.sub("<[^>]+>", "", text))) <= 1000

def is_taxi(o):
    return o.get("yetkazish") == "Yetkaziladi"

TAXI = {"Yuborildi": "mijoz javobi kutilmoqda", "Rozi": "mijoz rozi", "Qimmat": "mijoz: qimmat",
        "Rad etdi": "mijoz rad etdi, sababini yozadi"}

def box(address):
    """Nusxalanadigan quti: uzun manzil so'z bo'yicha 2-3 qatorga bo'linadi."""
    return f"<pre>{escape(textwrap.fill(str(address), 36))}</pre>"

def exact(o):
    """Manzilda ko'cha va uy raqami bormi?"""
    return bool(re.search(r"\s\d+[A-Za-zА-Яа-я]?(?:/\d+[A-Za-zА-Яа-я]?)?$", str(o.get("xarita_manzil") or "").split(",")[0]))

def taxi_state(o):
    if o["holat"] != sheets.OK: return ""  # yo'lda va yakunda ortiqcha izoh yo'q
    return f", {TAXI.get(o.get('taksi_holat'), '')}"

def yandex_delivery(o):
    """Yandex Go'ni yetkazish bo'limida, manzil nuqtasi tayyor holda ochadi."""
    point = coords(str(o.get("lokatsiya", "")))
    if not point: return []
    url = ("https://3.redirect.appmetrica.yandex.com/route?vertical=delivery"
           f"&end-lat={point[0]}&end-lon={point[1]}&appmetrica_tracking_id=1178268795219780156")
    return [[Btn(text="🚕 Yandex Dostavka", url=url)]]

def map_links(link):
    point = coords(link)
    if not point: return f"🗺 <a href=\"{escape(link)}\">Xaritada ko'rish</a>"
    lat, lon = point
    yandex = f"https://yandex.uz/maps/?whatshere%5Bpoint%5D={lon}%2C{lat}&whatshere%5Bzoom%5D=18&ll={lon}%2C{lat}&z=18"
    return f"🗺 <a href=\"{escape(yandex)}\">Xaritada ko'rish</a>"

def address_lines(o):
    full, note = str(o.get("xarita_manzil") or ""), str(o.get("manzil") or "")
    lines = [box(full)] if full else []
    if o.get("lokatsiya"): lines.append(map_links(str(o["lokatsiya"])))
    if note and note != full: lines.append(f"Mo'ljal: {escape(note)}" if full else f"📍 {escape(note)}")
    return "\n".join(lines)

def taxi_lines(o):
    text = ""
    if o.get("kuzatuv"): text += f"\n🔗 <a href=\"{escape(str(o['kuzatuv']))}\">Kuzatuv havolasi yuborilgan</a>"
    if o.get("sorov") == "manzil": text += "\n\n⏳ <b>Mijozdan aniq manzil so'raldi, javob kutilmoqda</b>"
    return text

def title(o):
    """Sarlavha hozir nima bo'layotganini aytadi."""
    if o["holat"] == sheets.OK:
        return {PAID: "TO'LOV QABUL QILINDI", "Chek yuborildi": "CHEKNI TEKSHIRING"}.get(o.get("tolov"), "TO'LOV KUTILMOQDA")
    return {sheets.NEW: "YANGI BUYURTMA", sheets.ROAD: "YO'LDA", sheets.DONE: "✅ YAKUNLANDI",
            sheets.CANCEL: "BEKOR QILINDI"}[o["holat"]]

def order_text(o, note=""):
    """Adminning bitta kartasi."""
    e = lambda k: escape(str(o.get(k, "")))
    user = f", @{e('username')}" if o.get("username") else ""
    tail = taxi_lines(o)
    stock = None if o["holat"] in (sheets.DONE, sheets.CANCEL) else o.get("ombor")
    where = ("🚕 Taksida yuborish" + (f": <b>{money(o['taksi'])} so'm</b>{taxi_state(o)}" if o.get("taksi") else "")
             + "\n" + address_lines(o)) if is_taxi(o) else "📞 O'zi olib ketadi"
    return ((f"{note}\n\n" if note else "") + f"<b>{title(o)}</b> · <code>{e('raqam')}</code>\n\n"
            f"<b>{e('mijoz')}</b>{user}\n📞 {e('telefon')}\n{items_text(o, stock, pick_url(o['raqam']), o['holat'] in (sheets.OK, sheets.ROAD))}\n<b>JAMI: {money(o['jami'])} so'm</b>\n\n"
            f"{where}{tail}")

def client_text(o, note=""):
    """Mijozning bitta kartasi: holatga qarab o'zgaradi."""
    state, delivery = o["holat"], o.get("yetkazish") == "Yetkaziladi"
    title = {sheets.NEW: "Buyurtmangiz qabul qilindi ✅", sheets.OK: "Buyurtmangiz tasdiqlandi ✅", sheets.ROAD: "Buyurtmangiz yo'lda 🚕",
             sheets.DONE: "Buyurtma yakunlandi ✅", sheets.CANCEL: "Buyurtma bekor qilindi ❌"}[state]
    parts = [f"<b>{title}</b>\n<code>{o['raqam']}</code>", items_text(o),
             f"<b>Jami: {money(o['jami'])} so'm</b>"]
    place = o.get("xarita_manzil") or o.get("manzil")
    if delivery and state not in (sheets.DONE, sheets.CANCEL):
        parts[-1] += f"\n🚕 Taksida yuboramiz\n{box(place)}"
    if state == sheets.NEW: parts.append("⏳ Buyurtmangizni ko'rib chiqyapmiz.")
    if state == sheets.OK and not delivery and o.get("tolov") in ("Chek yuborildi", PAID):
        parts.append("📞 Telefon orqali bog'lanamiz.")
    taxi, answer = money(o.get("taksi", 0)), o.get("taksi_holat", "")
    if state == sheets.OK:
        if o.get("tolov") != PAID:
            if o.get("tolov") == "Chek yuborildi":
                parts.append("🧾 Chekingiz qabul qilindi.")
            elif number := config.env("CARD_NUMBER", ""):
                parts.append(f"➖➖➖➖➖➖➖➖\n💳 <b>TO'LOV UCHUN KARTA</b>\n"
                             f"<code>{escape(re.sub(r'\s', '', number))}</code>\n"
                             f"👤 <b>{escape(config.env('CARD_OWNER', '').upper())}</b>\n"
                             f"💰 <b>{money(o['jami'])} SO'M</b>\n➖➖➖➖➖➖➖➖")
                parts.append("<blockquote>🧾 <b>TO'LOVDAN SO'NG CHEKNI SHU CHATGA YUBORING</b></blockquote>")
            else:
                parts.append("To'lov uchun karta raqamini operator yuboradi.")
            if delivery: parts.append("To'lov tasdiqlangach, taksi narxini yuboramiz. Taksi haqini haydovchiga o'zingiz to'laysiz.")
        elif delivery:
            parts.append({"Yuborildi": f"🚕 Taksi taxminan <b>{taxi} so'm</b>, haydovchiga o'zingiz to'laysiz. Chaqiraylikmi?",
                          "Rozi": f"🚕 Taksi: <b>{taxi} so'm</b>. Chaqiryapmiz.",
                          "Qimmat": "Taksi narxini qayta ko'rib chiqamiz.",
                          "Rad etdi": "Sababini shu chatga yozing."}.get(answer, "Taksi narxini hisoblab yuboramiz."))
        else:
            parts.append("🧾 Chekingiz qabul qilindi.")
    if o.get("sorov") == "manzil" and state in (sheets.NEW, sheets.OK):
        ask = ("<blockquote>📍 <b>MANZILINGIZNI ANIQLAB BERING</b>\n"
               "Pastdagi tugma bilan yoki 📎 → Location orqali joyni yuboring. Mo'ljalni ham yozing.</blockquote>")
    if state == sheets.ROAD: parts.append("Buyurtma qo'lingizga yetgach, pastdagi tugmani bosing.")
    if state == sheets.DONE: parts.append("Xaridingiz uchun rahmat!")
    if note: parts.append(note)
    parts.append(f"<i>{HINT}</i>")
    if o.get("sorov") == "manzil" and state in (sheets.NEW, sheets.OK): parts.append(ask)
    return "\n\n".join(parts)

def client_cancel(oid, sure=False):
    row = ([Btn(text="Ha, bekor qilaman", callback_data=f"cy:{oid}"), Btn(text="Yo'q", callback_data=f"cn:{oid}")]
           if sure else [Btn(text="❌ Buyurtmani bekor qilish", callback_data=f"cx:{oid}")])
    return Kb(inline_keyboard=[row])

def client_got(oid, sure=False):
    row = ([Btn(text="Ha, oldim", callback_data=f"gy:{oid}"), Btn(text="Yo'q", callback_data=f"gn:{oid}")]
           if sure else [Btn(text="✅ Buyurtmani oldim", callback_data=f"gy:{oid}")])
    return Kb(inline_keyboard=[row])

BACK = ("Qimmat", "Rad etdi", "O'zi")  # shu javoblardan orqaga qaytsa bo'ladi

def client_offer(oid):
    return Kb(inline_keyboard=[[Btn(text="✅ Roziman", callback_data=f"ty:{oid}"), Btn(text="Yo'q", callback_data=f"tn:{oid}")]])

def client_reasons(oid):
    rows = [[Btn(text=t, callback_data=f"tr:{oid}:{k}")] for k, t in
            (("q", "Narx qimmat"), ("o", "O'zim olib ketaman"), ("b", "Boshqa sabab"))]
    return Kb(inline_keyboard=rows + [[Btn(text="↩️ Orqaga", callback_data=f"tk:{oid}")]])

def client_buttons(o):
    if o["holat"] == sheets.ROAD and o.get("kuzatuv"):
        return Kb(inline_keyboard=[[Btn(text="🚕 Taksini kuzatish", url=str(o["kuzatuv"]))],
                                   *client_got(o["raqam"]).inline_keyboard])
    answer = o.get("taksi_holat")
    if o["holat"] == sheets.OK and is_taxi(o) and answer == "Yuborildi": return client_offer(o["raqam"])
    if o["holat"] == sheets.OK and answer in BACK:
        return Kb(inline_keyboard=[[Btn(text="↩️ Orqaga", callback_data=f"tb:{o['raqam']}")]])
    if o["holat"] == sheets.NEW and o.get("tolov") != "Chek yuborildi": return client_cancel(o["raqam"])
    if o["holat"] == sheets.ROAD: return client_got(o["raqam"])

def payment_row(oid):
    return [Btn(text="💵 To'lov keldi", callback_data=f"paid:{oid}"),
            Btn(text="⚠️ To'lov tushmadi", callback_data=f"nopay:{oid}")]

def buttons(o):
    kb = action_buttons(o)
    if kb and o["holat"] in (sheets.NEW, sheets.OK):
        return Kb(inline_keyboard=[[Btn(text="📂 Zakaz" if o.get("korildi") else "🧾 Zakaz", url=pick_url(o["raqam"]))], *kb.inline_keyboard])
    return kb

async def mark_seen(oid):
    """Admin "Zakaz"ni birinchi ochganda tugmadagi belgi 📂 ga almashadi."""
    o = await find_order(oid)
    if not o or o.get("korildi") or o["holat"] not in (sheets.NEW, sheets.OK): return
    await asyncio.to_thread(sheets.update, oid, {"korildi": 1})
    o["korildi"] = 1
    if not o.get("admin_msg") or not o.get("admin_chat"): return
    try:
        await bot.edit_message_reply_markup(chat_id=int(sheets.num(o["admin_chat"])),
                                            message_id=int(sheets.num(o["admin_msg"])), reply_markup=buttons(o))
    except Exception:
        logging.exception("Zakaz tugmasi yangilanmadi: %s", oid)

def action_buttons(o):
    oid, state = o["raqam"], o["holat"]
    cancel = Btn(text="❌ Rad etish", callback_data=f"no:{oid}")
    give = Btn(text="📦 Berildi", callback_data=f"give:{oid}")
    if state == sheets.NEW:
        return Kb(inline_keyboard=[[Btn(text="✅ Tasdiqlash", callback_data=f"ok:{oid}"), cancel]])
    if state == sheets.ROAD:
        done = [Btn(text="✅ Yetib bordi, yopish", callback_data=f"done:{oid}")]
        if o.get("kuzatuv"): return Kb(inline_keyboard=[done])
        return Kb(inline_keyboard=[[Btn(text="🔗 Kuzatuv havolasini yuborish", callback_data=f"link:{oid}")], done])
    if state != sheets.OK: return None
    taxi = is_taxi(o)
    give = (Btn(text="🚕 Taksiga berdim", callback_data=f"send:{oid}") if taxi
            else Btn(text="🤝 Topshirdim", callback_data=f"give:{oid}"))
    address = (Btn(text="⏳ Manzil kutilmoqda", callback_data=f"wait:{oid}") if o.get("sorov") == "manzil"
               else Btn(text="📍 Manzilni aniqlashtirish", callback_data=f"addr:{oid}"))
    if o.get("tolov") == PAID:  # to'langan zakazda Bekor yo'q
        undo = Btn(text="↩️ Orqaga", callback_data=f"undo:{oid}")
        if not taxi:
            digits = re.sub(r"\D", "", str(o.get("telefon", "")))
            call = Btn(text="📞 Mijozga qo'ng'iroq", url=f"{config.WEBAPP_URL}/call?p={digits}")
            return Kb(inline_keyboard=[[call], [give, undo]])
        answer = o.get("taksi_holat")
        if answer == "Rozi": first = [give, undo]
        elif answer == "Yuborildi": first = [undo]  # mijoz javobi kutilmoqda
        else: first = [Btn(text="🚕 Taksi narxi", callback_data=f"price:{oid}"), undo]
        return Kb(inline_keyboard=yandex_delivery(o) + [first] + ([] if o.get("sorov") == "ok" or exact(o) else [[address]]))
    refuse = [Btn(text="❌ Rad etish", callback_data=f"rx:{oid}")]  # avval "Ha / Yo'q" so'raydi
    if not taxi:
        rows = [payment_row(oid), refuse]
    else:
        rows = [payment_row(oid)] + ([] if o.get("sorov") == "ok" or exact(o) else [[address]])
        rows.append([Btn(text="↩️ Orqaga", callback_data=f"back:{oid}"), *refuse])
    return Kb(inline_keyboard=rows)

async def drop(chat, msg_id):
    """Eski kartani o'chiradi (48 soatdan eskisi o'chmasa, tugmalari olinadi)."""
    if not msg_id: return
    try: await bot.delete_message(chat, int(sheets.num(msg_id)))
    except Exception:
        try: await bot.edit_message_reply_markup(chat_id=chat, message_id=int(sheets.num(msg_id)), reply_markup=None)
        except Exception: pass

async def show_client(o, note=""):
    """Chek bo'lsa, chek rasmi va ma'lumot mijozda ham bitta xabarda."""
    await fill(o)
    text = client_text(o, note)
    kind, _, file_id = str(o.get("chek", "")).partition(":")
    kb = client_buttons(o)
    if not kb and o.get("sorov") == "manzil" and o["holat"] == sheets.OK:
        kb = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="📍 Turgan joyimni yuborish", request_location=True)]],
                                 resize_keyboard=True, one_time_keyboard=True)
    if not kb and o.get("sorov") == "ok": kb = ReplyKeyboardRemove()  # lokatsiya tugmasini yopadi
    kw = {"parse_mode": "HTML", "reply_markup": kb}
    try:
        if file_id and fits(text):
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

topic_lock = asyncio.Lock()  # bitta mijozga ikkita mavzu ochilmasin

async def topic(uid, name=""):
    """Mijozning guruhdagi mavzusi. Yo'q bo'lsa ochadi."""
    async with topic_lock:
        t = await asyncio.to_thread(sheets.get_topic, uid)
        if t and t["thread_id"] and str(t["chat_id"]) == str(config.ADMIN_CHAT_ID):
            return int(t["thread_id"])
        name = (name or f"Mijoz {uid}")[:128]
        new = await bot.create_forum_topic(config.ADMIN_CHAT_ID, name=name)
        await asyncio.to_thread(sheets.save_topic, uid, {"mijoz": name, "chat_id": config.ADMIN_CHAT_ID,
                                "thread_id": new.message_thread_id, "kutish": "", "savol_msg": ""})
        return new.message_thread_id

async def to_topic(uid, name, send):
    """send(thread_id) ni mijoz mavzusida bajaradi. Mavzu o'chirilgan bo'lsa, qayta ochadi."""
    try:
        return await send(await topic(uid, name))
    except TelegramBadRequest as e:
        if "thread not found" not in e.message.lower(): raise
        await asyncio.to_thread(sheets.save_topic, uid, {"thread_id": ""})
        return await send(await topic(uid, name))

def topic_name(o):
    return f"{o.get('mijoz') or 'Mijoz'} · {o.get('telefon', '')}"

async def show_admin(o, note=""):
    """Admin kartasi mijoz mavzusida. Chek bo'lsa, chek rasmi va ma'lumot bitta xabarda."""
    await fill(o)
    await stock_info(o)
    text, kb = order_text(o, note), buttons(o)
    kind, _, file_id = str(o.get("chek", "")).partition(":")
    chat = config.ADMIN_CHAT_ID
    send = bot.send_document if kind == "d" else bot.send_photo
    same = str(o.get("admin_chat", "")) == str(chat)  # eski chatdagi xabar raqami bilan o'chirib yubormaslik uchun
    values = {"admin_xabar": 1, "admin_chat": chat}

    async def card(thread):
        kw = {"parse_mode": "HTML", "reply_markup": kb, "message_thread_id": thread}
        if file_id and fits(text):
            return await send(chat, file_id, caption=text, **kw)
        if file_id:  # uzun buyurtma: chek alohida, eskisi o'chadi
            photo_msg = await send(chat, file_id, caption=str(o["raqam"]), message_thread_id=thread)
            if same: await drop(chat, o.get("admin_chek_msg"))
            values["admin_chek_msg"] = o["admin_chek_msg"] = photo_msg.message_id
        return await bot.send_message(chat, text, **kw)

    msg = await to_topic(o["user_id"], topic_name(o), card)
    if same: await drop(chat, o.get("admin_msg"))
    values["admin_msg"] = o["admin_msg"] = msg.message_id
    o["admin_chat"] = chat
    await asyncio.to_thread(sheets.update, str(o["raqam"]), values)

notify_lock = asyncio.Lock()  # bitta zakaz ikki marta ketmasligi uchun

async def notify_pending():
    async with notify_lock:
        for o in await asyncio.to_thread(sheets.orders):
            if o["holat"] == sheets.NEW and not o["admin_xabar"]:
                try:
                    await show_admin(o)
                    await show_client(o)
                except Exception:
                    logging.exception("Zakaz yuborilmadi: %s", o["raqam"])

@router.message(CommandStart(), F.chat.type == "private")
async def start(m: Message):
      old = starts.pop(m.chat.id, ())
      rows = [web("🛍 Katalog"), web("📋 Buyurtmalarim", "?view=orders")]
      if m.from_user.id in config.ADMIN_IDS:  # jadval tugmasi faqat adminda
          rows.append([Btn(text="📊 Jadvalni ochish", url=f"https://docs.google.com/spreadsheets/d/{config.SHEET_ID}")])
      sent = await m.answer("<b>METROX PROFILE</b>\n"
                   "Profil va mahkamlash vositalari, tayanch oyoqchalar, yashirin petlyalar\n\n"
                   "Assalomu alaykum! Xush kelibsiz\n"
                   "Buyurtma berish uchun:\n"
                   "1. <b>Katalog</b>dan kerakli tovarni tanlang\n"
                   "2. Manzil va telefon raqamingizni kiriting\n"
                   "3. Buyurtma holati shu chatda ko'rinadi\n\n"
                   "<i>Savolingiz bo'lsa, shu chatga yozishingiz mumkin.</i>", parse_mode="HTML",
                   reply_markup=Kb(inline_keyboard=rows))
      starts[m.chat.id] = (m.message_id, sent.message_id)
      for msg_id in old:  # oldingi /start va javobi o'chadi
          await drop(m.chat.id, msg_id)

@router.message(F.contact, F.chat.type == "private")
async def contact(m: Message):
    if m.contact.user_id == m.from_user.id:
        phones[m.from_user.id] = "+" + m.contact.phone_number.lstrip("+")
        try: await m.delete()  # raqam olindi, chatda qolmasin
        except Exception: pass

PRICE_ASK = "💰 Taksi narxi"
LINK_ASK = "🔗 Taksi havolasi"

def coords(link):
    exact = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", link)  # Google'dagi joyning aniq nuqtasi
    if exact: return float(exact[1]), float(exact[2])
    found = re.search(r"(?:q=|@|ll=)(-?\d+\.\d+)(?:,|%2C)(-?\d+\.\d+)", link)
    if not found: return None
    a, b = float(found[1]), float(found[2])
    return (b, a) if "yandex" in link else (a, b)

YANDEX_GEOCODER = config.env("YANDEX_GEOCODER_KEY", "e25c40d8-a82b-4bf5-8a86-d440a4515d00")

def yandex_street(lat, lon):
    r = requests.get("https://geocode-maps.yandex.ru/v1/", timeout=8, headers={"Referer": config.WEBAPP_URL},
                     params={"apikey": YANDEX_GEOCODER, "geocode": f"{lon},{lat}", "format": "json", "lang": "uz_UZ", "results": 1})
    a = r.json()["response"]["GeoObjectCollection"]["featureMember"][0]["GeoObject"]["metaDataProperty"]["GeocoderMetaData"]["Address"]
    part = {c["kind"]: c["name"] for c in a["Components"]}
    road = " ".join(x for x in (part.get("street") or part.get("district"), part.get("house")) if x)
    return ", ".join(x for x in (road, a.get("postal_code"), part.get("locality")) if x) if road else a["formatted"]

addresses = {}  # nuqta -> manzil matni. Faqat xotirada, jadvalga yozilmaydi.

async def fill(o):
    """Kartada ko'rsatish uchun manzil matnini nuqtadan oladi."""
    point = coords(str(o.get("lokatsiya", "")))
    if point:
        if point not in addresses:
            if len(addresses) > 500: addresses.clear()
            addresses[point] = await asyncio.to_thread(street, *point)
        o["xarita_manzil"] = addresses[point]

def street(lat, lon):
    """Koordinatadan manzil matni: avval Yandex, ishlamasa OpenStreetMap."""
    if YANDEX_GEOCODER:
        try: return yandex_street(lat, lon)
        except Exception: logging.warning("Yandex geokoder ishlamadi", exc_info=True)
    try:
        r = requests.get("https://nominatim.openstreetmap.org/reverse", timeout=8,
                         params={"format": "jsonv2", "lat": lat, "lon": lon, "accept-language": "uz"},
                         headers={"User-Agent": "metrox-profile-bot"})
        data = r.json()
        a = data.get("address", {})
        road = f"{a.get('road', '')} {a.get('house_number', '')}".strip() or a.get("neighbourhood", "")
        city = a.get("city") or a.get("town") or a.get("county", "")
        parts = [road, a.get("postcode"), city]
        return ", ".join(p for p in parts if p) if road else data.get("display_name") or f"{lat}, {lon}"
    except Exception:
        return f"{lat}, {lon}"

async def clear_wait(uid):
    """Narx/havola kutishni yopadi va savol xabarini o'chiradi."""
    t = await asyncio.to_thread(sheets.get_topic, uid)
    if t and t["kutish"]:
        await drop(config.ADMIN_CHAT_ID, t["savol_msg"])
        await asyncio.to_thread(sheets.save_topic, uid, {"kutish": "", "savol_msg": ""})

def can_wait(kind, o):
    if kind == "price": return o["holat"] == sheets.OK and is_taxi(o) and o.get("tolov") == PAID
    return o["holat"] == sheets.ROAD

async def find_order(oid):
    return next((o for o in await asyncio.to_thread(sheets.orders) if str(o["raqam"]) == oid), None)

async def ask(o, kind):
    """Mavzudagi keyingi xabar narx yoki havola deb olinadi."""
    uid, oid = o["user_id"], str(o["raqam"])
    await clear_wait(uid)
    question = (f"{PRICE_ASK}: {oid}\nSummani yozing, masalan: 45000" if kind == "price"
                else f"{LINK_ASK}: {oid}\nHavolani yuboring.")
    cancel = Kb(inline_keyboard=[[Btn(text="✖️ Bekor", callback_data=f"wx:{uid}")]])
    msg = await to_topic(uid, topic_name(o), lambda thread: bot.send_message(
        config.ADMIN_CHAT_ID, question, reply_markup=cancel, message_thread_id=thread))
    await asyncio.to_thread(sheets.save_topic, uid, {"kutish": f"{kind}:{oid}", "savol_msg": msg.message_id})

@router.callback_query(F.data.startswith("wx:"))
async def cancel_wait(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    await clear_wait(c.data.split(":", 1)[1])
    await c.answer("Bekor qilindi")

@router.callback_query(F.data.regexp(r"^(price|addr|link):"))
async def taxi_tools(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, oid = c.data.split(":", 1)
    if action in ("price", "link"):
        o = await find_order(oid)
        if not o or not can_wait(action, o): return await c.answer("Bu tugma eskirgan.", show_alert=True)
        await c.answer()
        return await ask(o, action)
    order, err = await asyncio.to_thread(sheets.change, oid, (sheets.OK,), sheets.OK, c.from_user.id, {"sorov": "manzil"})
    if not order: return await c.answer(err, show_alert=True)
    await c.answer("Mijozdan so'raldi")
    await show_client(order)
    await show_admin(order)

@router.callback_query(F.data.startswith("wait:"))
async def waiting_address(c: CallbackQuery):
    await c.answer("Mijozdan manzil so'ralgan. Javobi kelganda karta yangilanadi.", show_alert=True)

@router.callback_query(F.data.regexp(r"^(ty|tn|tk|tb|tr):"))
async def taxi_answer(c: CallbackQuery):
    action, oid, *reason = c.data.split(":")
    if action == "tn":
        await c.answer()
        return await c.message.edit_reply_markup(reply_markup=client_reasons(oid))
    if action == "tk":
        await c.answer()
        return await c.message.edit_reply_markup(reply_markup=client_offer(oid))
    if action == "tb":
        def can_return(o):
            if str(o["user_id"]) != str(c.from_user.id) or o.get("taksi_holat") not in BACK: return "eski"
        order, err = await asyncio.to_thread(sheets.change, oid, (sheets.OK,), sheets.OK, "",
                                             {"yetkazish": "Yetkaziladi", "taksi_holat": "Yuborildi"}, can_return)
        if not order: return await c.answer("Endi qaytib bo'lmaydi. Shu chatga yozing.", show_alert=True)
        await c.answer()
        await show_client(order)
        return await show_admin(order, "↩️ <b>Mijoz orqaga qaytdi, taksi javobi kutilmoqda</b>")
    values, note = {"q": ({"taksi_holat": "Qimmat"}, "❗️ <b>Mijoz: taksi qimmat</b>"),
                    "o": ({"yetkazish": "O'zi oladi", "taksi_holat": "O'zi", "sorov": ""},
                          "📞 <b>Mijoz o'zi olib ketadi</b>"),
                    "b": ({"taksi_holat": "Rad etdi"}, "❗️ <b>Mijoz taksini rad etdi</b>")}.get(
        reason[0] if reason else "", ({"taksi_holat": "Rozi"}, "✅ <b>Mijoz taksi narxiga rozi</b>"))
    def check(o):
        if str(o["user_id"]) != str(c.from_user.id) or o.get("taksi_holat") != "Yuborildi": return "eski"
    order, err = await asyncio.to_thread(sheets.change, oid, (sheets.OK,), sheets.OK, "", values, check)
    if not order: return await c.answer("Bu savol eskirgan.", show_alert=True)
    await c.answer("Qabul qilindi")
    await show_client(order)
    await show_admin(order, note)

@router.message(F.photo, admin, F.chat.type == "private")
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

@router.message(Command("id"), admin)
async def chat_id(m: Message):
    await m.answer(f"Chat ID: {m.chat.id}")

@router.message(Command("zakazlar"), admin, (F.chat.type == "private") | (F.chat.id == config.ADMIN_CHAT_ID))
async def open_orders(m: Message):
    found = [o for o in await asyncio.to_thread(sheets.orders) if o["holat"] in OPEN]
    if not found: return await m.answer("✨ Ochiq buyurtma yo'q")
    new = sum(o["holat"] == sheets.NEW for o in found)
    await m.answer(f"📋 Ochiq buyurtmalar: {len(found)}\n🟡 Yangi: {new}   🔵 Jarayonda: {len(found) - new}"
                   + ("\n\nOxirgi 10 tasi:" if len(found) > 10 else ""))
    for o in found[-10:]:
        await show_admin(o)

@router.message(Command("ochir"), admin, F.chat.type == "private")
async def clear_photos(m: Message, command: CommandObject):
    pid = (command.args or "").strip()
    if not pid.isdigit(): return await m.answer("Format: /ochir 14")
    ok = await asyncio.to_thread(sheets.set_product, pid, "photo_file_id", "")
    if ok: await asyncio.to_thread(sheets.set_product, pid, "photo_url", "")
    await m.answer("🗑 Rasmlar o'chirildi" if ok else "Bunday id topilmadi")

STOCK_ASK = "➕ Stock"

def product_card(p, free=None):
    on = sheets.is_pre(p)
    text = (f"<b>{escape(str(p['name_short']))}</b>\nStock: {sheets.num(p.get('stock')):g}\nQoldiq: {sheets.left(p) if free is None else max(0, free):g} {escape(str(p['unit']))}\n"
            f"Sotildi: {sheets.num(p.get('sotildi')):g}\nPreorder: {'yoqilgan' if on else 'o‘chiq'}")
    return text, Kb(inline_keyboard=[
        [Btn(text=STOCK_ASK, callback_data=f"ts:{p['id']}"),
         Btn(text="Preorderni o'chirish" if on else "Preorder yoqish", callback_data=f"tp:{p['id']}")],
        [Btn(text="↩️ Ro'yxat", callback_data="tv:")]])

async def product_list():
    items = await asyncio.to_thread(sheets.products, True)
    return Kb(inline_keyboard=[[Btn(text=("[preorder] " if sheets.is_pre(p) else "") + str(p["name_short"])[:60],
                                    callback_data=f"tv:{p['id']}")] for p in items if p["name_short"]])

async def find_product(pid):
    return next((p for p in await asyncio.to_thread(sheets.products, True) if str(p["id"]) == pid), None)

@router.message(Command("tovar"), admin, F.chat.type == "private")
async def show_products(m: Message):
    await m.answer("Tovarni tanlang:", reply_markup=await product_list())

@router.callback_query(F.data.regexp(r"^(tv|ts|tp):"))
async def product_tools(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, pid = c.data.split(":", 1)
    await c.answer()
    if not pid: return await c.message.edit_text("Tovarni tanlang:", reply_markup=await product_list())
    p = await find_product(pid)
    if not p: return await c.message.edit_text("Tovar topilmadi. /tovar")
    if action == "ts":
        return await c.message.answer(f"{STOCK_ASK} [{pid}] {p['name_short']}\nNechta qo'shildi? (kamaytirish: -5)",
                                      reply_markup=ForceReply())
    if action == "tp":
        if p["status"] == "hidden": return await c.message.answer("Tovar yashirilgan (hidden).")
        value = "active" if sheets.is_pre(p) else "preorder"
        await asyncio.to_thread(sheets.set_product, pid, "status", value)
        sheets.dirty = True
        p = await find_product(pid)
    text, kb = product_card(p, (await asyncio.to_thread(sheets.free_stock)).get(pid))
    await c.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

@router.message(admin, F.chat.type == "private", F.text, F.reply_to_message.text.startswith(STOCK_ASK))
async def stock_answer(m: Message):
    pid = re.search(r"\[(\d+)\]", m.reply_to_message.text)[1]
    try: qty = float(m.text.replace(" ", "").replace(",", "."))
    except ValueError: qty = None
    if qty is None or not -1e6 < qty < 1e6:
        return await m.answer("Faqat son yozing. Qaytadan ➕ Stock tugmasini bosing.")
    p = await find_product(pid)
    if p and sheets.is_pre(p):
        return await m.answer("Avval preorderni o'chiring, keyin stock qo'shing.")
    total = await asyncio.to_thread(sheets.add_stock, pid, qty)
    if total is None: return await m.answer("Tovar topilmadi")
    text, kb = product_card(await find_product(pid), (await asyncio.to_thread(sheets.free_stock)).get(pid))
    await m.answer(text, reply_markup=kb, parse_mode="HTML")

@router.message(Command("mijoz"), admin, F.chat.type == "private")
async def history(m: Message, command: CommandObject):
    q = (command.args or "").strip().lower()
    if len(q) < 3: return await m.answer("Format: /mijoz 901234567 yoki /mijoz Ali")
    orders = await asyncio.to_thread(sheets.orders)
    digits = re.sub(r"\D", "", q) if not re.search(r"[^\d +()-]", q) else ""
    ids = {str(o["user_id"]) for o in orders
           if (digits and digits in re.sub(r"\D", "", str(o["telefon"])))
           or (not digits and q in f"{o['mijoz']} {o.get('username', '')}".lower())}
    if not ids: return await m.answer("Topilmadi")
    if len(ids) > 5: return await m.answer(f"{len(ids)} ta mijoz chiqdi. Telefon raqami bilan qidiring.")
    for uid in ids:
        mine = [o for o in orders if str(o["user_id"]) == uid]
        done = [o for o in mine if o["holat"] == sheets.DONE]
        text = (f"<b>{escape(str(mine[-1]['mijoz']))}</b> · {escape(str(mine[-1]['telefon']))}\n"
                f"Jami buyurtma: {len(mine)}, olgan: {len(done)} ta = <b>{money(sum(sheets.num(o['jami']) for o in done))} so'm</b>")
        for o in mine[::-1]:
            block = (f"\n\n<b>{o['raqam']}</b> · {str(o['sana'])[:16]} · {escape(str(o['holat']))}\n"
                     f"{escape(str(o['tovarlar'])[:1500])}\nSumma: {money(o['jami'])} so'm")
            if len(text) + len(block) > 3800:
                await m.answer(text, parse_mode="HTML")
                text = ""
            text += block
        await m.answer(text, parse_mode="HTML")

ACTIONS = {  # tugma: (qaysi holatdan, yangi holat)
    "ok": ((sheets.NEW,), sheets.OK), "back": ((sheets.OK,), sheets.NEW), "paid": ((sheets.OK,), sheets.OK),
    "nopay": ((sheets.OK,), sheets.OK), "undo": ((sheets.OK,), sheets.OK),
    "give": ((sheets.OK,), sheets.DONE), "no": (OPEN, sheets.CANCEL),
    "send": ((sheets.OK,), sheets.ROAD), "done": ((sheets.ROAD,), sheets.DONE),
}

def checker(action, extra):
    def check(o):
        paid, taxi = o.get("tolov") == PAID, is_taxi(o)
        if action == "ok" and o.get("tolov") == "Chek yuborildi": extra.pop("tolov", None)
        if action in ("paid", "nopay") and paid: return "To'lov allaqachon tasdiqlangan"
        if action == "back" and paid: return "To'lov tasdiqlangan, avval to'lov Orqaga qilinsin"
        if action == "no" and paid: return "To'lov tasdiqlangan. Bekor qilish uchun avval Orqaga bosing"
        if action == "undo" and not paid: return "To'lov tasdiqlanmagan"
        if action == "give" and not paid: return "Avval to'lovni tasdiqlang"
        if action == "give" and taxi: return "Taksi buyurtmasida \"Taksiga berdim\" tugmasini bosing"
        if action == "send" and (not taxi or not paid or o.get("taksi_holat") != "Rozi"): return "Avval to'lov va taksi narxi tasdiqlansin"
    return check

@router.callback_query(F.data.regexp(r"^(ok|back|paid|nopay|undo|give|no|send|done):"))
async def decide(c: CallbackQuery):
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, oid = c.data.split(":", 1)
    allowed, status = ACTIONS[action]
    extra = {"ok": {"tolov": "Kutilmoqda"}, "paid": {"tolov": PAID}, "give": {"tolov": PAID},
             "nopay": {"tolov": "Kutilmoqda"}, "undo": {"tolov": "Chek yuborildi"}}.get(action)
    await c.answer("Bajarilmoqda...")
    try: order, err = await asyncio.to_thread(sheets.change, oid, allowed, status, c.from_user.id, extra, checker(action, extra))
    except Exception:
        await c.message.reply("⚠️ Sheets xatosi. Tugmani qayta bosing.")
        raise
    if not order: return await c.message.reply(f"⚠️ {err.replace('Allaqachon:', 'Buyurtma holati:')}")
    await clear_wait(order["user_id"])  # boshqa tugma bosildi: narx/havola kutilmaydi
    note = ""
    if action == "nopay":
        note = ("<blockquote>✅ Mijozga to'lov tushmagani haqida xabar yetkazildi</blockquote>"
                if await show_client(order, NOPAY) else
                "<blockquote>⚠️ Mijozga xabar yetkazilmadi</blockquote>")
    await fill(order)
    await stock_info(order)
    edit = c.message.edit_text if c.message.text else c.message.edit_caption
    try: await edit(**{"text" if c.message.text else "caption": order_text(order, note)},
                    reply_markup=buttons(order), parse_mode="HTML")
    except Exception:
        logging.exception("Karta yangilanmadi: %s", oid)
        await show_admin(order, note)
    if action not in ("paid", "undo", "nopay"):
        if not await show_client(order):
            await c.message.reply("⚠️ Mijozga xabar bormadi.")

@router.callback_query(F.data.regexp(r"^(rx|rn):"))
async def refuse_confirm(c: CallbackQuery):
    """Tasdiqlangan zakazni rad etishdan oldin bir marta so'raydi."""
    if c.from_user.id not in config.ADMIN_IDS: return await c.answer("Ruxsat yo'q", show_alert=True)
    action, oid = c.data.split(":", 1)
    if action == "rx":
        await c.answer()
        return await c.message.edit_reply_markup(reply_markup=Kb(inline_keyboard=[[
            Btn(text="Ha, rad etaman", callback_data=f"no:{oid}"), Btn(text="Yo'q", callback_data=f"rn:{oid}")]]))
    o = await find_order(oid)
    await c.answer()
    if o:
        await fill(o)
        await c.message.edit_reply_markup(reply_markup=buttons(o))

@router.callback_query(F.data.regexp(r"^(cx|cy|cn):"))
async def client_decide(c: CallbackQuery):
    action, oid = c.data.split(":", 1)
    if action != "cy":
        await c.answer()
        return await c.message.edit_reply_markup(reply_markup=client_cancel(oid, sure=action == "cx"))
    mine = lambda o: None if str(o["user_id"]) == str(c.from_user.id) and o.get("tolov") != "Chek yuborildi" else "Buyurtma topilmadi"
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
    await show_admin(order)

@dp.startup()
async def set_menu():
    start_cmd = BotCommand(command="start", description="Katalogni ochish")
    menu = [start_cmd, BotCommand(command="zakazlar", description="Ochiq buyurtmalar"),
            BotCommand(command="ochir", description="Tovar rasmlarini o'chirish: /ochir 14")]
    orders_cmd = menu[1]
    menu += [BotCommand(command="tovar", description="Stock va preorder"),
             BotCommand(command="mijoz", description="Mijoz tarixi: /mijoz telefon")]
    try:
        await bot.delete_my_commands(scope=BotCommandScopeAllPrivateChats())
        await bot.set_my_commands([start_cmd])
        await bot.set_my_commands([orders_cmd], scope=BotCommandScopeChat(chat_id=config.ADMIN_CHAT_ID))
    except Exception:
        logging.exception("Menyu yangilanmadi")
    for uid in config.ADMIN_IDS:
        try: await bot.set_my_commands(menu, scope=BotCommandScopeChat(chat_id=uid))
        except Exception: logging.warning("Admin menyusi yangilanmadi: %s", uid)

@router.message(admin, F.chat.type == "private", F.text, ~F.text.startswith("/"))
async def admin_hint(m: Message):
    await m.answer("Bu xabar mijozga bormadi. Guruhdagi mijoz mavzusiga yozing. Ochiq buyurtmalar: /zakazlar")

@dp.errors()
async def on_error(event: ErrorEvent):
    logging.error("Bot xatosi", exc_info=event.exception)
    text = "⚠️ Xatolik yuz berdi. Birozdan keyin qayta urinib ko'ring."
    try:
        if event.update.callback_query: await event.update.callback_query.answer(text, show_alert=True)
        elif event.update.message: await event.update.message.answer(text)
    except Exception: pass
    return True

# Mavzuga yozilgan hamma narsa mijozga boradi (buyruqlardan tashqari)
SENDABLE = {"text", "photo", "document", "voice", "video", "video_note", "audio", "animation", "sticker",
            "location", "venue", "contact"}  # "mavzu ochildi" kabi xizmat xabarlari kirmaydi

async def take_answer(m: Message, t):
    """Kutilayotgan narx yoki havola. Noto'g'ri xabar mijozga yuborilmaydi."""
    uid, (kind, oid) = t["user_id"], t["kutish"].split(":", 1)
    o = await find_order(oid)
    if not o or not can_wait(kind, o):
        await clear_wait(uid)
        return await m.reply("⚠️ So'rov eskirgan, bu xabar mijozga yuborilmadi. Kerak bo'lsa qayta yozing.")
    text = (m.text or "").strip()
    if kind == "price":
        found = re.fullmatch(r"(\d[\d .,]*?)\s*(?:so['ʻ’‘]?m)?", text, re.I)
        value = int(re.sub(r"\D", "", found[1])) if found else 0
        if not 1000 <= value <= 5_000_000:
            return await m.reply("Faqat summani yozing, masalan: 45000. Bu xabar mijozga yuborilmadi.")
        status, values = sheets.OK, {"taksi": value, "taksi_holat": "Yuborildi"}
    else:
        found = re.search(r"https?://\S+", text)
        if not found: return await m.reply("https:// bilan boshlanadigan havolani yuboring. Bu xabar mijozga yuborilmadi.")
        status, values = sheets.ROAD, {"kuzatuv": found[0]}
    order, err = await asyncio.to_thread(sheets.change, oid, (status,), status, m.from_user.id, values)
    if not order: return await m.reply(f"⚠️ {err}")
    await clear_wait(uid)
    if not await show_client(order): await m.reply("⚠️ Mijozga xabar bormadi.")
    await show_admin(order)
    try: await m.delete()
    except Exception: pass

@router.message(admin, F.chat.id == config.ADMIN_CHAT_ID, F.is_topic_message, F.content_type.in_(SENDABLE))
async def from_topic(m: Message):
    if (m.text or "").startswith("/"): return
    t = await asyncio.to_thread(sheets.topic_by_thread, m.chat.id, m.message_thread_id)
    if not t: return await m.reply("Bu mavzu mijozga bog'lanmagan, xabar yuborilmadi.")
    if str(t["user_id"]) == "preorder": return  # umumiy preorder mavzusi: mijozga yuborilmaydi
    if t["kutish"]: return await take_answer(m, t)
    try:
        if m.text: await bot.send_message(t["user_id"], f"💬 <b>METROX:</b>\n{escape(m.text)}", parse_mode="HTML")
        else: await m.copy_to(t["user_id"])
    except Exception:
        return await m.reply("⚠️ Mijozga bormadi")
    try: await m.react([ReactionTypeEmoji(emoji="👍")])  # yuborildi belgisi
    except Exception: pass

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
            await show_admin(order)
            if await show_client(order) and fits(client_text(order)):
                try: await m.delete()  # chek kartaning ichida turibdi
                except Exception: pass
        return
    taxi_orders = [o for o in active if is_taxi(o) and o["holat"] != sheets.ROAD]
    asked = [o for o in taxi_orders if o.get("sorov") == "manzil"]
    target = (asked or taxi_orders or [None])[-1]
    link = MAP_LINK.search(m.text or "")
    if target and (m.location or link or (asked and m.text)):
        values = ({"lokatsiya": f"https://maps.google.com/?q={m.location.latitude},{m.location.longitude}"} if m.location
                  else {"lokatsiya": link[0], "sorov": "ok"} if link
                  else {"manzil": f"{target['manzil']} | {m.text}"[:600], "sorov": "ok"})
        if m.location: values["sorov"] = "ok"
        await asyncio.to_thread(sheets.update, str(target["raqam"]), values)
        target.update(values)
        await show_admin(target, "📍 <b>Manzil aniqlandi</b>")
        if await show_client(target, "✅ Manzil qabul qilindi.") and (m.location or link):
            try: await m.delete()
            except Exception: pass
        return
    order = (active or mine or [None])[-1]
    name = topic_name(order) if order else m.from_user.full_name
    chat = config.ADMIN_CHAT_ID
    if m.text:
        await to_topic(m.from_user.id, name, lambda thread: bot.send_message(chat, f"💬 {m.text[:4000]}", message_thread_id=thread))
    else:
        await to_topic(m.from_user.id, name, lambda thread: m.copy_to(chat, message_thread_id=thread))
    try: await m.react([ReactionTypeEmoji(emoji="✍")])  # adminga yetib bordi
    except Exception: pass
