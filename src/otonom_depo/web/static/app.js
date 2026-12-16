const page = document.body.dataset.page;
const banner = document.querySelector("#banner");
const productsEl = document.querySelector("#products");
const floorEl = document.querySelector("#floor");
const ordersEl = document.querySelector("#orders");
const logEl = document.querySelector("#log");
const linesEl = document.querySelector("#lines");
const form = document.querySelector("#order-form");
const pickingEl = document.querySelector("#picking");
const shippingEl = document.querySelector("#shipping");

let catalog = [];
let applyingStrategy = false;

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showBanner(message, ok) {
  banner.hidden = false;
  banner.textContent = message;
  banner.className = ok ? "banner ok" : "banner bad";
}

async function request(url, payload) {
  const response = await fetch(url, {
    method: payload ? "POST" : "GET",
    headers: payload ? { "Content-Type": "application/json" } : undefined,
    body: payload ? JSON.stringify(payload) : undefined,
  });
  if (response.status === 401) {
    window.location.href = "/giris";
    return { ok: false, error: "giriş gerekli" };
  }
  const data = await response.json();
  if (data.snapshot) render(data.snapshot);
  if (data.message) showBanner(data.message, Boolean(data.ok));
  else if (data.error) showBanner(data.error, false);
  return data;
}

function paintAccount(profile) {
  const actions = document.querySelector(".top-actions");
  if (!actions || document.querySelector("#logout-btn")) return;
  const chip = document.createElement("span");
  chip.className = "chip";
  chip.id = "account-chip";
  chip.textContent = profile.display_name;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "ghost";
  button.id = "logout-btn";
  button.textContent = "Hesaptan çık";
  button.addEventListener("click", async () => {
    await fetch("/api/logout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    window.location.href = "/giris";
  });
  actions.prepend(button);
  actions.prepend(chip);
}

const roleNames = { owner: "Sahip", supervisor: "Amir", picker: "Toplayıcı", packer: "Paketleyici" };

function paintChrome(snapshot) {
  if (snapshot.role) document.body.dataset.role = snapshot.role;
  const title = document.querySelector("#depot-title");
  if (title && snapshot.owner) title.textContent = snapshot.owner;
  const eyebrow = document.querySelector(".brand .eyebrow");
  if (eyebrow && snapshot.warehouse_id) eyebrow.textContent = snapshot.warehouse_id;
  document.querySelector("#warehouse-id").textContent = snapshot.warehouse_id;
  const meta = document.querySelector(".top-meta");
  if (meta && snapshot.role) {
    let roleChip = document.querySelector("#role-chip");
    if (!roleChip) {
      roleChip = document.createElement("span");
      roleChip.id = "role-chip";
      roleChip.className = "chip";
      meta.appendChild(roleChip);
    }
    roleChip.textContent = roleNames[snapshot.role] || snapshot.role;
  }
  if (meta && snapshot.warehouses && snapshot.warehouses.length > 1) {
    let select = document.querySelector("#warehouse-switch");
    if (!select) {
      select = document.createElement("select");
      select.id = "warehouse-switch";
      select.addEventListener("change", async () => {
        await request("/api/use-warehouse", { warehouse_id: select.value });
        window.location.reload();
      });
      meta.prepend(select);
    }
    const current = snapshot.warehouse_id;
    select.innerHTML = snapshot.warehouses.map((item) =>
      `<option value="${escapeHtml(item.warehouse_id)}">${escapeHtml(item.name)}</option>`
    ).join("");
    if ([...select.options].some((option) => option.value === current)) select.value = current;
  }
  document.querySelector("#strategy-chip").textContent =
    `${snapshot.strategies.picking.name} · ${snapshot.strategies.shipping.name}`;
}

function productCards(products) {
  return products.map((item) => `
    <article class="product">
      <div>
        <p class="sku">${escapeHtml(item.sku)}</p>
        <h3>${escapeHtml(item.name)}</h3>
        <div class="metrics">
          <span>Fiziksel<strong>${item.physical}</strong></span>
          <span>Satılabilir<strong>${item.available}</strong></span>
          <span>Rezerve<strong>${item.reserved}</strong></span>
          ${item.quarantine ? `<span>Karantina<strong>${item.quarantine}</strong></span>` : ""}
          ${item.damaged ? `<span>Hasarlı<strong>${item.damaged}</strong></span>` : ""}
        </div>
      </div>
      <span class="tag ${escapeHtml(item.handling)}">${escapeHtml(item.handling_label)}</span>
    </article>`).join("");
}

function orderCards(orders, emptyText) {
  if (!orders.length) return `<p class="empty-copy">${emptyText}</p>`;
  return orders.map((order) => `
    <article class="order">
      <div class="order-head">
        <strong>${escapeHtml(order.id)}</strong>
        <span class="status ${escapeHtml(order.status)}">${escapeHtml(order.status_label)}</span>
      </div>
      <p>${escapeHtml(order.city)} / ${escapeHtml(order.district)} · ${escapeHtml(order.line)}</p>
      <p>${order.items.map((item) => `${escapeHtml(item.sku)} × ${item.quantity}`).join(", ")}</p>
      ${order.cancellable ? `<div class="order-foot"><button type="button" class="ghost cancel" data-id="${escapeHtml(order.id)}">İptal et</button></div>` : ""}
      ${order.status === "shipped" && page === "siparisler" ? `<form class="order-foot return-form"><input class="return-reason" placeholder="İade nedeni" required maxlength="80"><button type="submit" class="ghost" data-id="${escapeHtml(order.id)}">İade al</button></form>` : ""}
    </article>`).join("");
}

function eventItems(events) {
  if (!events.length) {
    return `<li><span>Günlük boş. Bir sipariş karşılayın veya demoyu çalıştırın.</span></li>`;
  }
  return events.map((event) => `
    <li>
      <time>${escapeHtml(event.at.slice(11, 19))}</time>
      <span class="oid">${escapeHtml(event.order_id || "—")}</span>
      <span>${escapeHtml(event.message)}</span>
    </li>`).join("");
}

function bindCancels(root) {
  root.querySelectorAll(".cancel").forEach((button) => {
    button.addEventListener("click", () => request("/api/cancel", { order_id: button.dataset.id }));
  });
}

function skuOptions(selected) {
  return catalog.map((item) => {
    const mark = item.sku === selected ? " selected" : "";
    return `<option value="${escapeHtml(item.sku)}"${mark}>${escapeHtml(item.name)}</option>`;
  }).join("");
}

function addLine(sku, quantity) {
  const row = document.createElement("div");
  row.className = "line-row";
  const chosen = sku || (catalog[0] && catalog[0].sku) || "";
  row.innerHTML = `
    <label>Ürün
      <select class="sku">${skuOptions(chosen)}</select>
    </label>
    <label>Adet
      <input class="qty" type="number" min="1" step="1" value="${quantity || 1}" required>
    </label>
    <button type="button" class="ghost icon-btn remove">Sil</button>`;
  row.querySelector(".remove").addEventListener("click", () => {
    if (linesEl.children.length === 1) return;
    row.remove();
  });
  linesEl.appendChild(row);
}

let latest = null;

function shelfOptions() {
  const shelves = (latest.aisles || []).flatMap((aisle) => aisle.shelves).filter((shelf) => shelf.shelf_id !== "KABUL");
  return shelves.map((shelf) => `<option value="${escapeHtml(shelf.shelf_id)}">${escapeHtml(shelf.shelf_id)}</option>`).join("");
}

function fillSelect(selector, html) {
  const element = document.querySelector(selector);
  if (!element) return;
  const value = element.value;
  element.innerHTML = html;
  if ([...element.options].some((option) => option.value === value)) element.value = value;
}

function render(snapshot) {
  latest = snapshot;
  catalog = snapshot.products;
  paintChrome(snapshot);

  if (page === "panel") {
    const physical = snapshot.products.reduce((sum, item) => sum + item.physical, 0);
    const available = snapshot.products.reduce((sum, item) => sum + item.available, 0);
    const open = snapshot.orders.filter((order) => order.status !== "shipped" && order.status !== "cancelled").length;
    document.querySelector("#stat-physical").textContent = physical;
    document.querySelector("#stat-available").textContent = available;
    document.querySelector("#stat-open").textContent = open;
    document.querySelector("#stat-supply").textContent = snapshot.supply_orders.length;
    const team = document.querySelector("#team-panel");
    if (team) {
      team.hidden = snapshot.role !== "owner";
      const members = document.querySelector("#members");
      members.innerHTML = (snapshot.members || []).map((member) =>
        `<li>${escapeHtml(member.display_name)} · ${escapeHtml(roleNames[member.role] || member.role)}</li>`
      ).join("");
    }
    ordersEl.innerHTML = snapshot.products.length
      ? orderCards(snapshot.orders.slice(0, 4), "Henüz sipariş yok.")
      : `<p class="empty-copy">Bu depo boş. Ürün ve raf için Stok sayfasına geçin.</p>`;
    bindCancels(ordersEl);
    logEl.innerHTML = eventItems(snapshot.events.slice(0, 6));
  }

  if (page === "stok") {
    productsEl.innerHTML = snapshot.products.length
      ? productCards(snapshot.products)
      : `<p class="empty-copy">Bu depoda ürün yok.</p>`;
    const skuSelect = document.querySelector("#stock-sku");
    const shelfSelect = document.querySelector("#stock-shelf");
    if (skuSelect && shelfSelect) {
      const skuValue = skuSelect.value;
      const shelfValue = shelfSelect.value;
      skuSelect.innerHTML = snapshot.products.map((item) =>
        `<option value="${escapeHtml(item.sku)}">${escapeHtml(item.name)}</option>`
      ).join("");
      shelfSelect.innerHTML = snapshot.aisles.flatMap((aisle) => aisle.shelves).map((shelf) =>
        `<option value="${escapeHtml(shelf.shelf_id)}">${escapeHtml(shelf.shelf_id)}</option>`
      ).join("");
      if ([...skuSelect.options].some((option) => option.value === skuValue)) skuSelect.value = skuValue;
      if ([...shelfSelect.options].some((option) => option.value === shelfValue)) shelfSelect.value = shelfValue;
    }
    floorEl.innerHTML = snapshot.aisles.map((aisle) => `
      <div class="aisle">
        <h3>Koridor ${escapeHtml(aisle.aisle)}</h3>
        <div class="shelves">
          ${aisle.shelves.map((shelf) => `
            <article class="shelf">
              <strong>${escapeHtml(shelf.shelf_id)}</strong>
              ${shelf.lines.length
                ? shelf.lines.map((line) => `<p>${escapeHtml(line.name)} · ${line.quantity}${line.status === "quarantine" ? " · karantina" : ""}${line.status === "damaged" ? " · hasarlı" : ""}${line.entries > 1 ? ` · ${line.entries} giriş` : ""}</p>`).join("")
                : `<p class="empty">Boş</p>`}
            </article>`).join("")}
        </div>
      </div>`).join("");
  }

  if (page === "siparis" || page === "cikis") {
    applyingStrategy = true;
    if (snapshot.strategies.picking.key !== "custom") pickingEl.value = snapshot.strategies.picking.key;
    if (snapshot.strategies.shipping.key !== "custom") shippingEl.value = snapshot.strategies.shipping.key;
    applyingStrategy = false;
    if (page === "siparis") {
      document.querySelector("#carriers").innerHTML = snapshot.carriers.map((carrier) =>
        `<li>${escapeHtml(carrier.name)}${carrier.estimated_days ? ` · ${carrier.estimated_days} gün` : ""}</li>`
      ).join("");
    }
    if (!linesEl.children.length) addLine();
    linesEl.querySelectorAll("select.sku").forEach((select) => {
      const current = select.value;
      select.innerHTML = skuOptions(current);
    });
  }

  if (page === "cikis") {
    const wave = snapshot.wave || [];
    const pending = wave.filter((row) => !row.confirmed);
    document.querySelector("#wave-hint").textContent = pending.length
      ? `${pending.length} açık görev`
      : "Açık görev yok.";
    document.querySelector("#next-task").textContent = pending.length
      ? `Sıradaki: ${pending[0].shelf_id} · ${pending[0].sku} × ${pending[0].quantity} · ${pending[0].order_id}`
      : "Siparişi toplamaya alınca sıradaki raf burada görünür.";
    document.querySelector("#wave").innerHTML = wave.length ? wave.map((row) => `
      <article class="order">
        <div class="order-head">
          <strong>${escapeHtml(row.shelf_id)}</strong>
          <span class="status ${row.confirmed ? "shipped" : "picking"}">${row.confirmed ? "Doğrulandı" : "Bekliyor"}</span>
        </div>
        <p>${escapeHtml(row.order_id)} · ${escapeHtml(row.sku)} × ${row.quantity}</p>
      </article>`).join("") : `<p class="empty-copy">Dalga boş.</p>`;
    const packed = snapshot.orders.filter((order) => order.status === "packed");
    document.querySelector("#packed").innerHTML = packed.map((order) => `
      <article class="order">
        <div class="order-head">
          <strong>${escapeHtml(order.id)}</strong>
          <span class="status packed">${escapeHtml(order.status_label)}</span>
        </div>
        <div class="order-foot">
          <button type="button" class="primary dispatch" data-id="${escapeHtml(order.id)}">Sevk et</button>
        </div>
      </article>`).join("");
    document.querySelectorAll(".dispatch").forEach((button) => {
      button.addEventListener("click", () => request("/api/dispatch", { order_id: button.dataset.id }));
    });
  }

  if (page === "siparisler") {
    const count = snapshot.orders.length;
    document.querySelector("#order-count").textContent = count ? `${count} sipariş` : "Henüz sipariş yok.";
    ordersEl.innerHTML = orderCards(snapshot.orders, "Karşılama sonrası sipariş burada görünür.");
    bindCancels(ordersEl);
    ordersEl.querySelectorAll(".return-form").forEach((form) => {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        const button = form.querySelector("button");
        request("/api/return", {
          order_id: button.dataset.id,
          reason: form.querySelector(".return-reason").value,
        });
      });
    });
  }

  if (page === "kabul") {
    const statusLabel = { pending: "Karar bekliyor", accepted: "Kabul", rejected: "Hasarlı" };
    const open = (snapshot.receipts || []).filter((item) => item.status === "open");
    document.querySelector("#receipt-hint").textContent = open.length
      ? `${open.length} açık irsaliye`
      : "Açık irsaliye yok.";
    document.querySelector("#receipts").innerHTML = (snapshot.receipts || []).map((receipt) => `
      <article class="order">
        <div class="order-head">
          <strong>${escapeHtml(receipt.id)}</strong>
          <span class="status ${receipt.status === "open" ? "picking" : "shipped"}">${receipt.status === "open" ? "Açık" : "Kapandı"}</span>
        </div>
        <p>${escapeHtml(receipt.supplier)} · ${escapeHtml(receipt.reference)}</p>
        ${(receipt.lines || []).map((line) => `
          <form class="order-foot inspect-form">
            <span>${escapeHtml(line.sku)} × ${line.quantity} · ${escapeHtml(line.lot_code)} · ${escapeHtml(statusLabel[line.decision] || line.decision)}</span>
            ${line.decision === "pending" ? `
              <select class="inspect-shelf">${shelfOptions()}</select>
              <button type="submit" class="primary" data-decision="accept" data-receipt="${escapeHtml(receipt.id)}" data-lot="${escapeHtml(line.lot_code)}">Rafa al</button>
              <button type="button" class="ghost reject-lot" data-receipt="${escapeHtml(receipt.id)}" data-lot="${escapeHtml(line.lot_code)}">Hasarlı</button>
            ` : ""}
          </form>`).join("")}
      </article>`).join("") || `<p class="empty-copy">Henüz irsaliye yok.</p>`;
    document.querySelectorAll(".inspect-form").forEach((form) => {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        const button = form.querySelector("[data-decision='accept']");
        request("/api/inspect", {
          receipt_id: button.dataset.receipt,
          lot_code: button.dataset.lot,
          decision: "accept",
          shelf_id: form.querySelector(".inspect-shelf").value,
        });
      });
    });
    document.querySelectorAll(".reject-lot").forEach((button) => {
      button.addEventListener("click", () => request("/api/inspect", {
        receipt_id: button.dataset.receipt,
        lot_code: button.dataset.lot,
        decision: "reject",
      }));
    });
    fillSelect("#receipt-sku", snapshot.products.map((item) =>
      `<option value="${escapeHtml(item.sku)}">${escapeHtml(item.name)}</option>`));
    fillSelect("#count-sku", snapshot.products.map((item) =>
      `<option value="${escapeHtml(item.sku)}">${escapeHtml(item.name)}</option>`));
    const shelves = snapshot.aisles.flatMap((aisle) => aisle.shelves).filter((shelf) => shelf.shelf_id !== "KABUL");
    fillSelect("#count-shelf", shelves.map((shelf) =>
      `<option value="${escapeHtml(shelf.shelf_id)}">${escapeHtml(shelf.shelf_id)}</option>`));
  }

  if (page === "gunluk") {
    document.querySelector("#event-count").textContent = snapshot.events.length
      ? `${snapshot.events.length} olay`
      : "Kayıt yok.";
    logEl.innerHTML = eventItems(snapshot.events);
    const audits = snapshot.audits || [];
    if (audits.length) {
      logEl.insertAdjacentHTML("afterbegin", audits.map((item) => `
        <li>
          <time>${escapeHtml(String(item.at || "").slice(11, 19))}</time>
          <span class="oid">${escapeHtml(item.actor || "—")}</span>
          <span>${escapeHtml(item.message || "")}</span>
        </li>`).join(""));
    }
    const supplies = snapshot.supply_orders;
    document.querySelector("#supply-hint").textContent = supplies.length
      ? `${supplies.length} emir · ${snapshot.alert_count} kritik uyarı`
      : "Tedarik emri yok.";
    document.querySelector("#supplies").innerHTML = supplies.length
      ? supplies.map((item) => `
          <article>
            <div><strong>${escapeHtml(item.sku)}</strong><div>${escapeHtml(item.id)}</div></div>
            <div>${item.quantity} adet · eşik ${item.threshold}</div>
          </article>`).join("")
      : `<p class="empty-copy">Kritik stok düşünce emir burada birikir.</p>`;
  }
}

const stageForm = document.querySelector("#stage-form");
if (stageForm) {
  stageForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(stageForm);
    const items = [...linesEl.querySelectorAll(".line-row")].map((row) => ({
      sku: row.querySelector(".sku").value,
      quantity: Number(row.querySelector(".qty").value),
    }));
    const button = document.querySelector("#stage-order");
    button.disabled = true;
    try {
      await request("/api/stage", {
        city: data.get("city"),
        district: data.get("district"),
        line: data.get("line"),
        items,
      });
    } finally {
      button.disabled = false;
    }
  });
  document.querySelector("#add-line").addEventListener("click", () => addLine());
}

const confirmForm = document.querySelector("#confirm-form");
if (confirmForm) {
  confirmForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const code = new FormData(confirmForm).get("shelf_id");
    await request("/api/confirm", { shelf_id: code });
    confirmForm.reset();
  });
}

if (form) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const items = [...linesEl.querySelectorAll(".line-row")].map((row) => ({
      sku: row.querySelector(".sku").value,
      quantity: Number(row.querySelector(".qty").value),
    }));
    const button = document.querySelector("#submit-order");
    button.disabled = true;
    try {
      const result = await request("/api/orders", {
        city: data.get("city"),
        district: data.get("district"),
        line: data.get("line"),
        items,
      });
      if (result.ok) {
        sessionStorage.setItem("flash", JSON.stringify({ ok: true, message: result.message }));
        window.location.href = "/siparisler";
      }
    } finally {
      button.disabled = false;
    }
  });
  document.querySelector("#add-line").addEventListener("click", () => addLine());
}

function bindSetup(form, url, fields) {
  if (!form) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const payload = {};
    for (const name of fields) payload[name] = data.get(name);
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await request(url, payload);
      form.reset();
    } finally {
      button.disabled = false;
    }
  });
}

bindSetup(document.querySelector("#product-form"), "/api/products", ["sku", "name", "weight", "volume", "handling", "threshold"]);
bindSetup(document.querySelector("#shelf-form"), "/api/shelves", ["shelf_id", "aisle", "bay", "max_weight_kg", "max_volume_m3"]);
bindSetup(document.querySelector("#stock-form"), "/api/stock", ["sku", "shelf_id", "quantity"]);

const receiptForm = document.querySelector("#receipt-form");
if (receiptForm) {
  receiptForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(receiptForm);
    const button = receiptForm.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await request("/api/receive", {
        supplier: data.get("supplier"),
        reference: data.get("reference"),
        lines: [{
          sku: data.get("sku"),
          quantity: Number(data.get("quantity")),
          lot_code: data.get("lot_code"),
          expires_on: data.get("expires_on") || "",
        }],
      });
      receiptForm.reset();
    } finally {
      button.disabled = false;
    }
  });
}

const countForm = document.querySelector("#count-form");
if (countForm) {
  countForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(countForm);
    const button = countForm.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await request("/api/count", {
        shelf_id: data.get("shelf_id"),
        sku: data.get("sku"),
        counted: Number(data.get("counted")),
      });
    } finally {
      button.disabled = false;
    }
  });
}

const memberForm = document.querySelector("#member-form");
if (memberForm) {
  memberForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(memberForm);
    const button = memberForm.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await request("/api/members", { username: data.get("username"), role: data.get("role") });
      memberForm.reset();
    } finally {
      button.disabled = false;
    }
  });
}

if (pickingEl && shippingEl) {
  async function changeStrategy() {
    if (applyingStrategy) return;
    await request("/api/strategies", { picking: pickingEl.value, shipping: shippingEl.value });
  }
  pickingEl.addEventListener("change", changeStrategy);
  shippingEl.addEventListener("change", changeStrategy);
}

document.querySelector("#reset-btn").addEventListener("click", () => {
  if (confirm("Hesap deposu boşalır. Örnek oturum demo stoklarına döner.")) {
    request("/api/reset", {});
  }
});

document.querySelector("#demo-btn").addEventListener("click", () => {
  if (confirm("Oturum sıfırlanır ve örnek senaryolar bu depoda çalışır.")) {
    request("/api/demo", {});
  }
});

fetch("/api/me").then(async (response) => {
  if (response.status === 404) return;
  if (response.status === 401) {
    window.location.href = "/giris";
    return;
  }
  const profile = await response.json();
  if (profile.ok) paintAccount(profile);
});

request("/api/snapshot")
  .catch(() => showBanner("Arayüz sunucusuna ulaşılamadı.", false))
  .finally(() => {
    const raw = sessionStorage.getItem("flash");
    if (!raw) return;
    sessionStorage.removeItem("flash");
    const flash = JSON.parse(raw);
    showBanner(flash.message, flash.ok);
  });
