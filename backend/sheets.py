import json, threading, time, uuid
from datetime import datetime, timedelta, timezone
import gspread, requests
from . import config

HEADERS = {
 "Products": "id category name_short description price unit step_qty pack_info status photo_file_id photo_url sotildi",
 "Buyurtmalar": "sana raqam mijoz telefon tovarlar jami holat user_id username items_json admin_id yangilandi admin_xabar yetkazish manzil tolov kalit mijoz_msg admin_msg chek taksi taksi_holat lokatsiya sorov sorov_msg xarita_manzil kuzatuv admin_chek_msg admin_chat",
 "Mavzular": "user_id mijoz chat_id thread_id kutish savol_msg",
 "Savdo": "sana raqam product_id tovar miqdor birlik narx summa",
}
NEW, OK, ROAD, DONE, CANCEL = "Yangi", "Tasdiqlandi", "Yo'lda", "Berildi", "Bekor qilindi"
HEAD_ROW = {"Savdo": 4}  # tepadagi 3 qator - jamlama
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

_tabs = {}

def sheet(title):
    if title not in _tabs:  # har safar Google'dan qidirmaslik uchun
        _tabs[title] = book().worksheet(title)
    return _tabs[title]

WIDTHS = {
 "Products": {"id": 50, "category": 220, "name_short": 260, "description": 360, "price": 100, "unit": 60,
              "step_qty": 70, "pack_info": 150, "status": 90, "sotildi": 90, "photo_file_id": 220, "photo_url": 160},
 "Buyurtmalar": {"sana": 140, "raqam": 150, "mijoz": 120, "telefon": 130, "tovarlar": 340, "jami": 110, "holat": 120,
                    "yetkazish": 120, "manzil": 260, "tolov": 130},
 "Savdo": {"sana": 140, "raqam": 160, "product_id": 90, "tovar": 260, "miqdor": 100, "birlik": 90, "narx": 110, "summa": 120},
}
BLUE, WHITE = {"red": 0.11, "green": 0.21, "blue": 0.37}, {"red": 1, "green": 1, "blue": 1}
LIGHT = {"red": 0.89, "green": 0.93, "blue": 0.98}
COLORS = {"Yangi": (1, 0.93, 0.7), "Tasdiqlandi": (0.8, 0.89, 1), "Berildi": (0.83, 0.94, 0.82), "Yo'lda": (0.91, 0.84, 0.97),
          "Bekor qilindi": (0.97, 0.82, 0.82)}

def summary(sws, sales):
    """Savdo tepasidagi jamlama: har bir tovar va umumiy."""
    items = {}
    for s in sales:
        t = items.setdefault(str(s["product_id"]), [s["tovar"], 0, s["birlik"], 0])
        t[1] += num(s["miqdor"]); t[3] += num(s["summa"])
    orders_n = len({str(s["raqam"]) for s in sales})
    table = [["Tovar", "UMUMIY"] + [t[0] for t in items.values()],
             ["Sotildi", f"{orders_n} ta zakaz"] + [f"{t[1]:g} {t[2]}" for t in items.values()],
             ["Summa", sum(t[3] for t in items.values())] + [t[3] for t in items.values()]]
    if len(table[0]) > sws.col_count: sws.add_cols(len(table[0]) - sws.col_count)
    return {"updateCells": {"rows": [{"values": [_cell(v) for v in r]} for r in table], "fields": "userEnteredValue",
            "range": {"sheetId": sws.id, "startRowIndex": 0, "endRowIndex": 3}}}

def tidy():
    """Ko'rinishni tartiblaydi, Savdo jamlamasini qayta hisoblaydi."""
    tabs = {w.title: w for w in book().worksheets()}
    meta = {m["properties"]["sheetId"]: m for m in book().fetch_sheet_metadata()["sheets"]}
    reqs = []
    def prop(ws, props, fields):
        reqs.append({"updateSheetProperties": {"properties": {"sheetId": ws.id, **props}, "fields": fields}})
    def column(ws, i, props, fields):
        reqs.append({"updateDimensionProperties": {"properties": props, "fields": fields,
            "range": {"sheetId": ws.id, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1}}})
    def style(ws, fmt, **area):
        reqs.append({"repeatCell": {"range": {"sheetId": ws.id, **area}, "cell": {"userEnteredFormat": fmt},
                     "fields": f"userEnteredFormat({','.join(fmt)})"}})
    head_fmt = {"backgroundColor": BLUE, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",
                "wrapStrategy": "WRAP", "textFormat": {"bold": True, "foregroundColor": WHITE}}
    money = {"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}}
    for title in ("Orders", "Stock_Logs", "Requests"):
        if title in tabs: prop(tabs[title], {"hidden": True}, "hidden")
    for title, widths in WIDTHS.items():
        ws, n = tabs[title], HEAD_ROW.get(title, 1)
        head = ws.row_values(n)
        frozen = {"frozenRowCount": n, "frozenColumnCount": 2 if title == "Savdo" else 0}
        prop(ws, {"gridProperties": frozen}, "gridProperties.frozenRowCount,gridProperties.frozenColumnCount")
        style(ws, {"verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP"}, startRowIndex=n)
        style(ws, head_fmt, startRowIndex=n - 1, endRowIndex=n)
        for i, name in enumerate(head):
            if name in widths: column(ws, i, {"pixelSize": widths[name], "hiddenByUser": False}, "pixelSize,hiddenByUser")
            elif title != "Products" or name == "stock_qty":
                column(ws, i, {"hiddenByUser": True}, "hiddenByUser")
            if name in ("price", "jami", "narx", "summa"):
                style(ws, money, startRowIndex=n, startColumnIndex=i, endColumnIndex=i + 1)
        if title == "Buyurtmalar":
            old = len(meta.get(ws.id, {}).get("conditionalFormats", []))
            reqs += [{"deleteConditionalFormatRule": {"sheetId": ws.id, "index": 0}}] * old
            k = head.index("holat")
            for text, (r, g, b) in COLORS.items():
                reqs.append({"addConditionalFormatRule": {"index": 0, "rule": {
                    "ranges": [{"sheetId": ws.id, "startRowIndex": 1, "startColumnIndex": k, "endColumnIndex": k + 1}],
                    "booleanRule": {"condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": text}]},
                                    "format": {"backgroundColor": {"red": r, "green": g, "blue": b}}}}}})
    sws = tabs["Savdo"]
    reqs.append(summary(sws, rows("Savdo")))
    style(sws, {"backgroundColor": LIGHT, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",
                "wrapStrategy": "WRAP", "textFormat": {"bold": True}}, startRowIndex=0, endRowIndex=3)
    style(sws, money, startRowIndex=2, endRowIndex=3, startColumnIndex=1)
    if "Jami" in tabs: reqs.append({"deleteSheet": {"sheetId": tabs["Jami"].id}})
    book().batch_update({"requests": reqs})

def init():
    """Yetishmagan varaq va ustunlarni o'zi qo'shadi."""
    def f():
        names = [w.title for w in book().worksheets()]
        for title, cols in HEADERS.items():
            if title not in names:
                ws = book().add_worksheet(title, 1000, 25)
                n = HEAD_ROW.get(title, 1)
                ws.update(range_name=f"A{n}", values=[cols.split()])
                ws.freeze(rows=1)
                ws.format("1:1", {"textFormat": {"bold": True}})
                if title == "Buyurtmalar":
                    ws.format("E:E", {"wrapStrategy": "WRAP"})
                continue
            ws = sheet(title)
            n = HEAD_ROW.get(title, 1)
            if title == "Savdo" and ws.row_values(1)[:1] == ["sana"]:  # eski ko'rinish: tepaga 3 qator
                book().batch_update({"requests": [{"insertDimension": {"range": {"sheetId": ws.id,
                    "dimension": "ROWS", "startIndex": 0, "endIndex": 3}}}]})
            head = ws.row_values(n)
            miss = [c for c in cols.split() if c not in head]
            if miss:
                extra = len(head) + len(miss) - ws.col_count
                if extra > 0: ws.add_cols(extra)
                ws.update(range_name=gspread.utils.rowcol_to_a1(n, len(head) + 1), values=[miss])
    retry(f)
    retry(tidy)
    _tabs.clear()

def rows(title):
    """Sarlavhasi bo'sh ustunlar xalaqit bermaydi."""
    data = sheet(title).get_all_values(value_render_option="UNFORMATTED_VALUE")
    n = HEAD_ROW.get(title, 1)
    if len(data) < n: return []
    return [{h: v for h, v in zip(data[n - 1], r) if h} for r in data[n:] if any(v != "" for v in r)]

def header(title):
    return sheet(title).row_values(HEAD_ROW.get(title, 1))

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

def change(oid, allowed, status, admin_id, extra=None, check=None):
    """Holatni o'zgartiradi. Qaytaradi: (order yoki None, xato matni).
    "Berildi" bo'lganda savdo, sotildi va jami tushum bitta so'rovda yoziladi."""
    def f():
        data = rows("Buyurtmalar")
        i = next((i for i, o in enumerate(data) if str(o["raqam"]) == oid), None)
        if i is None: return None, "Buyurtma topilmadi"
        order = data[i]
        if order["holat"] not in allowed: return None, f"Allaqachon: {order['holat']}"
        if check and (err := check(order)): return None, err
        upd = {"holat": status, "admin_id": admin_id, "yangilandi": now(), **(extra or {})}
        ows, head = sheet("Buyurtmalar"), header("Buyurtmalar")
        reqs = [_update(ows, i + 1, head.index(k), v) for k, v in upd.items()]
        if status == DONE:
            pws, sws = sheet("Products"), sheet("Savdo")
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
            reqs.append(summary(sws, sales + new))
        book().batch_update({"requests": reqs})
        return order | upd, ""
    return retry(f)

def update(oid, values):
    def f():
        for i, o in enumerate(rows("Buyurtmalar")):
            if str(o["raqam"]) == oid:
                ws, head = sheet("Buyurtmalar"), header("Buyurtmalar")
                book().batch_update({"requests": [_update(ws, i + 1, head.index(k), v) for k, v in values.items()]})
                return
    retry(f)

def photo_ids(p):
    return [x for x in str(p.get("photo_file_id", "")).split(",") if x]

def add_photo(product_id, file_id):
    """Rasm qo'shadi. Qaytaradi: rasmlar soni; 0 - limit to'lgan; None - id topilmadi."""
    def f():
        for i, p in enumerate(rows("Products")):
            if str(p["id"]) == product_id:
                ids = photo_ids(p)
                if file_id not in ids:
                    if len(ids) >= 10: return 0
                    ids.append(file_id)
                    sheet("Products").update_cell(i + 2, header("Products").index("photo_file_id") + 1, ",".join(ids))
                return len(ids)
    count = retry(f)
    products(fresh=True)
    return count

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

_topics = None  # Mavzular varag'ining xotiradagi nusxasi

def topics():
    """user_id -> mavzu qatori (row - jadvaldagi haqiqiy qator raqami)."""
    global _topics
    with lock:
        if _topics is None:
            data = retry(lambda: sheet("Mavzular").get_all_records(value_render_option="UNFORMATTED_VALUE"))
            _topics = {str(t["user_id"]): t | {"row": i} for i, t in enumerate(data, 2) if t["user_id"] != ""}
        return _topics

def get_topic(user_id):
    return topics().get(str(user_id))

def topic_by_thread(chat_id, thread_id):
    return next((t for t in topics().values()
                 if str(t["chat_id"]) == str(chat_id) and str(t["thread_id"]) == str(thread_id)), None)

def save_topic(user_id, values):
    global _topics
    def f():
        global _topics
        _topics = None
        old, head = get_topic(user_id), header("Mavzular")
        if old:
            ws = sheet("Mavzular")
            book().batch_update({"requests": [_update(ws, old["row"] - 1, head.index(k), v) for k, v in values.items()]})
        else:
            append("Mavzular", {"user_id": user_id, **values})
        _topics = None
    retry(f)
