import asyncio, hashlib, io, logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from bot import bot as tg
from . import sheets
from .logic import current_user, create_order

logging.basicConfig(level=logging.INFO)
WEB = Path(__file__).parent.parent / "webapp"
CACHE = Path("cache"); CACHE.mkdir(exist_ok=True)

async def watcher():
    while True:
        try: await tg.restocked()
        except Exception: logging.exception("watcher")
        await asyncio.sleep(300)

@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(sheets.init)
    tasks = [asyncio.create_task(tg.dp.start_polling(tg.bot, handle_signals=False)),
             asyncio.create_task(watcher())]
    yield
    for t in tasks: t.cancel()
    await tg.bot.session.close()

app = FastAPI(lifespan=lifespan)

class NewOrder(BaseModel):
    order_id: str = Field(pattern=r"^MX-\d{6}-[0-9A-F]{6}$")
    cart: dict[str, float]
    phone: str = Field(pattern=r"^\+?[\d ()-]{9,20}$")

@app.get("/api/products")
def get_products(user=Depends(current_user)):
    return [{k: v for k, v in p.items() if k not in ("photo_file_id", "photo_url")}
            | {"stock_qty": sheets.num(p["stock_qty"]), "price": sheets.num(p["price"])}
            for p in sheets.products() if p["status"] != "hidden" and p["id"] != ""]

def mine(user):
    return [o for o in sheets.orders() if str(o["user_id"]) == str(user["id"])]

@app.get("/api/me")
def me(user=Depends(current_user)):
    old = mine(user)
    return {"phone": tg.phones.get(user["id"]) or (str(old[-1]["phone"]) if old else "")}

@app.get("/api/orders")
def my_orders(user=Depends(current_user)):
    return [{k: o[k] for k in ("order_id", "date", "grand_total", "status")} for o in mine(user)[::-1][:30]]

@app.post("/api/orders")
async def new_order(n: NewOrder, user=Depends(current_user)):
    order, created = await asyncio.to_thread(create_order, n.order_id, user, n.cart, n.phone)
    if created:
        try: await tg.tell_admin(order)
        except Exception: logging.exception("Adminga yuborilmadi: %s", n.order_id)
    return {}

@app.post("/api/request/{pid}")
async def request_product(pid: str, user=Depends(current_user)):
    await tg.add_request(pid, user)
    return {}

@app.get("/img/{product_id}")
async def image(product_id: str):
    items = await asyncio.to_thread(sheets.products)
    p = next((p for p in items if str(p["id"]) == product_id), {})
    if fid := p.get("photo_file_id"):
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

app.mount("/", StaticFiles(directory=WEB, html=True))
