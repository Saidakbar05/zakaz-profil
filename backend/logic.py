import hashlib, hmac, json, time
from urllib.parse import parse_qsl
from fastapi import Header, HTTPException
from . import config, sheets

def current_user(x_init_data: str = Header("")):
    data = dict(parse_qsl(x_init_data, keep_blank_values=True))
    got = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
    good = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good.encode(), got.encode()) or time.time() - int(data.get("auth_date", 0)) > 86400:
        raise HTTPException(401, "Ilovani botdan qayta oching")
    return json.loads(data["user"])

def create_order(oid, user, cart, phone):
    """Narx va qoldiq faqat jadvaldan olinadi. Qoldiq admin tasdiqlaganda kamayadi."""
    def f():
        old = next((o for o in sheets.rows("Orders") if o["order_id"] == oid), None)
        if old:
            if str(old["user_id"]) != str(user["id"]): raise HTTPException(409, "Raqam band")
            return old, False
        prods = {str(p["id"]): p for p in sheets.rows("Products")}
        items = []
        for pid, qty in cart.items():
            p = prods.get(pid)
            if not p or p["status"] == "hidden": raise HTTPException(400, "Mahsulot mavjud emas")
            step = sheets.num(p["step_qty"]) or 1
            if not (0 < qty < 1e6) or abs(qty / step - round(qty / step)) > 1e-6:
                raise HTTPException(400, f"Miqdor xato: {p['name_short']}")
            if qty > sheets.num(p["stock_qty"]): raise HTTPException(400, f"Qoldiq yetmaydi: {p['name_short']}")
            price = sheets.num(p["price"])
            items.append({"id": pid, "name": p["name_short"], "qty": qty, "unit": p["unit"],
                          "price": price, "sum": round(price * qty)})
        if not items: raise HTTPException(400, "Savat bo'sh")
        total = sum(i["sum"] for i in items)
        order = {"order_id": oid, "date": sheets.now(), "user_id": user["id"],
                 "username": user.get("username", ""), "name": user.get("first_name", ""), "phone": phone,
                 "items_json": json.dumps(items, ensure_ascii=False), "items_total": total,
                 "grand_total": total, "delivery_mode": "pickup", "status": "waiting_admin"}
        sheets.append("Orders", order)
        return order, True
    return sheets.retry(f)
