import hashlib, hmac, json, time
from urllib.parse import parse_qsl
from fastapi import Header, HTTPException
from . import config, sheets

def pick_sign(oid):
    """"Zakaz" sahifasi havolasining imzosi: havolasiz boshqa zakazni ochib bo'lmaydi."""
    return hmac.new(config.BOT_TOKEN.encode(), f"yig:{oid}".encode(), hashlib.sha256).hexdigest()[:24]

def current_user(x_init_data: str = Header("")):
    data = dict(parse_qsl(x_init_data, keep_blank_values=True))
    got = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
    good = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good.encode(), got.encode()) or time.time() - int(data.get("auth_date", 0)) > 86400:
        raise HTTPException(401, "Ilovani botdan qayta oching")
    return json.loads(data["user"])

def create_order(oid, user, cart, phone, mode="pickup", address="", point=None, place=""):
    """Narx faqat jadvaldan olinadi."""
    def f():
        orders = sheets.rows("Baza")
        old = next((o for o in orders if oid in (str(o.get("kalit", "")), str(o["raqam"]))), None)
        if old:
            if str(old["user_id"]) != str(user["id"]): raise HTTPException(409, "Raqam band")
            return old
        delivery = mode == "delivery"
        if delivery and not point:
            raise HTTPException(400, "Manzilni tanlang yoki xaritada belgilang")
        prods = {str(p["id"]): p for p in sheets.rows("Products")}
        items = []
        for pid, qty in cart.items():
            p = prods.get(pid)
            if not p or p["status"] == "hidden": raise HTTPException(400, "Mahsulot mavjud emas")
            if sheets.is_pre(p): raise HTTPException(400, f"Hozircha yo'q, so'rov qoldiring: {sheets.public(p)}")
            step = sheets.num(p["step_qty"]) or 1
            if not (0 < qty < 1e6) or abs(qty / step - round(qty / step)) > 1e-6:
                raise HTTPException(400, f"Miqdor xato: {sheets.public(p)}")
            price = sheets.num(p["price"])
            items.append({"id": pid, "name": sheets.public(p), "qty": qty, "unit": p["unit"],
                          "price": price, "sum": round(price * qty)})
        if not items: raise HTTPException(400, "Savat bo'sh")
        lines = "\n".join(f"• {i['name']}: {i['qty']:g} {i['unit']} = {format(i['sum'], ',').replace(',', ' ')}" for i in items)
        used = [str(o["raqam"]) for o in orders]
        number = max([int(x[2:]) for x in used if x.startswith("M-") and x[2:].isdigit()], default=100) + 1
        order = {"sana": sheets.now(), "raqam": f"M-{number}", "kalit": oid, "mijoz": user.get("first_name", ""), "telefon": phone,
                 "tovarlar": lines, "jami": sum(i["sum"] for i in items), "holat": sheets.NEW,
                 "yetkazish": "Yetkaziladi" if delivery else "O'zi oladi",
                 "manzil": address.strip() if delivery else "",
                                  "lokatsiya": f"https://maps.google.com/?q={point[0]:.6f},{point[1]:.6f}" if delivery and point else "",
                 "user_id": user["id"], "username": user.get("username", ""),
                 "items_json": json.dumps(items, ensure_ascii=False)}
        sheets.append("Baza", order)
        sheets.dirty = True
        return order
    return sheets.retry(f)

def create_request(user, product_id, qty, phone):
    """Preorder tovarga so'rov: zakaz yaratilmaydi."""
    p = next((p for p in sheets.products() if str(p["id"]) == product_id), None)
    if not p or not sheets.is_pre(p): raise HTTPException(400, "Bu tovarga so'rov qabul qilinmaydi")
    step = sheets.num(p["step_qty"]) or 1
    if not (0 < qty < 1e6) or abs(qty / step - round(qty / step)) > 1e-6:
        raise HTTPException(400, f"Miqdor {step:g} ga karrali bo'lsin")
    data = {"sana": sheets.now()[:16], "user_id": user["id"], "mijoz": user.get("first_name", ""), "telefon": phone,
            "product_id": product_id, "tovar": sheets.public(p), "miqdor": qty, "birlik": p["unit"]}
    sheets.add_request(data)
    return data
