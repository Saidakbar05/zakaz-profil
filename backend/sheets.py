import hashlib, json, logging, re, threading, time, uuid
from datetime import datetime, timedelta, timezone
import gspread, requests
from . import config

HEADERS = {
 "Products": "id category name_short description price unit step_qty pack_info status photo_file_id photo_url sotildi stock qoldiq rasm",
 "Baza": "klient sana raqam mijoz telefon tovarlar jami holat user_id username items_json admin_id yangilandi admin_xabar yetkazish manzil tolov kalit mijoz_msg admin_msg chek taksi taksi_holat lokatsiya sorov sorov_msg xarita_manzil kuzatuv admin_chek_msg admin_chat korildi",
 "Sorovlar": "sana user_id mijoz telefon product_id tovar miqdor birlik",
 "Mavzular": "user_id mijoz chat_id thread_id kutish savol_msg",
}
NEW, OK, ROAD, DONE, CANCEL = "Yangi", "Tasdiqlandi", "Yo'lda", "Berildi", "Bekor qilindi"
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
 "Products": {"id": 40, "category": 220, "name_short": 210, "description": 360, "price": 100, "unit": 60,
              "step_qty": 70, "pack_info": 150, "status": 90, "stock": 90, "photo_url": 320, "rasm": 90},
 "Baza": {"klient": 250, "sana": 140, "raqam": 150, "tovarlar": 340, "jami": 110, "holat": 120,
                    "yetkazish": 120, "manzil": 260, "tolov": 130},
}
BLUE, WHITE = {"red": 0.11, "green": 0.21, "blue": 0.37}, {"red": 1, "green": 1, "blue": 1}
LIGHT = {"red": 0.89, "green": 0.93, "blue": 0.98}
COLORS = {"Yangi": (1, 0.93, 0.7), "Tasdiqlandi": (0.8, 0.89, 1), "Berildi": (0.83, 0.94, 0.82), "Yo'lda": (0.91, 0.84, 0.97),
          "Bekor qilindi": (0.97, 0.82, 0.82)}

def split_name(value):
    """"O'zbekcha / Original" -> (mijozga ko'rinadigan nom, original nom). "M10/M8" bo'linmaydi."""
    parts = re.split(r"\s+/\s*|\s*/\s+", str(value), maxsplit=1)
    return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""

def public(p):
    return split_name(p["name_short"])[0]

def is_pre(p):
    return str(p.get("status", "")).strip().lower() == "preorder"

STATUS = {"active": (0.83, 0.94, 0.82), "preorder": (1, 0.93, 0.6), "hidden": (0.97, 0.78, 0.78)}

def repair():
    """Bir martalik: eski jadvalni yangi ko'rinishga keltiradi."""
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
    if "Buyurtmalar" in tabs and "Baza" not in tabs and "raqam" in tabs["Buyurtmalar"].row_values(1):
        ws = tabs.pop("Buyurtmalar")  # bot ma'lumoti "Baza"da, "Buyurtmalar" endi admin ko'rinishi
        ws.update_title("Baza")
        tabs["Baza"] = ws
    if "Baza" in tabs and "klient" not in tabs["Baza"].row_values(1):  # birinchi ustun
        book().batch_update({"requests": [{"insertDimension": {"range": {"sheetId": tabs["Baza"].id,
            "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1}, "inheritFromBefore": False}}]})
        tabs["Baza"].update_acell("A1", "klient")
    old = [tabs[t] for t in ("Savdo", "Savdo_eski", "Mijozlar", "Orders", "Stock_Logs", "Requests") if t in tabs]  # ishlatilmaydi
    if old: book().batch_update({"requests": [{"deleteSheet": {"sheetId": w.id}} for w in old]})

def left(p):
    """Qoldiq = stock (jami kelgan) - sotilgan - band qilingan."""
    return 0 if is_pre(p) else max(0, num(p.get("stock", 0)) - num(p.get("sotildi", 0)) - num(p.get("band", 0)))

def reserved(orders):
    """Tasdiqlangan, lekin hali berilmagan zakazlar: {tovar id: miqdor}."""
    band = {}
    for o in orders:
        if o["holat"] not in (OK, ROAD): continue
        for i in json.loads(o["items_json"] or "[]"):
            band[str(i["id"])] = band.get(str(i["id"]), 0) + num(i["qty"])
    return band

def free_stock():
    """Stock - sotilgan - band: {tovar id: miqdor}. Band stockdan ko'p bo'lsa manfiy chiqadi,
    ko'rsatuvchi joy 0 ga tenglaydi. Preorder va stock yozilmagan tovar kirmaydi."""
    def f():
        orders = rows("Baza")
        gone = reserved(orders)
        for o in orders:
            if o["holat"] != DONE: continue
            for i in json.loads(o["items_json"] or "[]"):
                gone[str(i["id"])] = gone.get(str(i["id"]), 0) + num(i["qty"])
        return {str(p["id"]): num(p["stock"]) - num(gone.get(str(p["id"]), 0)) for p in rows("Products")
                if not is_pre(p) and str(p.get("stock", "")) != ""}
    return retry(f)

def look(ws, meta, head, widths):
    """Bitta varaqning dizayni: sarlavha, qatorlar rangi, filtr, ustun kengligi."""
    m = meta.get(ws.id, {})
    reqs = [{"deleteBanding": {"bandedRangeId": b["bandedRangeId"]}} for b in m.get("bandedRanges", [])]
    area = {"sheetId": ws.id, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": len(head)}
    def style(fmt, rng):
        reqs.append({"repeatCell": {"range": rng, "cell": {"userEnteredFormat": fmt},
                     "fields": f"userEnteredFormat({','.join(fmt)})"}})
    style({"verticalAlignment": "MIDDLE", "wrapStrategy": "CLIP" if "items_json" in head else "WRAP"},
          {**area, "startRowIndex": 1})
    style({"horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP",
           "textFormat": {"bold": True, "foregroundColor": WHITE}}, {**area, "endRowIndex": 1})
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
    for title in ("Baza", "Mavzular", "Sorovlar"):
        if title in tabs:
            reqs.append({"updateSheetProperties": {"properties": {"sheetId": tabs[title].id, "hidden": True},
                                                   "fields": "hidden"}})
    for title, widths in WIDTHS.items():
        ws = tabs[title]
        head = ws.row_values(1)
        reqs += look(ws, meta, head, widths)
        m = meta.get(ws.id, {})
        if title == "Baza":  # mijoz ustuni doim ko'rinib turadi
            reqs.append({"updateSheetProperties": {"properties": {"sheetId": ws.id,
                "gridProperties": {"frozenColumnCount": 1}}, "fields": "gridProperties.frozenColumnCount"}})
        if title == "Products":  # id, nom va rasm surganda joyida turadi
            reqs.append({"updateSheetProperties": {"properties": {"sheetId": ws.id,
                "gridProperties": {"frozenColumnCount": 3}}, "fields": "gridProperties.frozenColumnCount"}})
        if title == "Products":  # id va sarlavhani tahrirlashda ogohlantirish
            reqs += [{"deleteProtectedRange": {"protectedRangeId": p["protectedRangeId"]}}
                     for p in m.get("protectedRanges", [])]
            for rng in ({"startRowIndex": 0, "endRowIndex": 1},
                        {"startColumnIndex": head.index("id"), "endColumnIndex": head.index("id") + 1}):
                reqs.append({"addProtectedRange": {"protectedRange": {"range": {"sheetId": ws.id, **rng},
                             "warningOnly": True}}})
        if title in ("Products", "Baza"):
            reqs += [{"deleteConditionalFormatRule": {"sheetId": ws.id, "index": 0}}] * len(m.get("conditionalFormats", []))
            colors, column = (COLORS, "holat") if title == "Baza" else (STATUS, "status")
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

ALL = "Hamma mijozlar"
ANY = "Hamma holatlar"

def view():
    """"Buyurtmalar": mijozni tanlaydigan ko'rinish. Formulalar Baza'dan o'zi yangilanadi."""
    tabs = {w.title: w for w in book().worksheets()}
    ws = tabs.get("Buyurtmalar") or book().add_worksheet("Buyurtmalar", 2000, 11)
    head, sid = tabs["Baza"].row_values(1), ws.id
    m = get_meta().get(sid, {})
    last = re.sub(r"\d", "", gspread.utils.rowcol_to_a1(1, len(head)))
    data, names = f"Baza!$A$2:${last}", "Baza!$A$2:$A"
    def col(name):
        c = re.sub(r"\d", "", gspread.utils.rowcol_to_a1(1, head.index(name) + 1))
        return f"Baza!${c}$2:${c}"
    cols = "; ".join(str(head.index(c) + 1) for c in
                     ("sana", "raqam", "klient", "tovarlar", "jami", "holat", "tolov", "yetkazish", "manzil"))
    rows_ = (f'=IFERROR(LET(t; CHOOSECOLS(SORT(FILTER({data}; {names}<>""; ($A$1="{ALL}")+({names}=$A$1); ($A$2="{ANY}")+({col("holat")}=$A$2)'
             f'+({col("yetkazish")}=$A$2)+($A$2="O\'zi oladi")*({col("yetkazish")}="Olib ketadi")'
             f'+($A$2="Dostavka")*({col("yetkazish")}="Yetkaziladi")); '
             f'{head.index("sana") + 1}; FALSE); {cols}); '
             'HSTACK(ARRAYFORMULA(REGEXREPLACE(TO_TEXT(CHOOSECOLS(t; 1)); " .*$"; "")); '
             'CHOOSECOLS(t; 2; 3; 4; 5; 6; 7); '  # ekranda "Dostavka", Baza o'zgarmaydi
             'ARRAYFORMULA(SUBSTITUTE(CHOOSECOLS(t; 8); "Yetkaziladi"; "Dostavka")); CHOOSECOLS(t; 9))))')
    def at(row, col, value, fmt=None):
        key = "formulaValue" if value.startswith("=") else "stringValue"
        cell = {"userEnteredValue": {key: value}, "userEnteredFormat": fmt or {}}
        return {"updateCells": {"rows": [{"values": [cell]}], "fields": "userEnteredValue,userEnteredFormat",
                                "start": {"sheetId": sid, "rowIndex": row, "columnIndex": col}}}
    def area(r1, r2, c1, c2):
        return {"sheetId": sid, "startRowIndex": r1, "endRowIndex": r2, "startColumnIndex": c1, "endColumnIndex": c2}
    top_bg = {"red": 240 / 255, "green": 244 / 255, "blue": 249 / 255}  # 1-qator foni
    bold = {"textFormat": {"bold": True, "fontSize": 12}, "verticalAlignment": "MIDDLE"}
    blue = {"backgroundColor": BLUE, "textFormat": {"bold": True, "foregroundColor": WHITE}, "verticalAlignment": "MIDDLE"}
    reqs = [{"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}}] * len(m.get("conditionalFormats", []))
    reqs += [{"unmergeCells": {"range": {"sheetId": sid}}},
             {"updateCells": {"range": {"sheetId": sid}, "fields": "userEnteredValue,userEnteredFormat,dataValidation"}},
             {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 3}, "fields": "userEnteredFormat",
              "cell": {"userEnteredFormat": {"verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP"}}}},
             {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 3, "startColumnIndex": 4, "endColumnIndex": 5},
              "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}}},
              "fields": "userEnteredFormat.numberFormat"}},
             {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1}, "fields": "userEnteredFormat",
              "cell": {"userEnteredFormat": {"backgroundColor": top_bg}}}},
             {"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 1, "endRowIndex": 2}, "fields": "userEnteredFormat",
              "cell": {"userEnteredFormat": {"backgroundColor": WHITE}}}},
             at(0, 0, ALL, bold | {"backgroundColor": top_bg})]
    reqs += [at(2, i, t, blue) for i, t in enumerate(
        ("Sana", "Raqam", "Mijoz", "Tovarlar", "Summa", "Holat", "To'lov", "Yetkazish", "Manzil"))]
    reqs += [at(3, 0, rows_, {"verticalAlignment": "MIDDLE"}), at(0, 10, ALL),
             at(1, 10, f'=IFERROR(SORT(UNIQUE(FILTER({names}; {names}<>""))))'),
             {"mergeCells": {"range": area(0, 1, 0, 3), "mergeType": "MERGE_ALL"}},
             {"setDataValidation": {"range": area(0, 1, 0, 3), "rule": {"strict": True, "showCustomUi": True,
              "condition": {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": "=$K$1:$K"}]}}}},
             {"updateSheetProperties": {"properties": {"sheetId": tabs["Products"].id, "index": 0}, "fields": "index"}},
             {"updateSheetProperties": {"properties": {"sheetId": sid, "index": 1,
              "gridProperties": {"frozenRowCount": 3}}, "fields": "index,gridProperties.frozenRowCount"}}]
    for i, width in enumerate((110, 130, 230, 390, 110, 130, 110, 110, 240, 20, 250)):
        reqs.append({"updateDimensionProperties": {"properties": {"pixelSize": width, "hiddenByUser": i > 8},
            "fields": "pixelSize,hiddenByUser",
            "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1}}})
    for row, height in enumerate((44, 44, 30)):
        reqs.append({"updateDimensionProperties": {"properties": {"pixelSize": height}, "fields": "pixelSize",
            "range": {"sheetId": sid, "dimension": "ROWS", "startIndex": row, "endIndex": row + 1}}})
    reqs.append({"updateBorders": {"range": area(0, 3, 0, 9),  # eski ramkani olib tashlaydi
                 **{k: {"style": "NONE"} for k in ("top", "bottom", "left", "right")}}})
    sold = f'{col("holat")}="{DONE}"; ($A$1="{ALL}")+({names}=$A$1)'  # Hisobot bilan bir xil: faqat "Berildi"
    total = (f'="Sotildi: "&IFERROR(ROWS(FILTER({col("jami")}; {sold})); 0)&" ta zakaz      Jami pul: "&'
             f'TEXT(IFERROR(SUM(FILTER({col("jami")}; {sold})); 0); "#,##0")&" so\'m"')
    reqs += [at(0, 3, total, bold),
             {"repeatCell": {"range": area(0, 1, 3, 9), "fields": "userEnteredFormat.backgroundColor",
              "cell": {"userEnteredFormat": {"backgroundColor": top_bg}}}},
             {"mergeCells": {"range": area(0, 1, 3, 9), "mergeType": "MERGE_ALL"}},
             at(1, 0, ANY, bold),
             {"mergeCells": {"range": area(1, 2, 0, 3), "mergeType": "MERGE_ALL"}},
             {"setDataValidation": {"range": area(1, 2, 0, 3), "rule": {"strict": True, "showCustomUi": True,
              "condition": {"type": "ONE_OF_LIST",
                            "values": [{"userEnteredValue": v} for v in
                            (ANY, NEW, OK, ROAD, DONE, CANCEL, "O'zi oladi", "Dostavka")]}}}}]
    for row in (0, 1):  # tanlov tugmalari yirikroq
        reqs.append({"repeatCell": {"range": area(row, row + 1, 0, 3), "fields": "userEnteredFormat.textFormat.fontSize",
                     "cell": {"userEnteredFormat": {"textFormat": {"fontSize": 15}}}}})
    line = {"style": "SOLID", "color": {"red": 0.72, "green": 0.76, "blue": 0.82}}
    reqs.append({"updateBorders": {"range": {"sheetId": sid, "startRowIndex": 3, "startColumnIndex": 0,
                 "endColumnIndex": 9}, "bottom": line, "innerHorizontal": line}})
    for c1, c2 in ((0, 2), (5, 8)):  # sana, raqam, holat, to'lov, yetkazish o'rtada
        reqs.append({"repeatCell": {"range": {"sheetId": sid, "startRowIndex": 2, "startColumnIndex": c1,
            "endColumnIndex": c2}, "fields": "userEnteredFormat.horizontalAlignment",
            "cell": {"userEnteredFormat": {"horizontalAlignment": "CENTER"}}}})
    reqs.append({"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [{"sheetId": sid,
        "startRowIndex": 3, "startColumnIndex": 0, "endColumnIndex": 9}], "booleanRule": {  # navbatma-navbat fon
        "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": '=AND($B4<>""; ISEVEN(ROW()))'}]},
        "format": {"backgroundColor": top_bg}}}}})
    reqs.append({"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [{"sheetId": sid,
        "startRowIndex": 3, "startColumnIndex": 6, "endColumnIndex": 7}], "booleanRule": {
        "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": "To'landi"}]},
        "format": {"backgroundColor": dict(zip(("red", "green", "blue"), COLORS["Berildi"]))}}}}})
    for text, (r, g, b) in COLORS.items():
        reqs.append({"addConditionalFormatRule": {"index": 0, "rule": {"ranges": [{"sheetId": sid,
            "startRowIndex": 3, "startColumnIndex": 5, "endColumnIndex": 6}], "booleanRule": {
            "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": text}]},
            "format": {"backgroundColor": {"red": r, "green": g, "blue": b}}}}}})
    reqs += [{"deleteProtectedRange": {"protectedRangeId": x["protectedRangeId"]}} for x in m.get("protectedRanges", [])]
    reqs.append({"addProtectedRange": {"protectedRange": {"range": {"sheetId": sid}, "warningOnly": True,  # qulf
                 "unprotectedRanges": [area(0, 1, 0, 3), area(1, 2, 0, 3)]}}})  # ikkita tanlov ochiq
    book().batch_update({"requests": reqs})

def build_report(prods, orders, requests=()):
    """Hisobotni "Berildi" buyurtmalardan hisoblaydi (Google'ga murojaatsiz)."""
    sales = [{"raqam": o["raqam"], "id": i.get("id", ""), "tovar": i["name"], "birlik": i["unit"], "miqdor": i["qty"], "summa": i["sum"]}
             for o in orders if o["holat"] == DONE for i in json.loads(o["items_json"] or "[]")]
    # hisob tovar id bo'yicha: nom o'zgarsa ham eski sotuvlar yo'qolmaydi
    stats = {str(p["id"]): {"name": public(p), "unit": p["unit"], "qty": 0, "sum": 0, "p": p, "ask": 0, "who": set()}
             for p in prods if p["name_short"]}
    def item(pid, name, unit):  # ro'yxatdan o'chirilgan tovar nomi bilan qoladi
        return stats.setdefault(str(pid) if str(pid) in stats else f"?{name}",
                                {"name": name, "unit": unit, "qty": 0, "sum": 0, "p": None, "ask": 0, "who": set()})
    for s in sales:
        t = item(s["id"], s["tovar"], s["birlik"])
        t["qty"] += num(s["miqdor"]); t["sum"] += num(s["summa"])
    pre = []
    for r in requests:  # preorder so'rovlari: zakaz emas, faqat talab
        t = item(r.get("product_id", ""), r["tovar"], r["birlik"])
        t["ask"] += num(r["miqdor"]); t["who"].add(r["user_id"])
        pre.append({"tovar": r["tovar"], "mijoz": r["mijoz"], "telefon": str(r["telefon"]), "miqdor": num(r["miqdor"]),
                    "unit": r["birlik"], "sana": str(r["sana"])})
    pre.sort(key=lambda r: (r["tovar"], r["sana"]))
    band = reserved(orders)
    table = []
    for t in sorted(stats.values(), key=lambda t: -t["sum"]):
        p, name = t["p"], t["name"]
        table.append([name, t["qty"], t["sum"], num(p.get("stock", 0)) if p else "",
                      left(p | {"sotildi": t["qty"], "band": band.get(str(p["id"]), 0)}) if p else "",
                      t["ask"] or "", len(t["who"]) or "", t["unit"]])
    totals = (len({s["raqam"] for s in sales}), sum(num(s["summa"]) for s in sales))
    return (totals, table, pre), {pid: t["qty"] for pid, t in stats.items()}

def unit_fmt(v, unit):
    """96 m, 2.5 m (butun sonda ortiqcha vergul chiqmasin)."""
    return {"numberFormat": {"type": "NUMBER", "pattern": ('#,##0' if num(v) == int(num(v)) else '#,##0.##') + f' "{unit}"'}}

def hisobot(ws, meta, totals, table, waiting):
    """Hisobot varag'ini bitta so'rovda qaytadan chizadi."""
    m, sid = meta.get(ws.id, {}), ws.id
    pre = any(r[5] for r in table)
    head = ["Tovar", "Sotildi", "Stock", "Qoldiq"] + (["Preorder miqdor", "Preorder mijoz"] if pre else []) + ["Summa"]
    n = len(head)
    def cell(v, fmt=None):
        c = _cell(v)
        if fmt: c["userEnteredFormat"] = fmt
        return c
    def num_fmt(pattern):
        return {"numberFormat": {"type": "NUMBER", "pattern": pattern}}
    ORANGE, ORANGE_LIGHT, BROWN = {"red": 0.784, "green": 0.392, "blue": 0.102}, {"red": 0.992, "green": 0.922, "blue": 0.784}, {"red": 0.361, "green": 0.196, "blue": 0.000}
    GREEN, GREEN_LIGHT, DARK = {"red": 0.086, "green": 0.478, "blue": 0.424}, {"red": 0.898, "green": 0.949, "blue": 0.937}, {"red": 0.059, "green": 0.239, "blue": 0.212}
    MINT, SKY = {"red": 0.957, "green": 0.980, "blue": 0.973}, {"red": 0.933, "green": 0.957, "blue": 0.992}
    blue = {"backgroundColor": BLUE, "textFormat": {"bold": True, "foregroundColor": WHITE}, "wrapStrategy": "WRAP",
            "verticalAlignment": "MIDDLE"}
    center = {"horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE"}
    title = center | {"backgroundColor": BLUE, "textFormat": {"bold": True, "fontSize": 12, "foregroundColor": WHITE}}
    big = center | {"backgroundColor": SKY, "textFormat": {"bold": True, "fontSize": 24, "foregroundColor": BLUE}}
    rest = n - 2
    grid = [[cell("JAMI ZAKAZ", title), cell("JAMI SUMMA, SO'M", title)] + [cell("", title)] * rest,
            [cell(totals[0], big | num_fmt('#,##0 "ta"')), cell(totals[1], big | num_fmt("#,##0"))]
            + [cell("", big)] * rest, [],
            ]
    def band(color):
        return {"backgroundColor": color, "textFormat": {"bold": True, "fontSize": 13, "foregroundColor": WHITE}}
    def head_fmt(color, text):
        return {"backgroundColor": color, "textFormat": {"bold": True, "foregroundColor": text}, "wrapStrategy": "WRAP", "verticalAlignment": "MIDDLE"}
    sections = []  # (boshi, ustunlar, rang, oxiri)
    boxes = None
    if waiting:
        grid += [[], [cell("PREORDER SO'ROVLARI", band(ORANGE))] + [cell("", band(ORANGE))] * 6,
                 [cell(h, head_fmt(ORANGE_LIGHT, BROWN)) for h in ("Tovar", "Mijoz", "Telefon", "Miqdor", "Sana", "Vaqt", "O'chirilsinmi?")]]
        first = len(grid)
        sections.append((first - 2, 7, ORANGE))
        for r in waiting:
            grid.append([cell(r["tovar"]), cell(r["mijoz"]), cell(r["telefon"]),
                         cell(r["miqdor"], unit_fmt(r["miqdor"], r["unit"])), cell(r["sana"][:10]), cell(r["sana"][11:16]),
                         {"userEnteredValue": {"stringValue": "Yo'q"}, "dataValidation": {"strict": True, "showCustomUi": True,
                              "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": "Yo'q"},
                                                                              {"userEnteredValue": "Ha"}]}},
                          "userEnteredFormat": {"textFormat": {"bold": True, "foregroundColor": ORANGE}}}])
        sections[-1] += (len(grid),)
        boxes = {"sheetId": sid, "startRowIndex": first, "endRowIndex": len(grid),
                 "startColumnIndex": 9, "endColumnIndex": 10}
    if waiting: grid.append([])
    top = len(grid)
    grid.append([cell("TOVARLAR", band(GREEN))] + [cell("", band(GREEN))] * (n - 1))
    grid.append([cell(h, head_fmt(GREEN_LIGHT, DARK)) for h in head])
    start = len(grid)  # tovarlar jadvalining birinchi qatori
    for r in table:
        row = [cell(r[0]), cell(r[1], unit_fmt(r[1], r[7])), cell(r[3], unit_fmt(r[3], r[7])),
               cell(r[4], unit_fmt(r[4], r[7]))]
        if pre: row += [cell(r[5], unit_fmt(r[5], r[7])), cell(r[6])]
        row.append(cell(r[2], num_fmt("#,##0")))
        if (len(grid) - start) % 2:
            row = [c | {"userEnteredFormat": c.get("userEnteredFormat", {}) | {"backgroundColor": MINT}} for c in row]
        grid.append(row)
    sections.append((top, n, GREEN, len(grid)))
    for row in grid:  # tor ustunni qo'shish
        if row:
            gap = cell("") if row is grid[0] or row is grid[1] else {**row[0], "userEnteredValue": {"stringValue": ""}}
            gap.pop("dataValidation", None)
            row.insert(1, gap)
            row[:0] = [{}, {}]  # chapdagi 2 ta bo'sh ustun
    reqs = [{"deleteBanding": {"bandedRangeId": b["bandedRangeId"]}} for b in m.get("bandedRanges", [])]
    reqs += [{"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}}] * len(m.get("conditionalFormats", []))
    reqs += [{"clearBasicFilter": {"sheetId": sid}}, {"unmergeCells": {"range": {"sheetId": sid}}},
             {"updateCells": {"range": {"sheetId": sid}, "fields": "userEnteredValue,userEnteredFormat,dataValidation"}},
             {"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 0, "hideGridlines": True}},
                                        "fields": "gridProperties.frozenRowCount,gridProperties.hideGridlines"}},
             {"updateCells": {"rows": [{"values": r} for r in grid], "fields": "userEnteredValue,userEnteredFormat,dataValidation",
                              "start": {"sheetId": sid, "rowIndex": 0, "columnIndex": 0}}},
             {"addConditionalFormatRule": {"index": 0, "rule": {  # qoldiq stockning 20% idan kam: qizil
                 "ranges": [{"sheetId": sid, "startRowIndex": start, "endRowIndex": start + len(table),
                             "startColumnIndex": 6, "endColumnIndex": 7}],
                 "booleanRule": {"condition": {"type": "CUSTOM_FORMULA",
                     "values": [{"userEnteredValue": f"=(N($F{start + 1})>0)*(N($G{start + 1})*5<N($F{start + 1}))"}]},
                     "format": {"backgroundColor": {"red": 0.97, "green": 0.78, "blue": 0.78}}}}}}]
    reqs.append({"updateBorders": {"range": {"sheetId": sid},  # eski chiziqlarni o'chirish
                 **{k: {"style": "NONE"} for k in ("top", "bottom", "left", "right", "innerHorizontal", "innerVertical")}}})
    for first, width, color, end in sections:
        line, thin = {"style": "SOLID_THICK", "color": color}, {"style": "SOLID", "color": color}
        reqs.append({"updateBorders": {"range": {"sheetId": sid, "startRowIndex": first, "endRowIndex": end,
                     "startColumnIndex": 2, "endColumnIndex": width + 3}, "top": line, "bottom": line, "left": line,
                     "right": line, "innerHorizontal": thin, "innerVertical": thin}})
    navy = {"style": "SOLID_MEDIUM", "color": BLUE}
    for first, end in ((2, 3), (4, n + 3)):  # ikkita alohida kartochka
        reqs.append({"updateBorders": {"range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 2,
                     "startColumnIndex": first, "endColumnIndex": end}, "top": navy, "bottom": navy,
                     "left": navy, "right": navy}})
    for row, height in ((0, 30), (1, 56)):
        reqs.append({"mergeCells": {"mergeType": "MERGE_ALL", "range": {"sheetId": sid, "startRowIndex": row,
                     "endRowIndex": row + 1, "startColumnIndex": 4, "endColumnIndex": n + 3}}})
        reqs.append({"updateDimensionProperties": {"properties": {"pixelSize": height}, "fields": "pixelSize",
            "range": {"sheetId": sid, "dimension": "ROWS", "startIndex": row, "endIndex": row + 1}}})
    for first, width, color, end in sections:  # jadvallarda Tovar = A+B
        for row in range(first, end):
            reqs.append({"mergeCells": {"mergeType": "MERGE_ALL", "range": {"sheetId": sid, "startRowIndex": row,
                         "endRowIndex": row + 1, "startColumnIndex": 2, "endColumnIndex": 4}}})
    for i, width in enumerate([60, 60, 308, 12, 150, 130, 110, 130, 110, 130]):
        reqs.append({"updateDimensionProperties": {"properties": {"pixelSize": width, "hiddenByUser": False},
            "fields": "pixelSize,hiddenByUser",
            "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1}}})
    reqs += [{"deleteProtectedRange": {"protectedRangeId": x["protectedRangeId"]}} for x in m.get("protectedRanges", [])]
    guard = {"range": {"sheetId": sid}, "warningOnly": True}  # faqat Tozalash kataklari ochiq
    if boxes: guard["unprotectedRanges"] = [boxes]
    reqs.append({"addProtectedRange": {"protectedRange": guard}})
    book().batch_update({"requests": reqs})

def phone_key(v):
    """+998 91 847-33-34 va 918473334 bitta mijoz."""
    return re.sub(r"\D", "", str(v).removesuffix(".0"))[-9:]

def client_label(o):
    key = phone_key(o["telefon"])
    return f"{o['mijoz']} · {'+998' + key if len(key) == 9 else key}"

def group_orders(ws, orders):
    """Baza varag'ida har bir mijozning tarixi yonma-yon turadi (yangisi tepada)."""
    if not orders: return
    head = ws.row_values(1)
    col, date = head.index("klient"), head.index("sana")
    latest = {}  # bitta Telegram hisobiga bitta yozuv: oxirgi ism va telefon
    for o in sorted(orders, key=lambda o: str(o["sana"])):
        if str(o.get("user_id", "")) == "": continue  # bo'sh qatorga " · " yozilmasin
        latest[str(o["user_id"]).removesuffix(".0")] = client_label(o)
    data = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
    if len(data) < 2: return
    uid = head.index("user_id")
    labels = [[latest.get(str(r[uid]).removesuffix(".0"), "") if len(r) > uid else ""] for r in data[1:]]
    area = {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": len(data), "startColumnIndex": 0,
            "endColumnIndex": len(head)}
    book().batch_update({"requests": [
        {"updateCells": {"rows": [{"values": [_cell(v[0])]} for v in labels], "fields": "userEnteredValue",
                         "start": {"sheetId": ws.id, "rowIndex": 1, "columnIndex": col}}},
        {"sortRange": {"range": area, "sortSpecs": [{"dimensionIndex": col, "sortOrder": "ASCENDING"},
                                                    {"dimensionIndex": date, "sortOrder": "DESCENDING"}]}}]})
    names = ws.col_values(col + 1)[1:]
    none, thick = {"style": "NONE"}, {"style": "SOLID_MEDIUM", "color": BLUE}
    reqs = [{"updateBorders": {"range": area, "innerHorizontal": none, "bottom": none}}]
    for i, name in enumerate(names):  # mijozlar orasiga qalin chiziq
        if i and name != names[i - 1]:
            reqs.append({"updateBorders": {"range": {**area, "startRowIndex": i + 1, "endRowIndex": i + 2}, "top": thick}})
    book().batch_update({"requests": reqs})

def ticked(grid):
    """Preorder jadvalida "Ha" tanlangan qatorlar: (telefon, tovar, sana vaqt)."""
    found, on, off = set(), False, 0
    for r in grid:
        if "O'chirilsinmi?" in r: off = r.index("O'chirilsinmi?") - 7  # jadval chapdan necha ustun surilgan
        r = list(r)[off:] + [""] * 8
        if r[7] == "O'chirilsinmi?": on = True
        elif r[0] == "": on = False
        elif on and r[7] == "Ha": found.add((str(r[3]), str(r[0]), f"{r[5]} {r[6]}"))
    return found

def clear_requests(ws):
    """"Ha" tanlangan so'rovlarni o'chiradi. Qaytaradi: o'chirildimi."""
    marks = ticked(ws.get_all_values(value_render_option="UNFORMATTED_VALUE"))
    if not marks: return False
    db, data = sheet("Sorovlar"), rows("Sorovlar")
    for i in range(len(data) - 1, -1, -1):  # pastdan yuqoriga
        r = data[i]
        if (str(r["telefon"]), str(r["tovar"]), str(r["sana"])) in marks: db.delete_rows(i + 2)
    return True

def check_requests():
    if retry(lambda: clear_requests(sheet("Hisobot"))): report(force=True)

def add_request(data):
    """Bir mijozning bir tovarga so'rovi bitta: yangisi eskisining o'rniga yoziladi."""
    global dirty
    def f():
        ws, head = sheet("Sorovlar"), header("Sorovlar")
        values = [data.get(h, "") for h in head]
        for i, r in enumerate(rows("Sorovlar")):
            if str(r["user_id"]) == str(data["user_id"]) and str(r["product_id"]) == str(data["product_id"]):
                ws.update(range_name=f"A{i + 2}", values=[values])
                return
        ws.append_row(values, table_range="A1")
    retry(f)
    dirty = True

def report(force=False):
    """Hisobot varag'ini, sotildi va qoldiq ustunlarini yangilaydi."""
    global dirty, _built
    if not (force or dirty or time.time() - _built > 300): return
    def f():
        prods, orders = rows("Products"), rows("Baza")
        tabs = {w.title: w for w in book().worksheets()}
        ws = tabs.get("Hisobot") or book().add_worksheet("Hisobot", 500, 10)
        if "Hisobot" in tabs: clear_requests(ws)
        table, sold = build_report(prods, orders, rows("Sorovlar"))
        meta = get_meta()
        need = len(table[1]) + len(table[2]) + 20
        if need > ws.row_count: ws.add_rows(need - ws.row_count + 100)
        if ws.col_count < 10: ws.add_cols(10 - ws.col_count)
        hisobot(ws, meta, *table)
        pws, head, reqs = sheet("Products"), header("Products"), []
        for i, p in enumerate(prods, 1):
            qty = sold.get(str(p["id"]), 0)
            if num(p["sotildi"]) != qty: reqs.append(_update(pws, i, head.index("sotildi"), qty))
            now_left = left(p | {"sotildi": qty, "band": reserved(orders).get(str(p["id"]), 0)})
            if str(p["qoldiq"]) == "" or num(p["qoldiq"]) != now_left:
                reqs.append(_update(pws, i, head.index("qoldiq"), now_left))
        if reqs: book().batch_update({"requests": reqs})
        group_orders(sheet("Baza"), orders)
        try: pictures()
        except Exception: logging.exception("Rasm ustuni yozilmadi")
    retry(f)
    dirty, _built = False, time.time()

def add_stock(product_id, qty):
    """Qaytaradi: yangi jami stock yoki None."""
    global dirty
    def f():
        for i, p in enumerate(rows("Products")):
            if str(p["id"]) == product_id:
                total = max(0, num(p["stock"]) + qty)
                sheet("Products").update_cell(i + 2, header("Products").index("stock") + 1, total)
                return total
    total = retry(f)
    products(fresh=True)
    dirty = True
    return total

def picture_url(p):
    """Jadvaldagi IMAGE uchun havola. Rasm almashsa "v" o'zgaradi, Google eskisini keshdan olmaydi."""
    urls = photo_urls(p)
    if urls and "//ibb.co/" not in urls[0]: return urls[0]
    v = hashlib.sha256(f"{p.get('photo_url', '')}|{p.get('photo_file_id', '')}".encode()).hexdigest()[:8]
    return f"{config.WEBAPP_URL}/img/{p['id']}?v={v}"

def pictures():
    """Products'dagi "rasm" ustuni: havola ochilmasdan katakda rasm ko'rinadi."""
    _tabs.pop("Products", None)
    ws = sheet("Products")
    head = ws.row_values(1)
    sid, reqs = ws.id, []
    for column, after in (("name_short", "id"), ("rasm", "name_short"), ("category", "rasm")):  # ustunlar tartibi
        k, at = head.index(column), head.index(after) + 1
        if k == at: continue
        book().batch_update({"requests": [{"moveDimension": {"source": {"sheetId": sid, "dimension": "COLUMNS",
                             "startIndex": k, "endIndex": k + 1}, "destinationIndex": at}}]})
        head = ws.row_values(1)
    k = head.index("rasm")
    now_ = ws.get_all_values(value_render_option="FORMULA")[1:]
    for n, r in enumerate(now_, 1):
        p = {h: v for h, v in zip(head, r) if h}
        if str(p.get("id", "")) == "": continue
        if isinstance(p["id"], float) and p["id"].is_integer(): p["id"] = int(p["id"])
        formula = f'=IMAGE("{picture_url(p).replace(chr(34), "%22")}")'
        if p.get("rasm", "") == formula: continue
        reqs.append({"updateCells": {"rows": [{"values": [{"userEnteredValue": {"formulaValue": formula}}]}],
                     "fields": "userEnteredValue", "start": {"sheetId": sid, "rowIndex": n, "columnIndex": k}}})
        reqs.append({"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "ROWS",
                     "startIndex": n, "endIndex": n + 1}, "properties": {"pixelSize": 90}, "fields": "pixelSize"}})
    if reqs: book().batch_update({"requests": reqs})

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
    try: retry(pictures)  # rasm xatosi botni to'xtatmasin
    except Exception: logging.exception("Rasm ustuni yozilmadi")
    retry(tidy)
    try: retry(view)  # ko'rinish xatosi ham botni to'xtatmasin
    except Exception: logging.exception("Buyurtmalar varag'i chizilmadi")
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
    return sorted(retry(lambda: rows("Baza")), key=lambda o: str(o["sana"]))

def append(title, data):
    global dirty
    if title == "Baza": dirty = True  # yangi qator mijozi yoniga tushishi kerak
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
        data = rows("Baza")
        i = next((i for i, o in enumerate(data) if str(o["raqam"]) == oid), None)
        if i is None: return None, "Buyurtma topilmadi"
        order = data[i]
        if order["holat"] not in allowed: return None, f"Allaqachon: {order['holat']}"
        if check and (err := check(order)): return None, err
        upd = {"holat": status, "admin_id": admin_id, "yangilandi": now(), **(extra or {})}
        ows, head = sheet("Baza"), header("Baza")
        reqs = [_update(ows, i + 1, head.index(k), v) for k, v in upd.items()]
        book().batch_update({"requests": reqs})
        global dirty
        dirty = True
        return order | upd, ""
    return retry(f)

def update(oid, values):
    def f():
        for i, o in enumerate(rows("Baza")):
            if str(o["raqam"]) == oid:
                ws, head = sheet("Baza"), header("Baza")
                book().batch_update({"requests": [_update(ws, i + 1, head.index(k), v) for k, v in values.items()]})
                return
    retry(f)

def photo_ids(p):
    return [x for x in str(p.get("photo_file_id", "")).split(",") if x]

def photo_urls(p):
    """"photo_url" katagidagi havolalar (vergul yoki yangi qator bilan), 10 tagacha."""
    found = []
    for url in re.split(r"[\s,]+", str(p.get("photo_url", ""))):
        if not url.startswith(("https://", "http://")): continue
        drive = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:[^#]*&)?id=)([\w-]+)", url)
        found.append(f"https://drive.google.com/thumbnail?id={drive[1]}&sz=w1600" if drive else url)
    return found[:10]

def from_bot(p):
    """Oxirgi rasm bot orqali qo'yilganmi (photo_url katagida "bot")."""
    return str(p.get("photo_url", "")).strip() == "bot" and bool(photo_ids(p))

def add_photo(product_id, file_id):
    """Rasm qo'shadi. Qaytaradi: rasmlar soni; 0 - limit to'lgan; None - id topilmadi."""
    def f():
        for i, p in enumerate(rows("Products")):
            if str(p["id"]) == product_id:
                new = str(p.get("photo_url", "")).strip() != "bot"  # birinchi rasm eskilarining o'rniga tushadi
                ids = [] if new else photo_ids(p)
                if file_id not in ids:
                    if len(ids) >= 10: return 0
                    ids.append(file_id)
                    ws, head = sheet("Products"), header("Products")
                    book().batch_update({"requests": [
                        _update(ws, i + 1, head.index("photo_file_id"), ",".join(ids)),
                        _update(ws, i + 1, head.index("photo_url"), "bot")]})
                return len(ids)
    global dirty
    count = retry(f)
    dirty = True  # "rasm" ustuni ham yangilansin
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
