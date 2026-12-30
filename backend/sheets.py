import json, logging, re, threading, time, uuid
from datetime import datetime, timedelta, timezone
import gspread, requests
from . import config

HEADERS = {
 "Products": "id category name_short description price unit step_qty pack_info status photo_file_id photo_url sotildi stock qoldiq stock_ishlatildi",
 "Buyurtmalar": "sana raqam mijoz telefon tovarlar jami holat user_id username items_json admin_id yangilandi admin_xabar yetkazish manzil tolov kalit mijoz_msg admin_msg chek taksi taksi_holat lokatsiya sorov sorov_msg xarita_manzil kuzatuv admin_chek_msg admin_chat",
 "Mavzular": "user_id mijoz chat_id thread_id kutish savol_msg",
 "Savdo": "sana raqam product_id tovar miqdor birlik narx summa",
}
NEW, OK, ROAD, DONE, CANCEL = "Yangi", "Tasdiqlandi", "Yo'lda", "Berildi", "Bekor qilindi"
SALE = HEADERS["Savdo"].split()
lock = threading.RLock()
_book, _cache = None, (0.0, [])
dirty, _built = True, 0.0  # hisobot qayta yozilishi kerakmi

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
              "step_qty": 70, "pack_info": 150, "status": 90, "sotildi": 90, "stock": 90, "qoldiq": 90},
 "Buyurtmalar": {"sana": 140, "raqam": 150, "mijoz": 120, "telefon": 130, "tovarlar": 340, "jami": 110, "holat": 120,
                    "yetkazish": 120, "manzil": 260, "tolov": 130},
 "Savdo": {"sana": 140, "raqam": 170, "tovar": 340, "miqdor": 90, "narx": 110, "summa": 130},
}
BLUE, WHITE = {"red": 0.11, "green": 0.21, "blue": 0.37}, {"red": 1, "green": 1, "blue": 1}
LIGHT = {"red": 0.89, "green": 0.93, "blue": 0.98}
COLORS = {"Yangi": (1, 0.93, 0.7), "Tasdiqlandi": (0.8, 0.89, 1), "Berildi": (0.83, 0.94, 0.82), "Yo'lda": (0.91, 0.84, 0.97),
          "Bekor qilindi": (0.97, 0.82, 0.82)}

def is_pre(p):
    return str(p.get("status", "")).strip().lower() == "preorder"

STATUS = {"active": (0.83, 0.94, 0.82), "preorder": (1, 0.93, 0.6), "hidden": (0.97, 0.78, 0.78)}

def parse_sales(grid):
    """Aralashgan Savdo varag'idan hamma savdolarni yig'adi (A:H yoki E:L da turgan bo'lsa ham)."""
    found = []
    for r in grid:
        for start in (0, 4):
            part = list(r[start:start + 8])
            if len(part) == 8 and re.fullmatch(r"M-\d+|MX-\d{6}-[0-9A-F]{6}", str(part[1])):
                found.append(part)
                break
    return sorted(found, key=lambda x: (str(x[0]), str(x[1])))

def repair():
    """Bir martalik: Products!A1 = id; Savdo bitta toza jadvalga yig'iladi."""
    tabs = {w.title: w for w in book().worksheets()}
    if "Products" in tabs:
        head = tabs["Products"].row_values(1)
        if head and "id" not in head and num(head[0]) > 0:
            tabs["Products"].update_acell("A1", "id")
    if "Products" in tabs:  # eski "preorder" ustuni status ichiga ko'chadi
        ws = tabs["Products"]
        head = ws.row_values(1)
        if "preorder" in head:
            k = head.index("preorder")
            for i, r in enumerate(ws.get_all_values()[1:], 2):
                if len(r) > k and r[k].strip().lower() == "ha" and r[head.index("status")] != "hidden":
                    ws.update_cell(i, head.index("status") + 1, "preorder")
            ws.delete_columns(k + 1)
    if "Products" in tabs:  # stock_qty -> stock
        head = tabs["Products"].row_values(1)
        if "stock_qty" in head and "stock" not in head:
            tabs["Products"].update_cell(1, head.index("stock_qty") + 1, "stock")
    ws = tabs.get("Savdo")
    if not ws or ws.row_values(1)[:8] == SALE: return
    data = parse_sales(ws.get_all_values(value_render_option="UNFORMATTED_VALUE"))
    area = {"sheetId": ws.id}
    book().batch_update({"requests": [
        {"unmergeCells": {"range": area}},
        {"updateCells": {"range": area, "fields": "userEnteredValue,userEnteredFormat"}},
        {"updateDimensionProperties": {"range": {"sheetId": ws.id, "dimension": "COLUMNS"},
                                       "properties": {"hiddenByUser": False}, "fields": "hiddenByUser"}}]})
    ws.update(range_name="A1", values=[SALE] + data)

def left(p):
    """Ombordagi qoldiq: kiritilgan stock minus undan sotilgani."""
    return 0 if is_pre(p) else max(0, num(p.get("stock", 0)) - num(p.get("stock_ishlatildi", 0)))

def look(ws, meta, head, widths):
    """Bitta varaqning dizayni: sarlavha, qatorlar rangi, filtr, ustun kengligi."""
    m = meta.get(ws.id, {})
    reqs = [{"deleteBanding": {"bandedRangeId": b["bandedRangeId"]}} for b in m.get("bandedRanges", [])]
    area = {"sheetId": ws.id, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": len(head)}
    def style(fmt, rng):
        reqs.append({"repeatCell": {"range": rng, "cell": {"userEnteredFormat": fmt},
                     "fields": f"userEnteredFormat({','.join(fmt)})"}})
    style({"verticalAlignment": "MIDDLE", "wrapStrategy": "CLIP" if "items_json" in head or "tovar" in head else "WRAP"},
          {**area, "startRowIndex": 1})
    style({"horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP",
           "textFormat": {"bold": True, "foregroundColor": WHITE}}, {**area, "endRowIndex": 1})
    if "tovar" in head:  # Savdo: oq fon, faqat sarlavha ko'k
        style({"backgroundColor": BLUE}, {**area, "endRowIndex": 1})
    else:
        reqs.append({"addBanding": {"bandedRange": {"range": area, "rowProperties": {
            "headerColor": BLUE, "firstBandColor": WHITE, "secondBandColor": LIGHT}}}})
    reqs.append({"setBasicFilter": {"filter": {"range": area}}})
    reqs.append({"updateSheetProperties": {"properties": {"sheetId": ws.id, "gridProperties": {"frozenRowCount": 1}},
                 "fields": "gridProperties.frozenRowCount"}})
    for i, name in enumerate(head):
        col = {"sheetId": ws.id, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1}
        props = {"pixelSize": widths[name], "hiddenByUser": False} if name in widths else {"hiddenByUser": True}
        reqs.append({"updateDimensionProperties": {"range": col, "properties": props, "fields": ",".join(props)}})
        if name in ("price", "jami", "narx", "summa", "Summa"):
            style({"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}},
                  {**area, "startRowIndex": 1, "startColumnIndex": i, "endColumnIndex": i + 1})
    return reqs

def get_meta():
    return {m["properties"]["sheetId"]: m for m in book().fetch_sheet_metadata()["sheets"]}

def tidy():
    """Ko'rinishni tartiblaydi."""
    tabs = {w.title: w for w in book().worksheets()}
    meta = get_meta()
    reqs = []
    for title in ("Orders", "Stock_Logs", "Requests"):
        if title in tabs:
            reqs.append({"updateSheetProperties": {"properties": {"sheetId": tabs[title].id, "hidden": True},
                                                   "fields": "hidden"}})
    for title, widths in WIDTHS.items():
        ws = tabs[title]
        head = ws.row_values(1)
        reqs += look(ws, meta, head, widths)
        m = meta.get(ws.id, {})
        if title == "Products":  # id va sarlavhani tahrirlashda ogohlantirish
            reqs += [{"deleteProtectedRange": {"protectedRangeId": p["protectedRangeId"]}}
                     for p in m.get("protectedRanges", [])]
            for rng in ({"startRowIndex": 0, "endRowIndex": 1},
                        {"startColumnIndex": head.index("id"), "endColumnIndex": head.index("id") + 1}):
                reqs.append({"addProtectedRange": {"protectedRange": {"range": {"sheetId": ws.id, **rng},
                             "warningOnly": True}}})
        if title in ("Products", "Buyurtmalar"):
            reqs += [{"deleteConditionalFormatRule": {"sheetId": ws.id, "index": 0}}] * len(m.get("conditionalFormats", []))
            colors, column = (COLORS, "holat") if title == "Buyurtmalar" else (STATUS, "status")
            k = head.index(column)
            if title == "Products":  # ro'yxatdan tanlanadi
                reqs.append({"setDataValidation": {"range": {"sheetId": ws.id, "startRowIndex": 1,
                    "startColumnIndex": k, "endColumnIndex": k + 1}, "rule": {"showCustomUi": True, "strict": True,
                    "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in STATUS]}}}})
            for text, (r, g, b) in colors.items():
                reqs.append({"addConditionalFormatRule": {"index": 0, "rule": {
                    "ranges": [{"sheetId": ws.id, "startRowIndex": 1, "startColumnIndex": k, "endColumnIndex": k + 1}],
                    "booleanRule": {"condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": text}]},
                                    "format": {"backgroundColor": {"red": r, "green": g, "blue": b}}}}}})
    if "Jami" in tabs: reqs.append({"deleteSheet": {"sheetId": tabs["Jami"].id}})
    book().batch_update({"requests": reqs})

def build_report(prods, sales, orders):
    """Hisobot va Mijozlar jadvallarini hisoblaydi (Google'ga murojaatsiz)."""
    stats = {p["name_short"]: {"unit": p["unit"], "qty": 0, "sum": 0, "p": p, "ask": 0, "who": set()}
             for p in prods if p["name_short"]}
    def item(name, unit):
        return stats.setdefault(name, {"unit": unit, "qty": 0, "sum": 0, "p": None, "ask": 0, "who": set()})
    for s in sales:
        t = item(s["tovar"], s["birlik"])
        t["qty"] += num(s["miqdor"]); t["sum"] += num(s["summa"])
    for o in orders:
        if o["holat"] == CANCEL: continue
        for i in json.loads(o["items_json"] or "[]"):
            if i.get("preorder"):
                t = item(i["name"], i["unit"])
                t["ask"] += i["qty"]; t["who"].add(o["user_id"])
    table = []
    for name, t in sorted(stats.items(), key=lambda x: -x[1]["sum"]):
        p = t["p"]
        table.append([name, t["qty"], t["sum"], num(p.get("stock", 0)) if p else "", left(p) if p else "",
                      t["ask"] or "", len(t["who"]) or "", t["unit"]])
    totals = (len({s["raqam"] for s in sales}), sum(num(s["summa"]) for s in sales))
    people = {}
    for o in orders:
        people.setdefault(str(o["user_id"]), []).append(o)
    clients = [["Mijoz", "Telefon", "Sana", "Buyurtma", "Tovarlar", "Summa", "Holat"]]
    for group in sorted(people.values(), key=lambda g: str(g[-1]["sana"]), reverse=True):
        for o in group:
            clients.append([o["mijoz"], str(o["telefon"]), o["sana"], o["raqam"], o["tovarlar"], num(o["jami"]), o["holat"]])
    return (totals, table), clients, {name: t["qty"] for name, t in stats.items()}

REPORTS = {
 "Mijozlar": {"Mijoz": 150, "Telefon": 130, "Sana": 140, "Buyurtma": 90, "Tovarlar": 420, "Summa": 120, "Holat": 120},
}

def hisobot(ws, meta, totals, table):
    """Hisobot varag'ini bitta so'rovda qaytadan chizadi."""
    m, sid = meta.get(ws.id, {}), ws.id
    pre = any(r[5] for r in table)
    head = ["Tovar", "Sotildi", "Summa", "Stock", "Qoldiq"] + (["Preorder miqdor", "Preorder mijoz"] if pre else [])
    n = len(head)
    def cell(v, fmt=None):
        c = _cell(v)
        if fmt: c["userEnteredFormat"] = fmt
        return c
    def num_fmt(pattern):
        return {"numberFormat": {"type": "NUMBER", "pattern": pattern}}
    big = {"textFormat": {"bold": True, "fontSize": 16}, "horizontalAlignment": "LEFT"}
    blue = {"backgroundColor": BLUE, "textFormat": {"bold": True, "foregroundColor": WHITE}, "wrapStrategy": "WRAP"}
    grid = [[cell("Jami zakaz"), cell(""), cell("Jami summa, so'm")],
            [cell(totals[0], big), cell(""), cell(totals[1], big | num_fmt("#,##0"))], [],
            [cell(h, blue) for h in head]]
    for r in table:
        qty = num_fmt(f'#,##0.## "{r[7]}"')
        row = [cell(r[0]), cell(r[1], qty), cell(r[2], num_fmt("#,##0")), cell(r[3], qty), cell(r[4], qty)]
        if pre: row += [cell(r[5], qty), cell(r[6])]
        grid.append(row)
    reqs = [{"deleteBanding": {"bandedRangeId": b["bandedRangeId"]}} for b in m.get("bandedRanges", [])]
    reqs += [{"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}}] * len(m.get("conditionalFormats", []))
    reqs += [{"clearBasicFilter": {"sheetId": sid}},
             {"updateCells": {"range": {"sheetId": sid}, "fields": "userEnteredValue,userEnteredFormat"}},
             {"updateSheetProperties": {"properties": {"sheetId": sid, "index": 0, "gridProperties": {"frozenRowCount": 0}},
                                        "fields": "index,gridProperties.frozenRowCount"}},
             {"updateCells": {"rows": [{"values": r} for r in grid], "fields": "userEnteredValue,userEnteredFormat",
                              "start": {"sheetId": sid, "rowIndex": 0, "columnIndex": 0}}},
             {"addConditionalFormatRule": {"index": 0, "rule": {  # qoldiq stockning 20% idan kam: qizil
                 "ranges": [{"sheetId": sid, "startRowIndex": 4, "startColumnIndex": 4, "endColumnIndex": 5}],
                 "booleanRule": {"condition": {"type": "CUSTOM_FORMULA",
                     "values": [{"userEnteredValue": "=($D5>0)*($E5*5<$D5)"}]},
                     "format": {"backgroundColor": {"red": 0.97, "green": 0.78, "blue": 0.78}}}}}}]
    for i, width in enumerate([320, 100, 130, 100, 100, 130, 130][:n]):
        reqs.append({"updateDimensionProperties": {"properties": {"pixelSize": width, "hiddenByUser": False},
            "fields": "pixelSize,hiddenByUser",
            "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1}}})
    book().batch_update({"requests": reqs})

def sort_sales():
    """Savdo: yangisi tepada, miqdor yonida birligi."""
    ws = sheet("Savdo")
    head = header("Savdo")
    book().batch_update({"requests": [{"sortRange": {"range": {"sheetId": ws.id, "startRowIndex": 1},
                         "sortSpecs": [{"dimensionIndex": head.index("sana"), "sortOrder": "DESCENDING"}]}}]})
    k = head.index("miqdor")
    reqs = [{"repeatCell": {"range": {"sheetId": ws.id, "startRowIndex": i, "endRowIndex": i + 1,
             "startColumnIndex": k, "endColumnIndex": k + 1}, "fields": "userEnteredFormat.numberFormat",
             "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": f'#,##0.## "{s["birlik"]}"'}}}}}
            for i, s in enumerate(rows("Savdo"), 1)]
    if reqs: book().batch_update({"requests": reqs})

def report(force=False):
    """Hisobot va Mijozlar varaqlarini, sotildi ustunini yangilaydi."""
    global dirty, _built
    if not (force or dirty or time.time() - _built > 300): return
    def f():
        prods, sales, orders = rows("Products"), rows("Savdo"), rows("Buyurtmalar")
        table, clients, sold = build_report(prods, sales, orders)
        tabs = {w.title: w for w in book().worksheets()}
        meta = get_meta()
        ws = tabs.get("Hisobot") or book().add_worksheet("Hisobot", 500, 10)
        hisobot(ws, meta, *table)
        ws = tabs.get("Mijozlar") or book().add_worksheet("Mijozlar", len(clients) + 100, len(clients[0]))
        if len(clients) > ws.row_count: ws.add_rows(len(clients) - ws.row_count + 100)
        ws.clear()
        ws.update(range_name="A1", values=clients)
        book().batch_update({"requests": look(ws, meta, clients[0], REPORTS["Mijozlar"])})
        sort_sales()
        pws, head, reqs = sheet("Products"), header("Products"), []
        for i, p in enumerate(prods, 1):
            qty = sold.get(p["name_short"], 0)
            if num(p["sotildi"]) != qty: reqs.append(_update(pws, i, head.index("sotildi"), qty))
            if is_pre(p) and num(p["stock"]) != num(p["stock_ishlatildi"]):  # preorder: qoldiq 0
                reqs.append(_update(pws, i, head.index("stock_ishlatildi"), num(p["stock"])))
            if str(p["qoldiq"]) == "" or num(p["qoldiq"]) != left(p):
                reqs.append(_update(pws, i, head.index("qoldiq"), left(p)))
        if reqs: book().batch_update({"requests": reqs})
    retry(f)
    dirty, _built = False, time.time()

def add_stock(product_id, qty):
    """Qaytaradi: yangi jami stock yoki None."""
    global dirty
    def f():
        for i, p in enumerate(rows("Products")):
            if str(p["id"]) == product_id:
                total = max(num(p["stock_ishlatildi"]), num(p["stock"]) + qty)
                sheet("Products").update_cell(i + 2, header("Products").index("stock") + 1, total)
                return total
    total = retry(f)
    products(fresh=True)
    dirty = True
    return total

def init():
    """Yetishmagan varaq va ustunlarni o'zi qo'shadi."""
    def f():
        repair()
        names = [w.title for w in book().worksheets()]
        for title, cols in HEADERS.items():
            if title not in names:
                ws = book().add_worksheet(title, 1000, 30)
                ws.update(range_name="A1", values=[cols.split()])
                ws.freeze(rows=1)
                continue
            ws = sheet(title)
            head = ws.row_values(1)
            miss = [c for c in cols.split() if c not in head]
            if miss:
                extra = len(head) + len(miss) - ws.col_count
                if extra > 0: ws.add_cols(extra)
                ws.update(range_name=gspread.utils.rowcol_to_a1(1, len(head) + 1), values=[miss])
    retry(f)
    retry(tidy)
    _tabs.clear()
    try: report(force=True)  # hisobot xatosi botni to'xtatmasin
    except Exception: logging.exception("Hisobot yangilanmadi")

def rows(title):
    """Sarlavhasi bo'sh ustunlar xalaqit bermaydi."""
    data = sheet(title).get_all_values(value_render_option="UNFORMATTED_VALUE")
    if not data: return []
    return [{h: v for h, v in zip(data[0], r) if h} for r in data[1:] if any(v != "" for v in r)]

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
            prods = rows("Products")
            col = header("Products").index("stock_ishlatildi")
            new = []
            for item in json.loads(order["items_json"]):
                new.append({"sana": now(), "raqam": oid, "product_id": item["id"], "tovar": item["name"],
                            "miqdor": item["qty"], "birlik": item["unit"], "narx": item["price"], "summa": item["sum"]})
                j = next((j for j, p in enumerate(prods) if str(p["id"]) == item["id"]), None)
                if j is not None and left(prods[j]) > 0:  # 0 bo'lsa 0 turadi
                    used = num(prods[j]["stock_ishlatildi"]) + min(item["qty"], left(prods[j]))
                    reqs.append(_update(pws, j + 1, col, used))
                    reqs.append(_update(pws, j + 1, header("Products").index("qoldiq"), num(prods[j]["stock"]) - used))
            shead = header("Savdo")
            reqs.append({"appendCells": {"sheetId": sws.id, "fields": "userEnteredValue",
                         "rows": [{"values": [_cell(r.get(h, "")) for h in shead]} for r in new]}})
        book().batch_update({"requests": reqs})
        global dirty
        dirty = True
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
