import json, threading, time, uuid
from datetime import datetime, timedelta, timezone
import gspread, requests
from . import config

HEADERS = {
 "Products": "id category name_short description price unit step_qty pack_info stock_qty status photo_file_id photo_url weight_kg length_cm",
 "Orders": "order_id date user_id username phone items_json items_total delivery_mode delivery_lat delivery_lon delivery_distance_km delivery_est_price grand_total receipt_file_id status admin_id confirmed_at name comment expires_at reason reminded",
 "Stock_Logs": "log_id date order_id product_id delta old_stock new_stock admin_id",
 "Requests": "date user_id product_id name done",
}
lock = threading.RLock()
_book, _cache = None, (0.0, [])

def now(hours=0):
    return (datetime.now(timezone(timedelta(hours=5))) + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")

def num(v):
    try: return float(str(v).replace(" ", "").replace("\xa0", "").replace(",", "."))
    except ValueError: return 0.0

def retry(fn):
    for i in range(5):
        try:
            with lock: return fn()
        except (gspread.exceptions.APIError, requests.RequestException) as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if i == 4 or (code and code != 429 and code < 500): raise
            time.sleep(2 ** i)

def book():
    global _book
    if not _book:
        gc = (gspread.service_account_from_dict(json.loads(config.CREDS_JSON))
              if config.CREDS_JSON else gspread.service_account(config.CREDS_FILE))
        gc.set_timeout(30)
        _book = gc.open_by_key(config.SHEET_ID)
    return _book

def sheet(title):
    return book().worksheet(title)

def init():
    """Yetishmagan varaq va ustunlarni o'zi qo'shadi."""
    def f():
        names = [w.title for w in book().worksheets()]
        for title, cols in HEADERS.items():
            if title not in names:
                book().add_worksheet(title, 1000, 25).append_row(cols.split())
                continue
            ws = sheet(title)
            head = ws.row_values(1)
            miss = [c for c in cols.split() if c not in head]
            if miss:
                extra = len(head) + len(miss) - ws.col_count
                if extra > 0: ws.add_cols(extra)
                ws.update(range_name=gspread.utils.rowcol_to_a1(1, len(head) + 1), values=[miss])
    retry(f)

def rows(title):
    return sheet(title).get_all_records(value_render_option="UNFORMATTED_VALUE")

def products(fresh=False):
    global _cache
    if fresh or time.time() - _cache[0] > 30:
        _cache = (time.time(), retry(lambda: rows("Products")))
    return _cache[1]

def orders():
    return retry(lambda: rows("Orders"))

def append(title, data):
    ws = sheet(title)
    ws.append_row([data.get(h, "") for h in ws.row_values(1)])

def _cell(v):
    key = "numberValue" if isinstance(v, (int, float)) else "stringValue"
    return {"userEnteredValue": {key: v}}

def _update(ws, row, col, value):
    return {"updateCells": {"rows": [{"values": [_cell(value)]}], "fields": "userEnteredValue",
            "start": {"sheetId": ws.id, "rowIndex": row, "columnIndex": col}}}

def change(oid, allowed, status, admin_id="", user_id=None, **extra):
    """Holatni o'zgartiradi. Qaytaradi: (order yoki None, xato matni)."""
    def f():
        ows = sheet("Orders")
        data = rows("Orders")
        i = next((i for i, o in enumerate(data) if o["order_id"] == oid), None)
        if i is None or (user_id and str(data[i]["user_id"]) != str(user_id)):
            return None, "Buyurtma topilmadi"
        order = data[i]
        if order["status"] not in allowed: return None, f"Allaqachon: {order['status']}"
        upd = {"status": status, **extra}
        if admin_id: upd |= {"admin_id": admin_id, "confirmed_at": now()}
        reqs = []
        if status == "approved":
            pws, lws = sheet("Products"), sheet("Stock_Logs")
            prods, logs = rows("Products"), []
            col = list(prods[0]).index("stock_qty")
            for item in json.loads(order["items_json"]):
                j = next((j for j, p in enumerate(prods) if str(p["id"]) == item["id"]), None)
                if j is None: return None, f"Mahsulot yo'q: {item['id']}"
                old = num(prods[j]["stock_qty"]); new = old - item["qty"]
                if new < 0:
                    return None, f"Qoldiq yetmaydi: {item['name']} ({old:g})"
                reqs.append(_update(pws, j + 1, col, new))
                log = [uuid.uuid4().hex[:10], now(), oid, item["id"], -item["qty"], old, new, admin_id]
                logs.append({"values": [_cell(v) for v in log]})
            reqs.append({"appendCells": {"sheetId": lws.id, "rows": logs, "fields": "userEnteredValue"}})
        head = list(order)
        reqs += [_update(ows, i + 1, head.index(k), v) for k, v in upd.items()]
        book().batch_update({"requests": reqs})
        return order | upd, ""
    result = retry(f)
    if status == "approved": products(fresh=True)
    return result

def set_product(product_id, column, value):
    def f():
        for i, p in enumerate(rows("Products")):
            if str(p["id"]) == product_id:
                sheet("Products").update_cell(i + 2, list(p).index(column) + 1, value)
                return True
        return False
    ok = retry(f)
    products(fresh=True)
    return ok
