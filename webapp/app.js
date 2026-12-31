const tg = Telegram.WebApp; tg.ready(); tg.expand(); if (tg.isVersionAtLeast("7.7")) tg.disableVerticalSwipes();
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const money = v => Number(v).toLocaleString("ru-RU") + " so'm";
let products = [], cart = {}, cat = "", view = "home", phone = "", mode = "pickup", address = "", point = null, placeName = "", autoMark = "", map, marker, searchTimer, results = [], orderId;
try { cart = JSON.parse(localStorage.getItem("cart")) || {}; } catch {}

let toastTimer;
function toast(text, ms = 5000) {
  let t = $("#toast");
  if (!t) { t = document.body.appendChild(document.createElement("div")); t.id = "toast"; }
  t.textContent = text; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.hidden = true, ms);
}
try {  // oxirgi yetkazilgan manzil
  const last = JSON.parse(localStorage.getItem("place"));
  if (last?.point) point = last.point;  // faqat nuqta saqlanadi
} catch {}
async function api(url, opts = {}) {
  const r = await fetch(url, {...opts, headers: {...opts.headers, "X-Init-Data": tg.initData}});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(typeof data.detail === "string" ? data.detail : "Ma'lumotlarni tekshirib, qayta urinib ko'ring");
  return data;
}
const byId = id => products.find(p => String(p.id) === id);
const step = p => Number(p.step_qty) || 1;
const fit = (p, q) => Math.min(999999, Math.max(0, Math.round((Number(q) || 0) / step(p)) * step(p)));
const CATS = {1: "Mahkamlash vositalari", 2: "Tayanch oyoqchalar", 3: "Yashirin petlyalar"};
const group = p => CATS[parseInt(p.category)] || String(p.category).split(":")[0];
const save = () => { orderId = null; try { localStorage.setItem("cart", JSON.stringify(cart)); } catch {} };
const img = (p, n) => `style="background-image:url('/img/${encodeURIComponent(p.id)}?n=${n}&v=${p.v}')"`;
const pic = p => `<div class="pic" data-a="info" data-id="${esc(p.id)}" ${img(p, 0)}></div>`;
const gallery = p => p.photos > 1
  ? `<div class="gallery">${Array.from({length: p.photos}, (_, n) => `<div class="pic" ${img(p, n)}></div>`).join("")}</div>
    <small>${p.photos} ta rasm, chapga suring</small>`
  : `<div class="pic" ${img(p, 0)}></div>`;
const price = p => `<div><span class="price">${money(p.price)}</span> <small>/ ${esc(p.unit)}</small></div>`;
const stepper = id => `<div class="step"><button data-a="qty" data-id="${esc(id)}" data-d="-1">−</button><input type="number" data-id="${esc(id)}" value="${cart[id]}"><button data-a="qty" data-id="${esc(id)}" data-d="1">+</button><small>${esc(byId(id).unit)}</small></div>`;
const action = p => p.preorder ? `<button class="main ask" data-a="ask" data-id="${esc(p.id)}"><span>Oldindan buyurtma</span><span>So'rov yuborish</span></button>` : cart[p.id] ? stepper(String(p.id)) : `<button class="main" data-a="add" data-id="${esc(p.id)}">Savatga</button>`;

function screen(name, html) {
  view = name;
  $("#view").innerHTML = html;
  $("#filters").hidden = name !== "home";
  document.querySelectorAll("#bar button").forEach(b => b.classList.toggle("on", b.dataset.a === (name === "checkout" ? "cart" : name)));
  const n = Object.keys(cart).length;
  $("#count").hidden = !n; $("#count").textContent = n;
  $("#buy").hidden = !n || !["home", "info", "cart"].includes(name);
  $("#buy").dataset.a = name === "cart" ? "checkout" : "cart";
  $("#buy").textContent = `${name === "cart" ? "Davom etish" : "Buyurtma berish"} · ${money(total())} →`;
  if (tg.isVersionAtLeast("6.1")) tg.BackButton[name === "home" ? "hide" : "show"]();
}
function home() {
  $("#tabs").innerHTML = ["", ...new Set(products.map(group))].map(c =>
    `<button data-a="cat" data-id="${esc(c)}" class="${c === cat ? "on" : ""}">${esc(c || "Hammasi")}</button>`).join("");
  const s = $("#search").value.toLowerCase();
  const list = products.filter(p => (!cat || group(p) === cat) && `${p.name_short} ${p.description}`.toLowerCase().includes(s));
  screen("home", list.length ? `<div id="grid">${list.map(p => `<div class="card">${pic(p)}<b data-a="info" data-id="${esc(p.id)}">${esc(p.name_short)}</b>
    ${price(p)}${action(p)}</div>`).join("")}</div>` : `<p class="empty">Mahsulot topilmadi</p>`);
}
function info(id) {
  const p = byId(id);
  screen("info", `<div class="box">${gallery(p)}<h3>${esc(p.name_short)}</h3>${price(p)}
    <div style="white-space:pre-line">${esc(p.description)}</div><small>${esc(p.pack_info)}</small>
    ${action(p)}</div>`);
}
const total = () => Object.keys(cart).reduce((t, id) => t + byId(id).price * cart[id], 0);
function basket() {
  const ids = Object.keys(cart);
  if (!ids.length) return screen("cart", `<p class="empty">Savat bo'sh</p>`);
  screen("cart", ids.map(id => `<div class="row">${pic(byId(id))}<div class="info">
    <div class="top"><b>${esc(byId(id).name_short)}</b><button data-a="remove" data-id="${esc(id)}">✕</button></div>
    <div class="top">${stepper(id)}<span class="sum">${money(byId(id).price * cart[id])}</span></div></div></div>`).join(""));
}
const hasPhone = () => phone.replace(/\D/g, "").length >= 9;
function checkout() {
  if (!Object.keys(cart).length) return basket();
  screen("checkout", `<div class="box">
    <div class="seg">${[["pickup", "O'zim olib ketaman"], ["delivery", "Taksida yuborish"]].map(([k, t]) =>
      `<button data-a="mode" data-id="${k}" class="${mode === k ? "on" : ""}">${t}</button>`).join("")}</div>
    ${mode === "delivery" ? `<textarea id="q" class="field" rows="2" maxlength="300" placeholder="Aniq manzilni kiriting:&#10;tuman, ko‘cha, uy raqami, podyezd">${esc(address)}</textarea>
    <div id="sug"></div><div id="map"></div>
    <button class="outline" data-a="locate">📍 Turgan joyim</button>
    <div class="note">ℹ️ Uy raqami noto'g'ri chiqsa, yuqoridagi maydonda to'g'rilang.<br><br>🚕 Taksi haqini haydovchiga o'zingiz to'laysiz.</div>` : ""}
    <input id="phone" type="tel" placeholder="Telefon raqamingiz (majburiy)" required value="${esc(phone)}">
    <button class="outline" data-a="contact" id="tgphone" ${hasPhone() ? "hidden" : ""}>Raqamni Telegramdan olish</button>
    <div>Jami: <span class="price">${money(total())}</span></div>
    <button class="main" data-a="order">Buyurtma berish</button></div>`);
  showMap();
}
let askId;
function ask(id) {
  const p = byId(id); askId = id;
  screen("ask", `<div class="row">${pic(p)}<div class="info">
    <div class="top"><b>${esc(p.name_short)}</b></div>
    <div class="top"><div class="step"><button data-a="askstep" data-d="-1">−</button><input id="askqty" type="text" inputmode="decimal" value="${step(p)}"><button data-a="askstep" data-d="1">+</button></div><span class="sum" id="asksum">${money(p.price * step(p))}</span></div></div></div>
    <div class="box">
    <small>Bu faqat so'rov (to'lov qilinmaydi).</small>
    ${step(p) >= 2 ? `<small>Faqat ${step(p)} ${esc(p.unit)} dan sotiladi</small>` : ""}
    <input id="phone" type="tel" placeholder="Telefon raqamingiz (majburiy)" value="${esc(phone)}">
    <button class="outline" data-a="contact" id="tgphone" ${hasPhone() ? "hidden" : ""}>Raqamni Telegramdan olish</button>
    <button class="main" data-a="send">So'rov yuborish</button></div>`);
}
const askSum = () => $("#asksum").textContent = money(byId(askId).price * (Number($("#askqty").value.replace(",", ".")) || 0));
// Yandex kalitlari. USE_YANDEX_ADDRESS = false qilinsa, manzil qidiruvi bepul OpenStreetMap'ga o'tadi.
const USE_YANDEX_ADDRESS = true;
const GEOCODER_KEY = "e25c40d8-a82b-4bf5-8a86-d440a4515d00", SUGGEST_KEY = "49ca6de5-e21b-475e-8ed0-ea09ebca2208";
const json = async url => { const r = await fetch(url); if (!r.ok) throw Error(r.status); return r.json(); };
let yandexError = "";

function fromYandex(data) {
  const g = data.response.GeoObjectCollection.featureMember[0]?.GeoObject;
  if (!g) return null;
  const a = g.metaDataProperty.GeocoderMetaData.Address, part = k => a.Components.find(c => c.kind === k)?.name;
  const road = [part("street") || part("district"), part("house")].filter(Boolean).join(" ");
  const [lon, lat] = g.Point.pos.split(" ").map(Number);
  return {at: [lat, lon], house: !!part("house"), name: part("house") ? [road, a.postal_code, part("locality")].filter(Boolean).join(", ") : a.formatted};
}
function fromOsm({geometry, properties: p}) {
  const [lon, lat] = geometry.coordinates, road = p.street ? `${p.street} ${p.housenumber || ""}`.trim() : p.name || p.district;
  return {at: [lat, lon], house: !!p.housenumber, title: p.name || "",
    name: [road, p.postcode, p.city || p.county].filter(Boolean).join(", "),
    mark: p.street && p.name && p.name !== p.street ? p.name : ""};
}
const yandexGeocode = q => json(`https://geocode-maps.yandex.ru/v1/?apikey=${GEOCODER_KEY}&format=json&lang=uz_UZ&results=1&${q}`).then(fromYandex);
// Xaritaning ichki qidiruvi (JavaScript API)
const reason = e => e?.message || e?.statusText || String(e);
const ready = () => new Promise((ok, no) => window.ymaps ? ymaps.ready(ok) : no(Error("xarita yuklanmadi")));
async function mapGeocode(query, options) {
  await ready();
  const g = (await ymaps.geocode(query, {results: 1, ...options})).geoObjects.get(0);
  if (!g) return null;
  const a = g.properties.get("metaDataProperty.GeocoderMetaData.Address"), part = k => a.Components.find(c => c.kind === k)?.name;
  const road = [part("street") || part("district"), part("house")].filter(Boolean).join(" ");
  return {at: g.geometry.getCoordinates(), house: !!part("house"), name: part("house") ? [road, a.postal_code, part("locality")].filter(Boolean).join(", ") : a.formatted};
}
async function reverse([lat, lon]) {
  if (USE_YANDEX_ADDRESS) {
    try { const r = await yandexGeocode(`geocode=${lon},${lat}&kind=house`); if (r) return r; } catch (e) { yandexError = `Yandex manzil: ${reason(e)}`; }
    try { const r = await mapGeocode([lat, lon], {kind: "house"}); if (r) return r; } catch (e) { yandexError += ` ${reason(e)}`; }
  }
  const f = (await json(`https://photon.komoot.io/reverse?lang=default&lat=${lat}&lon=${lon}`)).features[0];
  return f && fromOsm(f);
}
// "Kurslar · Toshkent, Bunyodkor shoh ko'chasi, 3" -> "Bunyodkor shoh ko'chasi 3, Toshkent"
function tidy(subtitle = "") {
  const text = subtitle.split(/[·•∙]/)[1]?.trim();
  if (!text) return "";
  let parts = text.split(",").map(x => x.trim()), city = "";
  if (/^(Toshkent|Ташкент)$/i.test(parts[0])) city = parts.shift();
  if (parts.length > 1 && /^\d+\S*$/.test(parts.at(-1))) {
    const house = parts.pop();
    parts.push(`${parts.pop()} ${house}`);
    parts = [parts.at(-1)];  // ko'cha va uy bor, tuman shart emas
  }
  return [...parts, city].filter(Boolean).join(", ");
}
async function suggest(text) {
  yandexError = "";
  if (USE_YANDEX_ADDRESS) {
    try {  // o'zbekcha variantlar
      const d = await json(`https://suggest-maps.yandex.ru/v1/suggest?apikey=${SUGGEST_KEY}&text=${encodeURIComponent(text)}&lang=uz&ll=69.28,41.31&spn=1.5,1.5&results=5&print_address=1&attrs=uri`);
      const found = (d.results || []).filter(x => x.uri).map(x => ({label: [x.title.text, x.subtitle?.text].filter(Boolean).join(", "), title: x.title.text, addr: tidy(x.subtitle?.text), uri: x.uri}));
      if (found.length) return found;
    } catch (e) { yandexError = `Yandex o'zbekcha qidiruvi: ${reason(e)}`; }
    try {
      await ready();
      const found = await ymaps.suggest(text, {results: 5, boundedBy: [[40.9, 68.9], [41.6, 69.7]]});
      if (found.length) return found.map(x => ({label: x.displayName, title: x.displayName.split(",")[0], value: x.value}));
    } catch (e) { yandexError += ` ${reason(e)}`; }
  }
  const d = await json(`https://photon.komoot.io/api/?q=${encodeURIComponent(text)}&lat=41.31&lon=69.28&limit=5&lang=default&bbox=55.9,37.1,73.2,45.6`);
  return d.features.map(f => { const r = fromOsm(f); return {label: [r.mark, r.name].filter(Boolean).join(", "), found: r}; });
}

function setName(name, mark = "") {
  placeName = name.slice(0, 200); autoMark = mark; address = mark ? `${placeName}, ${mark}` : placeName;
  if ($("#q")) $("#q").value = address;
}
// To'la qizil pin, uchi tanlangan nuqtada turadi
const PIN = "data:image/svg+xml," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="34" height="44" viewBox="0 0 34 44"><path d="M17 1C8 1 1 8 1 17c0 11 16 26 16 26s16-15 16-26C33 8 26 1 17 1z" fill="#e11d2a" stroke="#fff" stroke-width="2"/></svg>');
function pin(zoom) {
  if (!map || !point) return;
  if (marker) marker.geometry.setCoordinates(point);
  else { marker = new ymaps.Placemark(point, {}, {iconLayout: "default#image", iconImageHref: PIN, iconImageSize: [34, 44], iconImageOffset: [-17, -43]}); map.geoObjects.add(marker); }
  if (zoom) map.setCenter(point, 17);
}
function place(at, zoom, name, mark) {
  point = at; orderId = null; pin(zoom);
  if (name !== undefined) return setName(name, mark);
  setName(`${at[0].toFixed(5)}, ${at[1].toFixed(5)}`);
  reverse(at).then(r => { if (r && point === at) setName(r.name, r.mark); }).catch(() => {});
}
function search(text) {
  clearTimeout(searchTimer);
  address = text; orderId = null;
  if (point && placeName && text.startsWith(placeName)) return $("#sug").innerHTML = "";  // tanlangan joyga uy/podyezd qo'shildi
  if (!(point && placeName && text.includes(placeName.split(/[ ,]/)[0]))) {  // shunchaki to'g'rilash emas
    point = null; placeName = "";
    if (marker) { map.geoObjects.remove(marker); marker = null; }
  }
  if (text.trim().length < 3) return $("#sug").innerHTML = "";
  searchTimer = setTimeout(async () => {
    try {
      const found = await suggest(text);
      if ($("#q")?.value !== text) return;
      $("#sug").innerHTML = (results = found).map((f, i) => `<button data-a="pick" data-id="${i}">${esc(f.label)}</button>`).join("")
        || "<small>Topilmadi. Xaritada o'zingiz belgilang.</small>";
      if (yandexError) $("#sug").innerHTML += `<small>${esc(yandexError)}</small>`;
    } catch { $("#sug").innerHTML = "<small>Qidiruv ishlamadi. Xaritada belgilang.</small>"; }
  }, 600);
}
function showMap() {
  if (map) { map.destroy(); map = marker = null; }
  const box = $("#map");
  if (!box) return;
  if (!window.ymaps) return box.textContent = "Xarita yuklanmadi. Internetni tekshirib, ilovani qayta oching.";
  ymaps.ready(() => {
    if (map || $("#map") !== box) return;
    map = new ymaps.Map(box, {center: point || [41.311, 69.279], zoom: point ? 17 : 13, controls: ["zoomControl"]}, {suppressMapOpenBlock: true, yandexMapDisablePoiInteractivity: true});
    map.events.add("click", e => { $("#sug").innerHTML = ""; place(e.get("coords")); });
    pin();
    if (point && !placeName) place(point);
  });
}
// Mijoz manzilni o'zi to'g'rilagan bo'lsa, o'sha matn ketadi
const sent = () => address.startsWith(placeName)
  ? {place: placeName, address: address.slice(placeName.length).replace(/^[\s,]+/, "")}
  : {place: address.slice(0, 300), address: address.slice(0, 300)};
async function orders() {
  const names = {"Yangi": "⏳ Kutilmoqda", "Tasdiqlandi": "✅ Tasdiqlandi", "Yo'lda": "🚕 Yo'lda", "Berildi": "✅ Yakunlandi", "Bekor qilindi": "❌ Bekor qilindi"};
  const list = await api("/api/orders");
  screen("orders", `<p><small>💬 Bog'lanmoqchi bo'lsangiz, bot chatiga yozing.</small></p>` + list.map(o => `<div class="box"><b>${esc(names[o.holat] || o.holat)}</b><small>${esc(o.raqam)}, ${esc(o.sana)}</small>
    <div style="white-space:pre-line">${esc(o.tovarlar)}</div><span class="price">${money(o.jami)}</span><small>${o.yetkazish === "Yetkaziladi" ? "Taksida yuboriladi" : "O'zim olib ketaman"}${o.tolov ? ` · To'lov: ${esc(o.tolov)}` : ""}</small></div>`).join("") || `<p class="empty">Hali buyurtma yo'q</p>`);
}
async function refresh() {
  products = await api("/api/products");
  for (const id in cart) { const p = byId(id), q = p && !p.preorder ? fit(p, cart[id]) : 0; if (q) cart[id] = q; else delete cart[id]; }
}
function setQty(id, q) {
  const n = fit(byId(id), q);
  if (n) cart[id] = n; else delete cart[id];
  save();
  if (view === "home") return home();
  if (view === "info") return info(id);
  basket();
}
const actions = {
  home, info, orders, cart: basket, checkout, ask,
  askstep: (id, d) => { const p = byId(askId); $("#askqty").value = Math.max(step(p), fit(p, Number($("#askqty").value) + d * step(p))); askSum(); },
  send: async () => {
    const p = byId(askId), qty = Number($("#askqty").value.replace(",", "."));
    phone = $("#phone").value.trim();
    if (!(qty > 0) || Math.abs(qty / step(p) - Math.round(qty / step(p))) > 1e-6) throw Error(`Miqdorni yozing (${step(p)} ga karrali)`);
    if (!hasPhone()) throw Error("Telefon raqamingizni yozing (majburiy)");
    await api("/api/requests", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({product_id: askId, qty, phone})});
    home(); toast("✅ So'rovingiz qabul qilindi");
  },
  remove: id => { delete cart[id]; save(); basket(); },
  cat: id => { cat = id; home(); },
  add: id => { cart[id] = fit(byId(id), step(byId(id))); save(); tg.HapticFeedback?.impactOccurred("light"); view === "info" ? info(id) : home(); },
  qty: (id, d) => setQty(id, cart[id] + d * step(byId(id))),
  mode: id => { mode = id; orderId = null; checkout(); },
  locate: () => new Promise(done => {
    const fail = () => { toast("Joylashuv olinmadi. Xaritada o'zingiz belgilang."); done(); };
    if (!navigator.geolocation) return fail();
    navigator.geolocation.getCurrentPosition(p => { place([p.coords.latitude, p.coords.longitude], true); done(); },
      fail, {enableHighAccuracy: true, timeout: 10000});
  }),
  pick: async id => {
    const f = results[id];
    let r = f.found;
    if (!r && f.uri) r = await yandexGeocode(`uri=${encodeURIComponent(f.uri)}`).catch(() => null);
    if (!r) r = await mapGeocode(f.value || f.label).catch(() => null);
    if (!r) throw Error("Bu joy topilmadi. Xaritada belgilang.");
    let full = f.addr ? {name: f.addr, house: /\d/.test(f.addr)} : r;  // ro'yxatda ko'ringan manzil ustun
    if (!full.house) {  // uy raqami yo'q: nuqtadan qayta so'raymiz, topilmasa tanlangan nom qoladi
      const back = await reverse(r.at).catch(() => null);
      if (back?.house) full = back;
    }
    const title = f.title || r.mark || r.title || "";
    const mark = f.found && full === r ? r.mark : full.name.toLowerCase().includes(title.toLowerCase()) ? "" : title;
    $("#sug").innerHTML = ""; place(r.at, true, full.name, mark);
  },
  close: () => tg.close(),
  contact: () => tg.requestContact(ok => {
    let tries = 0;
    const poll = async () => {
      const me = await api("/api/me");
      if (me.phone) { phone = me.phone; if (view === "checkout" || view === "ask") { $("#phone").value = phone; $("#tgphone").hidden = hasPhone(); } }
      else if (++tries < 5) setTimeout(poll, 1000);
    };
    if (ok) setTimeout(poll, 1000);
  }),
  order: async () => {
    phone = $("#phone").value.trim();
    if (phone.replace(/\D/g, "").length < 9) { $("#phone").focus(); throw Error("Telefon raqamingizni yozing (majburiy)"); }
    if (mode === "delivery" && !point) throw Error("Manzilni ro'yxatdan tanlang yoki xaritada belgilang");
    const hex = [...crypto.getRandomValues(new Uint8Array(3))].map(b => b.toString(16).padStart(2, "0")).join("").toUpperCase();
    orderId ||= `MX-${new Date(Date.now() + 5 * 36e5).toISOString().slice(2, 10).replaceAll("-", "")}-${hex}`;
    toast("⏳ Buyurtma yuborilmoqda...", 1500);
    const made = await api("/api/orders", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({order_id: orderId, cart, phone, mode, ...sent(), lat: point?.[0], lon: point?.[1]})});
    if (mode === "delivery") try { localStorage.setItem("place", JSON.stringify({point})); } catch {}
    cart = {}; save();
    screen("done", `<div class="done"><div>✅</div><h2>Buyurtma jo'natildi</h2><b>${esc(made.raqam)}</b><p>Qolgan ma'lumotlar bot chatida.</p><button class="main" data-a="close">Yopish</button></div>`);
    $("#bar").hidden = true;
    setTimeout(() => tg.close(), 4000);
  },
};
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-a]");
  if (!b) return;
  try { b.disabled = true; await actions[b.dataset.a](b.dataset.id, Number(b.dataset.d), b); }
  catch (err) { toast(err.message); }
  b.disabled = false;
});
document.addEventListener("change", e => { if (e.target.type === "number") setQty(e.target.dataset.id, e.target.value);
  if (e.target.id === "askqty") { const p = byId(askId); e.target.value = fit(p, e.target.value.replace(",", ".")) || step(p); askSum(); } });
tg.BackButton.onClick(() => view === "checkout" ? basket() : home());
document.addEventListener("input", e => {
  if (e.target.id === "phone") phone = e.target.value;
  if (e.target.id === "q") search(e.target.value);
  if (e.target.id === "askqty") askSum();
  if (e.target.id === "phone") $("#tgphone").hidden = hasPhone();
});
$("#search").oninput = home;
refresh().then(async () => {
  phone = (await api("/api/me")).phone;
  new URLSearchParams(location.search).get("view") === "orders" ? await orders() : home();
}).catch(e => $("#view").textContent = e.message);
