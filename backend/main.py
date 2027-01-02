import urllib.request
import re
import asyncio, hashlib, hmac, io, json, logging, os
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from bot import bot as tg
from . import config, sheets
from .logic import current_user, create_order, create_request, pick_sign

logging.basicConfig(level=logging.INFO)
WEB = Path(__file__).parent.parent / "webapp"
CACHE = Path("cache"); CACHE.mkdir(exist_ok=True)

background = set()

def local_photos(product_id):
    """webapp/img/<id>_<tartib>.jpg fayllari: botga bog'liq emas."""
    found, pid = [], str(product_id)
    while pid.isdigit() and (WEB / "img" / f"{pid}_{len(found)}.jpg").exists():
        found.append(WEB / "img" / f"{pid}_{len(found)}.jpg")
    return found

async def notify():
    try: await tg.notify_pending()
    except Exception: logging.exception("Adminga yuborilmadi")

async def watcher():
    while True:
        try: await tg.notify_pending()  # adminga yetmagan zakazlarni qayta yuboradi
        except Exception: logging.exception("watcher")
        try: await asyncio.to_thread(sheets.report)
        except Exception: logging.exception("Hisobot yangilanmadi")
        await asyncio.sleep(60)

async def ticks():
    while True:  # Hisobotda "Ha" tanlanganini kuzatadi
        await asyncio.sleep(5)
        try: await asyncio.to_thread(sheets.check_requests)
        except Exception: logging.exception("Tozalash ishlamadi")

@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(sheets.init)
    tasks = [asyncio.create_task(tg.dp.start_polling(tg.bot, handle_signals=False)),
             asyncio.create_task(watcher()), asyncio.create_task(ticks())]
    yield
    for t in tasks: t.cancel()
    await tg.bot.session.close()

app = FastAPI(lifespan=lifespan)

class NewOrder(BaseModel):
    place: str = Field("", max_length=300)
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    mode: str = Field("pickup", pattern="^(pickup|delivery)$")
    address: str = Field("", max_length=300)
    order_id: str = Field(pattern=r"^MX-\d{6}-[0-9A-F]{6}$")
    cart: dict[str, float]
    phone: str = Field(pattern=r"^\+?[\d ()-]{9,20}$")

@app.get("/api/products")
def get_products(user=Depends(current_user)):
    return [{k: v for k, v in p.items() if k not in ("photo_file_id", "photo_url", "stock", "qoldiq", "stock_ishlatildi", "sotildi")}
            | {"photos": (len(sheets.photo_urls(p)) or (sheets.from_bot(p) and len(sheets.photo_ids(p)))
                          or len(local_photos(p["id"])) or len(sheets.photo_ids(p))),
               "v": hashlib.sha256(f"{p.get('photo_url', '')}|{p.get('photo_file_id', '')}".encode()).hexdigest()[:8], "price": sheets.num(p["price"]),
               "preorder": sheets.is_pre(p), "name_short": sheets.public(p)}
            for p in sheets.products() if p["status"] != "hidden" and p["id"] != ""]

def mine(user):
    return [o for o in sheets.orders() if str(o["user_id"]) == str(user["id"])]

@app.get("/api/me")
def me(user=Depends(current_user)):
    old = mine(user)
    return {"phone": tg.phones.get(user["id"]) or (str(old[-1]["telefon"]) if old else "")}

@app.get("/api/orders")
def my_orders(user=Depends(current_user)):
    hide = lambda o: {**o, "tolov": "Tekshirilmoqda"} if o["tolov"] in ("To'landi", "Chek yuborildi") and o["holat"] == "Tasdiqlandi" else o
    return [{k: hide(o)[k] for k in ("raqam", "sana", "tovarlar", "jami", "holat", "yetkazish", "tolov")} for o in mine(user)[::-1][:30]]

@app.post("/api/orders")
async def new_order(n: NewOrder, user=Depends(current_user)):
    order = await asyncio.to_thread(create_order, n.order_id, user, n.cart, n.phone, n.mode, n.address,
                            (n.lat, n.lon) if n.lat is not None and n.lon is not None else None, n.place)
    if n.place and n.lat is not None and n.lon is not None:  # mijoz tasdiqlagan manzil, faqat xotirada
        tg.addresses[(round(n.lat, 6), round(n.lon, 6))] = n.place
    task = asyncio.create_task(notify())  # mijoz botdagi xabarlarni kutib turmaydi
    background.add(task); task.add_done_callback(background.discard)
    return {"raqam": order["raqam"]}

class Ask(BaseModel):
    product_id: str
    qty: float
    phone: str = Field(pattern=r"^\+?[\d ()-]{9,20}$")

@app.post("/api/requests")
async def new_request(a: Ask, user=Depends(current_user)):
    d = await asyncio.to_thread(create_request, user, a.product_id, a.qty, a.phone)
    text = f"🔎 Yangi so'rov: {d['tovar']}, {d['miqdor']:g} {d['birlik']}\n{d['mijoz']}{' (@' + user['username'] + ')' if user.get('username') else ''}, {d['telefon']}"
    try: await tg.to_topic("preorder", "📦 Preorder so'rovlar", lambda thread: tg.bot.send_message(
             config.ADMIN_CHAT_ID, text, parse_mode=None, message_thread_id=thread))
    except Exception: logging.exception("So'rov adminga yuborilmadi")
    return {"ok": True}

@app.get("/api/yig")
def pick_list(background_tasks: BackgroundTasks, k: str = Query(max_length=80, pattern=r"^[\w-]+$")):
    """Adminning "Zakaz" sahifasi. Telefon va manzil berilmaydi."""
    oid, _, sign = k.rpartition("_")
    if not oid or not hmac.compare_digest(sign.encode(), pick_sign(oid).encode()):
        raise HTTPException(403, "Havola noto'g'ri")
    o = next((o for o in sheets.orders() if str(o["raqam"]) == oid), None)
    if not o: raise HTTPException(404, "Buyurtma topilmadi")
    if not o.get("korildi"): background_tasks.add_task(tg.mark_seen, oid)
    free, prods = sheets.free_stock(), {str(p["id"]): p for p in sheets.products()}
    items = []
    for i in json.loads(o["items_json"] or "[]"):
        p = prods.get(str(i["id"]), {})
        v = hashlib.sha256(f"{p.get('photo_url', '')}|{p.get('photo_file_id', '')}".encode()).hexdigest()[:8]
        items.append({"id": str(i["id"]), "name": i["name"], "qty": i["qty"], "unit": i["unit"],
                      "stock": max(0, free[str(i["id"])]) if str(i["id"]) in free else None, "v": v,
                      "original": sheets.split_name(p.get("name_short", ""))[1]})
    return {"raqam": oid, "holat": o["holat"], "mijoz": o.get("mijoz", ""), "items": items}

@app.get("/call", response_class=HTMLResponse)
def call(p: str = Query(pattern=r"^\d{9,15}$")):
    """Telegram tugmasi tel: havolasini ochmaydi, shu sahifa orqali qo'ng'iroq qilinadi."""
    return (f'<!doctype html><meta name="viewport" content="width=device-width">'
            f'<body style="font:24px sans-serif;text-align:center;padding:60px 20px">'
            f'<a href="tel:+{p}" style="display:block;padding:24px;background:#16a34a;color:#fff;border-radius:16px;'
            f'text-decoration:none">📞 +{p}</a><script>location.href="tel:+{p}"</script>')

DIRECT = {}  # imgbb sahifa havolasi -> rasmning o'z havolasi

def direct_link(url):
    """imgbb'ning "https://ibb.co/abc" sahifasidan rasm havolasini oladi. Boshqa havola o'zgarmaydi."""
    if not re.fullmatch(r"https?://ibb\.co/[\w-]+/?", url): return url
    if url not in DIRECT:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                page = r.read(500_000).decode("utf-8", "ignore")
        except OSError:
            return url
        found = re.search(r'https://i\.ibb\.co/[^"\'<>\s]+', page.partition('property="og:image"')[2])
        if not found: return url
        DIRECT[url] = found[0]
    return DIRECT[url]

@app.get("/img/{product_id}")
async def image(product_id: str, n: int = 0):
    items = await asyncio.to_thread(sheets.products)
    p = next((p for p in items if str(p["id"]) == product_id), {})
    urls = sheets.photo_urls(p)  # jadvaldagi havola birinchi o'rinda
    if urls:
        if not 0 <= n < len(urls): return Response(status_code=404)
        return RedirectResponse(await asyncio.to_thread(direct_link, urls[n]))
    local = [] if sheets.from_bot(p) else local_photos(product_id)
    if local:
        return FileResponse(local[n]) if 0 <= n < len(local) else Response(status_code=404)
    ids = sheets.photo_ids(p)
    if 0 <= n < len(ids):
        fid = ids[n]
        path = CACHE / hashlib.sha256(fid.encode()).hexdigest()
        try:
            if not path.exists():
                buf = io.BytesIO()
                await tg.bot.download(fid, destination=buf)
                path.write_bytes(buf.getvalue())
            return FileResponse(path, media_type="image/jpeg")
        except Exception:
            logging.exception("Rasm yuklanmadi: %s", product_id)
    return Response(status_code=404)

@app.middleware("http")
async def no_cache(request, call_next):
    """Telegram eski Mini App fayllarini keshdan ochmasin."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache"
    return response

app.mount("/", StaticFiles(directory=WEB, html=True))
