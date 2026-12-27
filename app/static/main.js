"use strict";
const $ = (s) => document.querySelector(s),
  $$ = (s) => Array.from(document.querySelectorAll(s));
const dlg = $("#modal"),
  toast = $("#toast");
const esc = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
function icon(k, size = 18) {
  if (!k) return "";
  const items = XIcons[k]?.[2] || XIcons.MapPin[2];
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${items
    .map(
      ([tag, attrs]) =>
        `<${tag} ${Object.entries(attrs)
          .map(([k, v]) => k + '="' + v + '"')
          .join(" ")}/>`,
    )
    .join("")}</svg>`;
}
const b = (act, txt = "", ico = "", cls = "", hint = "") =>
  `<button type="button" data-act="${act}" class="${cls}" ${hint ? 'title="' + esc(hint) + '" aria-label="' + esc(hint) + '"' : ""}>${icon(ico)}${txt}</button>`;
const empty = (txt) => `<div class="empty">${txt}</div>`;
const modes = { driving: ["驾车", "Car"], walking: ["步行", "Footprints"], cycling: ["骑行", "Bike"] };
const roles = { viewer: "只读", editor: "旅行者", admin: "管理员" };
const tripTabs = {
  route: ["路线规划", "Route"],
  all: ["我的行程", "Map"],
  tasks: ["出行清单", "ListChecks"],
};
const art = ["上海火车站", "外滩", "静安寺", "豫园", "武康大楼", "上海南站"];
const map = L.map("map", {
  zoomControl: false,
  attributionControl: false,
  zoomSnap: 0.1,
  zoomDelta: 1,
  minZoom: 3,
  maxZoom: 19,
  worldCopyJump: true,
  preferCanvas: true,
});
const tiles = Atlas.add(map);
const paths = L.layerGroup().addTo(map),
  pins = L.layerGroup().addTo(map);
const catalog = new Map();
let token = sessionStorage.getItem("trip_session"),
  user = null,
  trips = [],
  current = null,
  guestTrips = [],
  tab = "route";
let mode = "driving",
  loop = false,
  online = true,
  result = null,
  planning = false,
  version = 0,
  selectPoint = false,
  tempID = 100000;
let timer,
  selectedID = null,
  draggingID,
  previousOrder = null,
  previewPin,
  markerIndex = new Map(),
  pointsFound = [];
const writable = () => user?.role !== "viewer";
const stopBy = (id) => current.stops.find((s) => s.id === id);
const taskBy = (id) => current.tasks.find((t) => t.id === id);
const ll = (s) => [s.lat, s.lng],
  round = (x) => Number(x.toFixed(6));
const duration = (n) =>
  n >= 60
    ? Math.floor(Math.round(n) / 60) + "小时" + (Math.round(n) % 60 ? (Math.round(n) % 60) + "分" : "")
    : Math.round(n * 10) / 10 + " 分钟";
const fmtDate = (value) => (value ? value.replace(/-/g, ".") : "未定日期");
function toastMsg(text) {
  clearTimeout(timer);
  (dlg.open ? dlg : document.body).append(toast);
  toast.textContent = text;
  toast.className = "show";
  timer = setTimeout(() => (toast.className = ""), 3500);
}
async function api(path, method = "GET", data = null, raw = false) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (data && !(data instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    data = JSON.stringify(data);
  }
  const res = await fetch("/api/" + path, { method, headers, body: data, cache: "no-store" });
  if (!res.ok) {
    let err = (await res.json().catch(() => ({}))).detail;
    if (res.status === 401 && token) {
      reset();
      throw Error("会话已失效，请重新登录");
    }
    throw Error(typeof err === "string" ? err : "操作失败，请检查输入或网络");
  }
  return raw ? res : res.json();
}
function reset() {
  sessionStorage.removeItem("trip_session");
  user = token = null;
  dlg.close();
  $("#modal").replaceChildren();
  trips = guestTrips;
  tab = "route";
  selectTrip(trips[0]?.id);
  $("#query").value = "";
}
function showHeader() {
  $("nav").innerHTML = Object.entries(tripTabs)
    .map(([key, [name, i]]) => b(key, name, i, tab === key ? "active" : ""))
    .join("");
  $("#account").innerHTML =
    b("files", "<span>导入导出</span>", "ArrowUpDown", "textbtn", "导入导出") +
    b("chat", "<span>旅行助手</span>", "Sparkles", "soft", "旅行助手") +
    "<i></i>" +
    (user
      ? b(
          "profile",
          "<strong>" + esc(user.username) + "</strong>" + icon("ChevronDown", 15),
          "CircleUserRound",
          "profile",
          "个人账号",
        )
      : b("login", "登录<span> / 注册</span>", "User", "login", "登录 / 注册"));
}
function selectTrip(id) {
  current = trips.find((t) => t.id === id) || trips[0] || null;
  result = null;
  planning = false;
  version++;
  previousOrder = null;
  selectedID = null;
  closePoint();
  clearSearch();
  turnPin(false);
  showHeader();
  render();
  if (current && current.stops.length >= 2) calculate(false, true);
  else draw(true);
}
async function reload(id = current?.id, recalc = false) {
  if (user) trips = (await api("state")).trips;
  const selected = trips.find((t) => t.id === id);
  if (!selected || recalc || id !== current?.id) return selectTrip(id);
  current = selected;
  render();
  draw(false);
}
function page(name) {
  if (!current && name !== "all") name = "all";
  tab = name;
  turnPin(false);
  showHeader();
  render();
  map.invalidateSize();
  if (name === "route") fitRoute();
}
const thumb = (s) => {
  const n = art.indexOf(s.name) + 1;
  return n
    ? `<img class="thumb" src="/static/spots/${n}.svg" alt="">`
    : `<span class="thumb placeholder tone${s.id % 4}">${icon(["Landmark", "Mountain", "TentTree", "MapPinned"][s.id % 4], 24)}</span>`;
};
const title =
  () => `<div class="between title">${b("choose", `<h1>${esc(current.title)}</h1>${icon("ChevronDown", 18)}`, "", "choose")}${b("editTrip:" + current.id, "", "Pencil", "ic", "编辑行程")}</div>
 <div class="meta">${icon("CalendarDays", 15)}${fmtDate(current.date)}<i></i>${current.stops.length} 个地点${!user ? "<small>访客试用</small>" : ""}</div>`;
function activeOrder() {
  if (!current) return [];
  if (!result) return current.stops;
  return [...new Set(result.order)].map(stopBy).filter(Boolean);
}
function stopRow(s, i, stops) {
  const first = i === 0,
    last = i === stops.length - 1,
    leg = result?.legs[i],
    key = s.id;
  return `<article class="stop ${s.id === selectedID ? "selected" : ""}" data-stop="${key}" draggable="${writable()}" >
  <span class="rail"><b class="${first ? "start" : last && !loop ? "end" : ""}">${first ? "起" : last && !loop ? "终" : i + 1}</b></span>
  <button class="stopContent" data-act="focus:${key}">${thumb(s)}<span class="stopText"><strong>${esc(s.name)}</strong><span>${icon("Clock", 13)} 停留 ${s.minutes} 分钟</span></span></button>
  ${b("stop:" + key, "", "Ellipsis", "ic", "地点详情与排序")}<span class="grip" title="拖动调整顺序">${icon("GripVertical", 17)}</span>
  ${leg ? `<span class="leg">${icon(modes[mode][1], 13)}${leg.distance_km.toFixed(1)} km　·　${duration(leg.travel_minutes)}${last && loop ? " 回起点" : ""}</span>` : ""}</article>`;
}
function render() {
  const old = $("#stops")?.scrollTop || 0;
  if (!current) tab = "all";
  showHeader();
  if (tab === "all") return showTrips();
  if (tab === "tasks") return showTasks();
  const stops = activeOrder();
  const options = Object.entries(modes)
    .map(([key, t]) => b("mode:" + key, t[0], t[1], mode === key ? "pick" : ""))
    .join("");
  $("#plan").innerHTML = `<div class="head">${title()}<div class="modes">${options}</div>
 <div class="between routeHead"><h3>途经地点 <small>${stops.length}/10</small></h3><div class="row">
 ${b("reverse", "反转", "ArrowUpDown", "subtle", "反转路线")}${b("options", "", "SlidersHorizontal", "ic", "路线设置")}</div></div></div>
 <div class="scroll" id="stops">${stops.map(stopRow).join("") || empty("在地图上点击，标记旅途的第一站。")}
 ${writable() && stops.length < 10 ? b("pin", "添加地点", "Plus", "addStop") : ""}</div>`;
  $(".scroll").scrollTop = old;
  renderActions();
  bindDrag();
  renderMapTools();
}
function renderActions() {
  const preview = result?.optimized;
  const changed = preview && activeOrder().some((s, i) => s.id !== current.stops[i]?.id);
  const extra = preview
    ? b("original", "原顺序", "Undo2", "outline")
    : previousOrder
      ? b("undo", "撤销", "Undo2", "outline")
      : "";
  $("#planActions").innerHTML =
    `<div class="between options"><label class="inline"><input type="checkbox" id="loop" ${loop ? "checked" : ""}>返回起点</label>
 ${b("options", mode === "driving" && online ? "驾车路网" : "直线估算", mode === "driving" && online ? "Cloud" : "CloudOff", "subtle")}</div><div class="row">${extra}
 ${b(changed && writable() ? "apply" : preview ? "details" : "optimize", planning ? "规划中…" : changed && writable() ? "采用推荐顺序" : preview ? "查看路线详情" : "规划最快路线", changed && writable() ? "Check" : preview ? "Route" : "Waypoints", "primary grow")}</div>`;
  $("#planActions .primary").disabled = planning || current.stops.length < 2;
}
function renderMapTools() {
  $("#mapTools").innerHTML =
    b(
      "pin",
      selectPoint ? "取消标记" : "地图标记",
      selectPoint ? "X" : "MapPinPlus",
      "float " + (selectPoint ? "on" : ""),
    ) + b("style", "", "Layers", "float", "切换底图样式");
  $("#mapButtons").innerHTML =
    b("full", "", "Expand", "float", "全屏地图") +
    b("fit", "", "LocateFixed", "float", "显示整条路线") +
    '<div class="zoom">' +
    b("in", "", "Plus", "ic", "放大") +
    b("out", "", "Minus", "ic", "缩小") +
    "</div>";
}
function showTrips() {
  $("#plan").innerHTML =
    `<div class="head"><div class="between title"><h1>我的行程</h1>${b("newTrip", "新建", "Plus", "soft")}</div><p>选择行程查看路线和地点。</p></div>
 <div class="scroll trips">${
   trips
     .map(
       (t) => `<section class="tripCard ${t.id === current?.id ? "chosen" : ""}">
 ${b("select:" + t.id, `<strong>${esc(t.title)}</strong><span>${fmtDate(t.date)} · ${t.stops.length} 个地点 · ${t.tasks.length} 条清单</span><p>${esc(t.stops.map((s) => s.name).join(" → ") || t.note || "还没有添加地点")}</p>`, "", "tripLink")}
 ${b("editTrip:" + t.id, "", "Ellipsis", "ic", "行程选项")}</section>`,
     )
     .join("") || empty("还没有行程，先新建一个吧。")
 }</div>`;
  $("#planActions").innerHTML = b("files", "导入或导出行程", "ArrowUpDown", "outline wide");
  renderMapTools();
}
function showTasks() {
  const done = current.tasks.filter((t) => t.done).length;
  $("#plan").innerHTML =
    `<div class="head">${title()}<div class="between routeHead"><h3>出行清单</h3><small>已完成 ${done} / ${current.tasks.length}</small></div></div>
 <div class="scroll todo">${
   [...current.tasks]
     .sort((a, b) => Number(a.done) - Number(b.done))
     .map(
       (t) =>
         `<article class="todoRow ${t.done ? "done" : ""}">${b("toggle:" + t.id, "", t.done ? "Check" : "", "tick", "切换完成状态")}${b("task:" + t.id, `<strong>${esc(t.title)}</strong><small>#${t.id}</small>`, "", "grow taskText")}${b("task:" + t.id, "", "Pencil", "ic", "编辑任务")}</article>`,
     )
     .join("") || empty("添加出发前要准备的事项。")
 }</div>`;
  $("#planActions").innerHTML = b("task:0", "新增任务", "Plus", "primary wide");
  renderMapTools();
}
function metrics() {
  const box = $("#metrics");
  if (!current || current.stops.length < 2) {
    box.innerHTML = `<div class="summary">${icon("Route")} 标记至少两个地点，开始规划路线</div>`;
    return;
  }
  if (!result) {
    box.innerHTML = planning
      ? '<div class="summary"><i class="spin"></i> 正在计算路线…</div>'
      : b("replan", "重试规划", "RefreshCw", "float");
    return;
  }
  const r = result;
  const stat = (ico, k, num, unit) =>
    `<div class="stat"><span>${icon(ico, 15)}${k}</span><strong>${num}</strong><small>${unit}</small></div>`;
  const time = (n) =>
    n >= 60
      ? Math.floor(Math.round(n) / 60) + "<small> 时 </small>" + (Math.round(n) % 60)
      : Math.round(n * 10) / 10;
  box.innerHTML = `<button class="summary" data-act="details"><div class="between wide"><span class="status ${r.network_used ? "" : "approx"}"><i></i>${r.optimized ? "最快顺序" : "当前顺序"} · ${r.network_used ? "驾车路网" : "直线估算"}</span>
 <span class="view">${r.saved_minutes > 0 ? "节省 " + duration(r.saved_minutes) : r.optimized ? "已是最短用时" : "路线详情"}${icon("ChevronRight", 14)}</span></div>
 <div class="stats">${stat("Route", "总里程", r.distance_km.toFixed(1), "km")}${stat("Car" === modes[mode][1] ? "Car" : modes[mode][1], "交通耗时", time(r.travel_minutes), "分")}${stat("Clock", "含停留", time(r.total_minutes), "分")}</div></button>`;
}
async function calculate(optimize = false, fit = false) {
  const ver = ++version;
  if (!current || current.stops.length < 2) {
    result = null;
    planning = false;
    render();
    draw(fit);
    return;
  }
  result = null;
  planning = true;
  draw(fit);
  if (tab === "route") renderActions();
  try {
    const r = await api("plan", "POST", {
      stops: current.stops.map(({ id, lat, lng, minutes }) => ({ id, lat, lng, minutes })),
      mode,
      optimize,
      roundtrip: loop,
      network: online && mode === "driving",
    });
    if (ver !== version) return;
    result = r;
    if (optimize)
      toastMsg(
        r.saved_minutes > 0 ? "推荐顺序预计节省 " + duration(r.saved_minutes) : "当前顺序已经是最短用时",
      );
  } catch (e) {
    if (ver === version) toastMsg(e.message);
  } finally {
    if (ver === version) {
      planning = false;
      render();
      draw(fit);
    }
  }
}

function fitRoute() {
  if (!current?.stops.length) return;
  const points = current.stops.map(ll);
  const { x: w, y: h } = map.getSize();
  if (points.length === 1) {
    map.setView(points[0], 14, { animate: false });
    return;
  }
  const compact = h < 500;
  map.fitBounds(L.latLngBounds(points), {
    paddingTopLeft: [compact ? 28 : 88, compact ? 66 : 94],
    paddingBottomRight: [compact ? 38 : 110, compact ? Math.min(h * 0.29, 98) : 188],
    maxZoom: 15,
    animate: false,
  });
}
function draw(fit) {
  paths.clearLayers();
  pins.clearLayers();
  markerIndex.clear();
  metrics();
  if (!current || !current.stops.length) {
    if (map.getZoom() === undefined) map.setView(Atlas.center, 12);
    return;
  }
  const stops = activeOrder();
  if (fit) {
    map.invalidateSize();
    fitRoute();
  }
  if (stops.length > 1) {
    const line = result?.geometry?.length ? result.geometry : stops.concat(loop ? [stops[0]] : []).map(ll);
    const style = {
      interactive: false,
      weight: 6,
      opacity: 0.97,
      color: "#008878",
      lineJoin: "round",
      dashArray: result?.network_used ? null : "8 10",
    };
    L.polyline(line, { ...style, weight: 10, opacity: 0.98, color: "#ffffff" }).addTo(paths);
    L.polyline(line, style).addTo(paths);
  }
  stops.forEach((s, i) => {
    const first = i === 0,
      last = i === stops.length - 1 && !loop;
    const side =
      s.name === "豫园" || s.name === "静安寺" || (s.name !== "外滩" && s.name !== "上海南站" && i % 2 === 0)
        ? "left"
        : "right";
    const html = `<div class="pin ${side} ${first ? "start" : last ? "end" : ""} ${selectedID === s.id ? "current" : ""}"><span>${first ? "起" : last ? "终" : i + 1}</span><em>${esc(s.name)}</em></div>`;
    const mk = L.marker(ll(s), {
      icon: L.divIcon({ className: "spot", html, iconSize: [34, 34], iconAnchor: [17, 17] }),
      draggable: writable(),
      title: s.name,
      alt: s.name,
      riseOnHover: true,
      keyboard: true,
    });
    mk.addTo(pins)
      .on("click", () => focus(s.id, true))
      .on("dragend", () => {
        const loc = mk.getLatLng().wrap();
        draw(false);
        stopDialog(s.id, { lat: loc.lat, lng: loc.lng });
      });
    markerIndex.set(s.id, mk);
  });
  avoidOverlap();
}
function avoidOverlap() {
  const placed = [...markerIndex.values()].map((m) => [m, map.latLngToContainerPoint(m.getLatLng())]);
  for (const [m, point] of placed) {
    const elem = m.getElement()?.firstElementChild;
    if (!elem) continue;
    const near = placed.find(([other, p]) => m !== other && p.distanceTo(point) < 31);
    elem.classList.toggle("closeTop", !!near && point.y < near[1].y);
    elem.classList.toggle("closeBottom", !!near && point.y >= near[1].y);
  }
}
map.on("zoomend", avoidOverlap);
function focus(id, fromMap = false) {
  const s = stopBy(id);
  if (!s) return;
  selectedID = id;
  if (tab !== "route") page("route");
  for (const [key, m] of markerIndex) {
    m.getElement()?.firstElementChild.classList.toggle("current", key === id);
    m.setZIndexOffset(key === id ? 500 : 0);
  }
  $$(".stop").forEach((n) => n.classList.toggle("selected", +n.dataset.stop === id));
  if (fromMap) $('#stops [data-stop="' + id + '"]')?.scrollIntoView({ block: "nearest" });
  const point = ll(s);
  if (!map.getBounds().pad(-0.15).contains(point)) map.panTo(point, { animate: false });
  L.popup({ offset: [0, -14], autoPanPaddingTopLeft: [25, 88], autoPanPaddingBottomRight: [55, 70] })
    .setLatLng(point)
    .setContent(
      `<strong>${esc(s.name)}</strong><p>停留 ${s.minutes} 分钟　${esc(s.note)}</p><div class="row">${b("stop:" + id, "编辑", "Pencil", "soft") + b("first:" + id, "设起点", "", "outline") + b("last:" + id, "设终点", "", "outline")}</div>`,
    )
    .openOn(map);
}
function turnPin(on) {
  selectPoint = on;
  $("#map").classList.toggle("mark", on);
  $("#tip").hidden = !on;
  $("#tip").textContent = "点击地图选点 · Esc 取消";
  renderMapTools();
}
function closePoint() {
  map.closePopup();
  if (previewPin) previewPin.remove();
  previewPin = null;
}
function clearSearch() {
  $("#query").value = "";
  $("#matches").hidden = true;
  $("#find").classList.remove("filled");
}
function search() {
  const str = $("#query").value.trim().toLowerCase(),
    box = $("#matches");
  $("#find").classList.toggle("filled", !!str);
  if (!str) {
    pointsFound = [];
    box.hidden = true;
    return;
  }
  let coords = str.split(/[,，\s]+/).map(Number);
  const near = map.getZoom() === undefined ? L.latLng(Atlas.center) : map.getCenter(),
    seen = new Set();
  pointsFound = [...catalog.values(), ...Atlas.pois.values()]
    .filter((s) => {
      if (!s.name.toLowerCase().includes(str)) return false;
      const key = s.name + s.lat.toFixed(2) + s.lng.toFixed(2);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .sort((a, b) => near.distanceTo(ll(a)) - near.distanceTo(ll(b)))
    .slice(0, 7);
  if (coords.length === 2 && Math.abs(coords[0]) < 85.051 && Math.abs(coords[1]) <= 180)
    pointsFound.unshift({ name: "自定义地点", lat: coords[0], lng: coords[1] });
  box.innerHTML =
    pointsFound
      .map((s, i) =>
        b(
          "point:" + i,
          "<strong>" +
            esc(s.name) +
            "</strong><small>" +
            s.lat.toFixed(4) +
            ", " +
            s.lng.toFixed(4) +
            "</small>",
          "MapPin",
          "match",
        ),
      )
      .join("") || empty("暂无匹配。试试移动或放大地图，再搜索附近地点。也可输入纬度, 经度。");
  box.hidden = false;
}
function guard() {
  if (!writable()) throw Error("当前为只读账号，无法保存更改");
}
function putPoint(p) {
  if (!current) {
    tripDialog();
    return;
  }
  guard();
  if (current.stops.length >= 10) throw Error("每条路线最多 10 个地点");
  clearSearch();
  turnPin(false);
  closePoint();
  stopDialog(0, p);
}
map.on("click", (e) => {
  const p = e.latlng.wrap();
  clearSearch();
  closePoint();
  if (!writable()) return;
  let closest = { lat: p.lat, lng: p.lng },
    distance = 12;
  for (const s of Atlas.pois.values()) {
    const d = map.latLngToContainerPoint(ll(s)).distanceTo(e.containerPoint);
    if (d < distance) {
      closest = s;
      distance = d;
    }
  }
  if (selectPoint) {
    try {
      putPoint(closest);
    } catch (err) {
      toastMsg(err.message);
    }
    return;
  }
  pointsFound = [closest];
  L.popup()
    .setLatLng(p)
    .setContent(
      `<strong>${esc(closest.name || "标记地点")}</strong><p>${round(closest.lat)}, ${round(closest.lng)}</p>${b("point:0", "添加到行程", "Plus", "soft")}`,
    )
    .openOn(map);
});
$("#query").addEventListener("input", search);
$("#query").addEventListener("focus", search);
$("#find").onsubmit = (e) => {
  e.preventDefault();
  search();
  if (pointsFound.length && !$("#matches").hidden)
    action("point", 0).catch((error) => toastMsg(error.message));
};
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !dlg.open) {
    turnPin(false);
    clearSearch();
    closePoint();
    if ($("#stage").classList.contains("expanded")) expand();
  }
});
function expand() {
  $("#stage").classList.toggle("expanded");
  map.invalidateSize();
  fitRoute();
}
function bindDrag() {
  for (const el of $$(".stop")) {
    el.ondragstart = (e) => {
      draggingID = +el.dataset.stop;
      e.dataTransfer.setData("text/plain", String(draggingID));
      el.classList.add("drag");
    };
    el.ondragover = (e) => {
      e.preventDefault();
      el.classList.add("over");
    };
    el.ondragleave = () => el.classList.remove("over");
    el.ondragend = () => {
      $$(".stop").forEach((el) => el.classList.remove("drag", "over"));
      draggingID = null;
    };
    el.ondrop = (e) => {
      e.preventDefault();
      if (draggingID) move(draggingID, +el.dataset.stop).catch((err) => toastMsg(err.message));
    };
  }
}
async function reorder(arr, undo = false) {
  guard();
  const ids = arr.map((s) => s.id);
  if (ids.length < 2) return;
  const prev = current.stops.map((s) => s.id);
  if (user) {
    await api("trips/" + current.id + "/order", "PUT", { ids });
  }
  current.stops = [...arr];
  previousOrder = undo ? null : prev;
  dlg.close();
  closePoint();
  render();
  await calculate(false, true);
  toastMsg(user ? "路线顺序已保存" : "顺序已调整，访客更改只在本页保留");
}
async function move(id, target) {
  const arr = activeOrder().slice(),
    from = arr.findIndex((s) => s.id === id),
    to = arr.findIndex((s) => s.id === target);
  if (from < 0 || to < 0) return;
  arr.splice(to, 0, arr.splice(from, 1)[0]);
  await reorder(arr);
}
function modal(title, html, cls = "") {
  if (dlg.contains(toast)) document.body.append(toast);
  dlg.className = cls;
  dlg.innerHTML = `<div class="between dialogHead"><h2 id="dialogTitle">${esc(title)}</h2>${b("close", "", "X", "ic", "关闭")}</div><div class="dialogBody">${html}</div>`;
  if (!dlg.open) dlg.showModal();
}
const field = (label, name, val, attrs = "") =>
  `<label class="field">${label}<input name="${name}" value="${esc(val)}" ${attrs}></label>`;
const submit = (txt, ico = "Check") =>
  `<button type="submit" class="primary grow">${icon(ico)}${txt}</button>`;
const delButton = (what, id) => (id ? b("delete" + what + ":" + id, "删除", "Trash2", "danger") : "");
const warning = () =>
  !user ? '<small class="muted">访客修改只在当前页面保留，离开前可导出行程。</small>' : "";
function stopDialog(id, p = {}) {
  guard();
  closePoint();
  const s = stopBy(id) || {},
    stops = activeOrder(),
    idx = stops.indexOf(s);
  modal(
    id ? "编辑地点" : "添加地点",
    `<form data-form="stop" data-id="${id}" class="stack">
 ${field("地点名称", "name", s.name || p.name || "", 'required maxlength="80" placeholder="输入想去的地点" autofocus')}
 <div class="row">${field("纬度", "lat", round(p.lat ?? s.lat), 'type="number" step="any" required min="-90" max="90"') + field("经度", "lng", round(p.lng ?? s.lng), 'type="number" step="any" required min="-180" max="180"')}</div>
 ${field("停留时间（分钟）", "minutes", s.minutes ?? 30, 'type="number" min="0" max="720" required') + field("备注", "note", s.note || "", 'maxlength="500" placeholder="选填，如入口位置或预约时间"')}
 ${id ? `<div class="row sortBtns">${idx > 0 ? b("first:" + id, "设起点", "", "soft") + b("up:" + id, "上移", "ArrowUp", "outline") : ""}${idx < stops.length - 1 ? b("down:" + id, "下移", "ArrowDown", "outline") + b("last:" + id, "设终点", "", "soft") : ""}</div>` : ""}
 ${warning()}<div class="row">${delButton("Stop", id) + submit(id ? "保存地点" : "添加到行程")}</div></form>`,
  );
}
function tripDialog(id = 0) {
  guard();
  const t = trips.find((t) => t.id === id) || {};
  modal(
    id ? "编辑行程" : "新建行程",
    `<form data-form="trip" data-id="${id}" class="stack">
 ${field("行程名称", "title", t.title, 'required maxlength="100" placeholder="为旅行起个名字" autofocus') + field("出发日期", "date", t.date, 'type="date"') + field("行程备注", "note", t.note, 'maxlength="500" placeholder="选填"')}
 ${warning()}<div class="row">${delButton("Trip", id) + submit(id ? "保存行程" : "创建行程")}</div></form>`,
  );
}
function taskDialog(id) {
  guard();
  modal(
    id ? "编辑任务" : "新增任务",
    `<form data-form="task" data-id="${id}" class="stack">${field("准备事项", "title", taskBy(id)?.title, 'required maxlength="160" autofocus') + warning()}<div class="row">${delButton("Task", id) + submit("保存任务")}</div></form>`,
  );
}
function details() {
  if (!result) return;
  const r = result;
  modal(
    "路线详情",
    `<div class="stack"><div class="between"><strong>${modes[mode][0]} · ${r.network_used ? "道路规划" : "直线估算"}</strong><span class="status">${loop ? "返回起点" : "固定起终点"}</span></div>
 <div class="breakdown">交通 ${duration(r.travel_minutes)} ＋ 停留 ${duration(r.stay_minutes)}<br><strong>全程 ${duration(r.total_minutes)} · ${r.distance_km.toFixed(2)} km</strong>
 ${r.optimized ? `<p>原顺序交通 ${duration(r.original_minutes)}，预计节省 ${duration(r.saved_minutes)}</p>` : ""}</div>
 ${r.legs.map((l) => `<div class="between legrow"><strong>${esc(stopBy(l.from_id).name)} → ${esc(stopBy(l.to_id).name)}</strong><span>${l.distance_km.toFixed(1)} km · ${duration(l.travel_minutes)}</span></div>`).join("")}
 <small>${esc(r.message)} 结果不包含实时路况。</small>
 ${r.optimized ? b("original", "查看原顺序", "Undo2", "outline") : b("optimize", "规划最快路线", "Waypoints", "primary")}</div>`,
  );
}

async function mutate(kind, id, data) {
  guard();
  const isTrip = kind === "trip",
    isStop = kind === "stop";
  const bucket = isTrip ? trips : isStop ? current.stops : current.tasks;
  const item = bucket.find((s) => s.id === id);
  if (id && !item) throw Error("记录已变更，请刷新后重试");
  if (
    data === null &&
    !confirm("确认删除「" + (item.name || item.title) + "」" + (isTrip ? "及其全部地点和任务" : "") + "？")
  )
    return;
  if (!id && !isTrip && bucket.length >= (isStop ? 10 : 100)) throw Error("已达到数量上限");
  let record;
  if (user) {
    const url = "trips" + (isTrip ? "" : "/" + current.id + "/" + kind + "s") + (id ? "/" + id : "");
    record = await api(url, data === null ? "DELETE" : id ? "PATCH" : "POST", data);
  } else if (data === null) bucket.splice(bucket.indexOf(item), 1);
  else if (!id) {
    record = {
      id: ++tempID,
      ...(isTrip ? { stops: [], tasks: [] } : isStop ? {} : { done: false }),
      ...data,
    };
    bucket.push(record);
  } else record = Object.assign(item, data);
  dlg.close();
  closePoint();
  if (isTrip && data) tab = "route";
  await reload(isTrip && data ? record.id : current?.id, isStop || isTrip);
  toastMsg(
    (data === null ? "已删除" : id ? "已更新" : "已添加") + (user ? "" : "，访客修改仅在当前页面保留"),
  );
}
async function action(key, id) {
  const ordered = activeOrder(),
    idx = ordered.findIndex((s) => s.id === id);
  switch (key) {
    case "route":
    case "all":
    case "tasks":
      if ($("#stage").classList.contains("expanded")) expand();
      return page(key);
    case "choose":
      return page("all");
    case "newTrip":
      return tripDialog();
    case "editTrip":
      return tripDialog(id);
    case "select":
      tab = "route";
      return selectTrip(id);
    case "close":
      return dlg.close();
    case "focus":
      return focus(id);
    case "stop":
      return stopDialog(id);
    case "task":
      return taskDialog(id);
    case "toggle":
      return mutate("task", id, { done: !taskBy(id).done });
    case "deleteTask":
    case "deleteTrip":
    case "deleteStop":
      return mutate(key.slice(6).toLowerCase(), id, null);
    case "first":
    case "last":
    case "up":
    case "down":
      return move(id, ordered[{ first: 0, last: ordered.length - 1, up: idx - 1, down: idx + 1 }[key]]?.id);
    case "reverse":
      return reorder(ordered.reverse());
    case "undo":
      return reorder(previousOrder.map(stopBy), true);
    case "apply":
      return reorder(ordered);
    case "mode":
      if (modes[id]) {
        mode = id;
        result = null;
        render();
        return calculate(false, false);
      }
      return;
    case "details":
      return details();
    case "original":
    case "replan":
    case "optimize":
      dlg.close();
      closePoint();
      return calculate(key === "optimize", true);
    case "options":
      return modal(
        "路线设置",
        `<form data-form="options" class="stack">
   <label class="inline"><input type="checkbox" name="online" ${online ? "checked" : ""}>联网获取驾车路网</label>
   <small>开启后，规划服务将向 OSRM 发送地点坐标，按道路用时规划，不包含实时交通。关闭后以及步行、骑行模式将按直线距离和平均速度估算。底图和路线分开加载。</small>
   <label class="inline"><input type="checkbox" name="roundtrip" ${loop ? "checked" : ""}>游览结束后返回起点</label>
   <small>单程固定起点和终点，往返只固定起点。规划会比较途经顺序，采用后才保存。</small>${submit("应用设置")}</form>`,
      );
    case "pin":
      guard();
      if (!current) return tripDialog();
      if (current.stops.length >= 10 && !selectPoint) throw Error("每条路线最多 10 个地点");
      clearSearch();
      closePoint();
      turnPin(!selectPoint);
      return;
    case "point": {
      const p = pointsFound[id];
      if (!p) return;
      clearSearch();
      map.setView(ll(p), Math.max(13, map.getZoom()), { animate: false });
      return putPoint(p);
    }
    case "clear":
      return clearSearch();
    case "fit":
      closePoint();
      return fitRoute();
    case "style":
      return Atlas.flip(tiles);
    case "full":
      return expand();
    case "in":
      return map.zoomIn();
    case "out":
      return map.zoomOut();
    case "retry":
      $("#coverage").hidden = true;
      return tiles.redraw();
    default:
      return accountAction(key, id);
  }
}
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-act]");
  if (!e.target.closest(".finder")) $("#matches").hidden = true;
  if (!btn || btn.disabled) return;
  const [key, raw] = btn.dataset.act.split(":");
  const id = /^\d+$/.test(raw) ? Number(raw) : raw;
  btn.disabled = true;
  action(key, id)
    .catch((err) => toastMsg(err.message))
    .finally(() => (btn.disabled = false));
});
document.addEventListener("change", (e) => {
  if (e.target.id === "loop") {
    loop = e.target.checked;
    calculate(false, true);
  }
});
async function submitForm(form) {
  const name = form.dataset.form,
    id = Number(form.dataset.id || 0);
  const fields = Object.fromEntries(new FormData(form));
  if (name === "options") {
    online = !!fields.online;
    loop = !!fields.roundtrip;
    dlg.close();
    return calculate(false, true);
  }
  if (["stop", "task", "trip"].includes(name)) {
    for (const key of Object.keys(fields)) fields[key] = fields[key].trim();
    if (!(fields.title || fields.name)) throw Error("名称不能为空");
    if (name === "trip") fields.date = fields.date || null;
    if (name === "stop") for (const k of ["lat", "lng", "minutes"]) fields[k] = Number(fields[k]);
    return mutate(name, id, fields);
  }
  return accountSubmit(name, form);
}
document.addEventListener("submit", (e) => {
  if (!e.target.dataset.form) return;
  e.preventDefault();
  let btn = e.submitter;
  if (btn?.disabled) return;
  if (btn) btn.disabled = true;
  submitForm(e.target)
    .catch((error) => toastMsg(error.message))
    .finally(() => {
      if (btn) btn.disabled = false;
    });
});
async function init() {
  $("#searchIcon").innerHTML = icon("Search", 20);
  $("#find button").innerHTML = icon("X", 16);
  showHeader();
  renderMapTools();
  guestTrips = (await api("showcase")).trips;
  guestTrips.flatMap((t) => t.stops).forEach(({ name, lat, lng }) => catalog.set(name, { name, lat, lng }));
  if (token) {
    try {
      user = await api("auth/me");
      await reload(null, true);
      return;
    } catch (err) {
      toastMsg(err.message);
      reset();
      return;
    }
  }
  trips = guestTrips;
  selectTrip(trips[0].id);
}
init().catch((e) => {
  toastMsg(e.message);
  $("#plan").innerHTML = empty("行程加载失败，请刷新页面");
});
