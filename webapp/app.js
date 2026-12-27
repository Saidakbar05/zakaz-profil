const tg = Telegram.WebApp; tg.ready(); tg.expand(); if (tg.isVersionAtLeast("7.7")) tg.disableVerticalSwipes();
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const money = v => Number(v).toLocaleString("ru-RU") + " so'm";
let products = [], cart = {}, cat = "", view = "home", phone = "", mode = "pickup", address = "", point = null, placeName = "", map, marker, searchTimer, results = [], orderId;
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
  if (last?.point) ({point, placeName, address} = last);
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
const img = (p, n) => `style="background-image:url('/img/${encodeURIComponent(p.id)}?n=${n}')"`;
const pic = p => `<div class="pic" data-a="info" data-id="${esc(p.id)}" ${img(p, 0)}></div>`;
const gallery = p => p.photos > 1
  ? `<div class="gallery">${Array.from({length: p.photos}, (_, n) => `<div class="pic" ${img(p, n)}></div>`).join("")}</div>
    <small>${p.photos} ta rasm, chapga suring</small>`
  : `<div class="pic" ${img(p, 0)}></div>`;
const price = p => `<div><span class="price">${money(p.price)}</span> <small>/ ${esc(p.unit)}</small></div>`;
const stepper = id => `<div class="step"><button data-a="qty" data-id="${esc(id)}" data-d="-1">−</button><input type="number" data-id="${esc(id)}" value="${cart[id]}"><button data-a="qty" data-id="${esc(id)}" data-d="1">+</button><small>${esc(byId(id).unit)}</small></div>`;
const action = p => cart[p.id] ? stepper(String(p.id)) : `<button class="main" data-a="add" data-id="${esc(p.id)}">Savatga</button>`;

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
    <small>Taksi haqini haydovchiga o'zingiz to'laysiz.</small>` : ""}
    <input id="phone" type="tel" placeholder="Telefon raqamingiz (majburiy)" required value="${esc(phone)}">
    <button class="outline" data-a="contact" id="tgphone" ${hasPhone() ? "hidden" : ""}>Raqamni Telegramdan olish</button>
    <div>Jami: <span class="price">${money(total())}</span></div>
    <button class="main" data-a="order">Buyurtma berish</button></div>`);
  showMap();
}
const geo = async path => (await (await fetch("https://photon.komoot.io/" + path)).json()).features || [];
const fmt = ({properties: p}) => [...new Set([p.street ? `${p.street} ${p.housenumber || ""}`.trim() : p.name || p.district, p.postcode, p.city || p.county])].filter(Boolean).join(", ");
const landmark = ({properties: p}) => p.street && p.name && p.name !== p.street ? p.name : "";
function setName(name, mark = "") {
  placeName = name.slice(0, 200); address = mark ? `${placeName}, ${mark}` : placeName;
  if ($("#q")) $("#q").value = address;
}
function place(latlng, zoom, name, mark) {
  point = [latlng.lat, latlng.lng]; orderId = null;
  if (marker) marker.setLatLng(latlng);
  else marker = L.marker(latlng, {icon: L.divIcon({className: "pin", iconSize: [32, 44], iconAnchor: [16, 44], html: '<svg width="32" height="44" viewBox="0 0 32 44"><path fill="#e53935" stroke="#fff" stroke-width="2" d="M16 1C7.7 1 1 7.6 1 15.800C1 27 16 43 16 43s15-16 15-27.200C31 7.600 24.300 1 16 1z"/><circle cx="16" cy="16" r="6" fill="#fff"/></svg>'})}).addTo(map);
  if (zoom) map.setView(latlng, 17);
  if (name !== undefined) return setName(name, mark);
  const at = point.join();
  setName(`${latlng.lat.toFixed(5)}, ${latlng.lng.toFixed(5)}`);
  geo(`reverse?lang=default&lat=${latlng.lat}&lon=${latlng.lng}`).then(f => { if (f[0] && point?.join() === at) setName(fmt(f[0]), landmark(f[0])); }).catch(() => {});
}
function search(text) {
  clearTimeout(searchTimer);
  address = text; orderId = null;
  if (point && placeName && text.startsWith(placeName)) return $("#sug").innerHTML = "";  // tanlangan joyga uy/podyezd qo'shildi
  point = null; placeName = "";
  if (marker) { marker.remove(); marker = null; }
  if (text.trim().length < 3) return $("#sug").innerHTML = "";
  searchTimer = setTimeout(async () => {
    try {
      const found = await geo(`api/?q=${encodeURIComponent(text)}&lat=41.31&lon=69.28&limit=5&lang=default&bbox=55.9,37.1,73.2,45.6`);
      if ($("#q")?.value !== text) return;
      $("#sug").innerHTML = (results = found).map((f, i) => `<button data-a="pick" data-id="${i}">${esc([landmark(f), fmt(f)].filter(Boolean).join(", "))}</button>`).join("")
        || "<small>Topilmadi. Xaritada o'zingiz belgilang.</small>";
    } catch { $("#sug").innerHTML = "<small>Qidiruv ishlamadi. Xaritada belgilang.</small>"; }
  }, 600);
}
function showMap() {
  if (map) { map.remove(); map = marker = null; }
  if (!$("#map") || !window.L) return;
  map = L.map("map").setView(point || [41.311, 69.279], point ? 17 : 13);
  map.attributionControl.setPrefix(false);
  L.tileLayer("https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png?key=cb1_5w26_1_e99e7cd7147328198e56dadb", {
    maxZoom: 20, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attribution/">CARTO</a>'}).addTo(map);
  if (point) { const typed = address; place(L.latLng(point), false, placeName); address = typed; $("#q").value = typed; }
  map.on("click", e => { $("#sug").innerHTML = ""; place(e.latlng); });
}
async function orders() {
  const names = {"Yangi": "⏳ Kutilmoqda", "Tasdiqlandi": "✅ Tasdiqlandi", "Yo'lda": "🚕 Yo'lda", "Berildi": "✅ Yakunlandi", "Bekor qilindi": "❌ Bekor qilindi"};
  const list = await api("/api/orders");
  screen("orders", `<p><small>💬 Bog'lanmoqchi bo'lsangiz, bot chatiga yozing.</small></p>` + list.map(o => `<div class="box"><b>${esc(names[o.holat] || o.holat)}</b><small>${esc(o.raqam)}, ${esc(o.sana)}</small>
    <div style="white-space:pre-line">${esc(o.tovarlar)}</div><span class="price">${money(o.jami)}</span><small>${o.yetkazish === "Yetkaziladi" ? "Taksida yuboriladi" : "O'zim olib ketaman"}${o.tolov ? ` · To'lov: ${esc(o.tolov)}` : ""}</small></div>`).join("") || `<p class="empty">Hali buyurtma yo'q</p>`);
}
async function refresh() {
  products = await api("/api/products");
  for (const id in cart) { const p = byId(id), q = p ? fit(p, cart[id]) : 0; if (q) cart[id] = q; else delete cart[id]; }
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
  home, info, orders, cart: basket, checkout,
  remove: id => { delete cart[id]; save(); basket(); },
  cat: id => { cat = id; home(); },
  add: id => { cart[id] = fit(byId(id), step(byId(id))); save(); tg.HapticFeedback?.impactOccurred("light"); view === "info" ? info(id) : home(); },
  qty: (id, d) => setQty(id, cart[id] + d * step(byId(id))),
  mode: id => { mode = id; orderId = null; checkout(); },
  locate: () => new Promise(done => {
    const fail = () => { toast("Joylashuv olinmadi. Xaritada o'zingiz belgilang."); done(); };
    if (!navigator.geolocation || !map) return fail();
    navigator.geolocation.getCurrentPosition(p => { place(L.latLng(p.coords.latitude, p.coords.longitude), true); done(); },
      fail, {enableHighAccuracy: true, timeout: 10000});
  }),
  pick: id => {
    const f = results[id], [lon, lat] = f.geometry.coordinates;
    $("#sug").innerHTML = ""; place(L.latLng(lat, lon), true, fmt(f), landmark(f));
  },
  close: () => tg.close(),
  contact: () => tg.requestContact(ok => {
    let tries = 0;
    const poll = async () => {
      const me = await api("/api/me");
      if (me.phone) { phone = me.phone; if (view === "checkout") { $("#phone").value = phone; $("#tgphone").hidden = hasPhone(); } }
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
    const made = await api("/api/orders", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({order_id: orderId, cart, phone, mode, address: address.slice(placeName.length).replace(/^[\s,]+/, ""), lat: point?.[0], lon: point?.[1], place: placeName})});
    if (mode === "delivery") try { localStorage.setItem("place", JSON.stringify({point, placeName, address})); } catch {}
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
document.addEventListener("change", e => { if (e.target.type === "number") setQty(e.target.dataset.id, e.target.value); });
tg.BackButton.onClick(() => view === "checkout" ? basket() : home());
document.addEventListener("input", e => {
  if (e.target.id === "phone") phone = e.target.value;
  if (e.target.id === "q") search(e.target.value);
  if (e.target.id === "phone") $("#tgphone").hidden = hasPhone();
});
$("#search").oninput = home;
refresh().then(async () => {
  phone = (await api("/api/me")).phone;
  new URLSearchParams(location.search).get("view") === "orders" ? await orders() : home();
}).catch(e => $("#view").textContent = e.message);
