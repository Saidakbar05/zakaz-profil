import json, threading, time, uuid
from datetime import datetime, timedelta, timezone
import gspread, requests
from . import config

HEADERS = {
 "Products": "id category name_short description price unit step_qty pack_info status photo_file_id photo_url sotildi",
 "Buyurtmalar": "sana raqam mijoz telefon tovarlar jami holat user_id username items_json admin_id yangilandi admin_xabar",
 "Savdo": "sana raqam product_id tovar miqdor birlik narx summa",
 "Jami": "buyurtmalar_soni jami_tushum",
}
NEW, OK, DONE, CANCEL = "Yangi", "Tasdiqlandi", "Berildi", "Bekor qilindi"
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
                ws = book().add_worksheet(title, 1000, 25)
                ws.append_row(cols.split())
                ws.freeze(rows=1)
                ws.format("1:1", {"textFormat": {"bold": True}})
                if title == "Buyurtmalar":
                    ws.format("E:E", {"wrapStrategy": "WRAP"})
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
    """Sarlavhasi bo'sh ustunlar xalaqit bermaydi."""
    data = sheet(title).get_all_values(value_render_option="UNFORMATTED_VALUE")
    if not data: return []
    return [{h: v for h, v in zip(data[0], r) if h} for r in data[1:]]

def header(title):
    return sheet(title).row_values(1)

def products(fresh=False):
    global _cache
    if fresh or time.time() - _cache[0] > 30:
        _cache = (time.time(), retry(lambda: rows("Products")))
    return _cache[1]

def orders():
    return retry(lambda: rows("Buyurtmalar"))

def append(title, data):
    ws = sheet(title)
    ws.append_row([data.get(h, "") for h in ws.row_values(1)], table_range="A1")

def _cell(v):
    key = "numberValue" if isinstance(v, (int, float)) else "stringValue"
    return {"userEnteredValue": {key: v}}

def _update(ws, row, col, value):
    return {"updateCells": {"rows": [{"values": [_cell(value)]}], "fields": "userEnteredValue",
            "start": {"sheetId": ws.id, "rowIndex": row, "columnIndex": col}}}

def change(oid, allowed, status, admin_id):
    """Holatni o'zgartiradi. Qaytaradi: (order yoki None, xato matni).
    "Berildi" bo'lganda savdo, sotildi va jami tushum bitta so'rovda yoziladi."""
    def f():
        data = rows("Buyurtmalar")
        i = next((i for i, o in enumerate(data) if str(o["raqam"]) == oid), None)
        if i is None: return None, "Buyurtma topilmadi"
        order = data[i]
        if order["holat"] not in allowed: return None, f"Allaqachon: {order['holat']}"
        upd = {"holat": status, "admin_id": admin_id, "yangilandi": now()}
        ows, head = sheet("Buyurtmalar"), header("Buyurtmalar")
        reqs = [_update(ows, i + 1, head.index(k), v) for k, v in upd.items()]
        if status == DONE:
            pws, sws, jws = sheet("Products"), sheet("Savdo"), sheet("Jami")
            prods, sales = rows("Products"), rows("Savdo")
            col = header("Products").index("sotildi")
            new = []
            for item in json.loads(order["items_json"]):
                row = {"sana": now(), "raqam": oid, "product_id": item["id"], "tovar": item["name"],
                       "miqdor": item["qty"], "birlik": item["unit"], "narx": item["price"], "summa": item["sum"]}
                new.append(row)
                j = next((j for j, p in enumerate(prods) if str(p["id"]) == item["id"]), None)
                if j is not None:
                    total = sum(num(s["miqdor"]) for s in sales if str(s["product_id"]) == item["id"])
                    reqs.append(_update(pws, j + 1, col, total + item["qty"]))
            shead = header("Savdo")
            reqs.append({"appendCells": {"sheetId": sws.id, "fields": "userEnteredValue",
                         "rows": [{"values": [_cell(r.get(h, "")) for h in shead]} for r in new]}})
            every = sales + new
            jami = {"buyurtmalar_soni": len({str(s["raqam"]) for s in every if s["raqam"] != ""}),
                    "jami_tushum": sum(num(s["summa"]) for s in every)}
            jhead = header("Jami")
            reqs += [_update(jws, 1, jhead.index(k), v) for k, v in jami.items()]
        book().batch_update({"requests": reqs})
        return order | upd, ""
    return retry(f)

def mark_sent(oid):
    def f():
        for i, o in enumerate(rows("Buyurtmalar")):
            if str(o["raqam"]) == oid:
                sheet("Buyurtmalar").update_cell(i + 2, header("Buyurtmalar").index("admin_xabar") + 1, 1)
                return
    retry(f)

def set_product(product_id, column, value):
    def f():
        for i, p in enumerate(rows("Products")):
            if str(p["id"]) == product_id:
                sheet("Products").update_cell(i + 2, header("Products").index(column) + 1, value)
                return True
        return False
    ok = retry(f)
    products(fresh=True)
    return ok
