"use strict";

// 所有弹窗复用主界面的事件委托。确认码只随当前预览存在，不写入网页或本地存储。
const accountPending = new WeakMap();
const accountProviders = { auto: "自动", rules: "本地规则", ollama: "本机 Ollama", cloud: "云端模型" };

function accountAuth(register = false) {
  const title = register ? "注册" : "登录";
  modal(
    title + "行迹",
    `
 <form data-form="${register ? "accRegister" : "login"}" class="stack acc-form">
   <label class="field">用户名
     <input name="username" placeholder="请输入用户名" minlength="3" maxlength="32" autocapitalize="none" autocomplete="username" required autofocus>
   </label>
   <label class="field">密码
     <input type="password" name="password" placeholder="请输入密码" minlength="8" maxlength="128" autocomplete="${register ? "new-password" : "current-password"}" required>
   </label>
   ${register ? '<p class="acc-note">用户名可用 3 至 32 位中文、字母、数字、下划线或短横线。密码至少 8 位。</p>' : ""}
   <button type="submit" class="primary wide">${register ? "注册并登录" : "登录"}</button>
 </form>
 <div class="acc-switch">${register ? "已有账号？" : "还没有账号？"}${b(register ? "login" : "register", register ? "去登录" : "注册账号", "", "subtle")}</div>`,
  );
}

function accountProfile() {
  if (!user) return accountAuth();
  modal(
    "个人账号",
    `<div class="stack acc-form">
  <div class="acc-identity">${icon("CircleUserRound", 36)}<div class="grow">
   <strong>${esc(user.username)}</strong><p class="acc-note">${roles[user.role]} · ${trips.length} 条行程</p>
  </div></div>
  ${user.role === "admin" ? b("admin", "成员与权限", "Users", "outline wide") : ""}
  ${b("files", "导入导出行程", "ArrowUpDown", "outline wide")}
  ${b("accLogout", "退出登录", "LogOut", "danger wide")}
 </div>`,
  );
}

async function accountAdmin() {
  if (user?.role !== "admin") throw Error("需要管理员权限");
  const users = await api("admin/users");
  const list = users
    .map((person) => {
      const self = person.id === user.id;
      const select = Object.entries(roles)
        .map(
          ([value, label]) =>
            `<option value="${value}" ${value === person.role ? "selected" : ""}>${label}</option>`,
        )
        .join("");
      return `<form class="acc-role" data-form="accRole" data-person="${person.id}">
   <strong>${esc(person.username)}${self ? "（我）" : ""}</strong>
   ${
     self
       ? "<span>管理员</span>"
       : `<select name="role" aria-label="${esc(person.username)}的角色">${select}</select>
    <button class="soft" type="submit">保存</button>`
   }
  </form>`;
    })
    .join("");
  modal(
    "成员与权限",
    `<div class="stack acc-form">
  <p class="acc-note">只读成员可以查看和导出自己的行程。旅行者可以编辑，管理员还可调整成员权限。变更角色后，该成员需重新登录。</p>
  <div class="acc-members">${list}</div>
 </div>`,
  );
}

function accountFiles() {
  const exporting = current
    ? `<section class="acc-section"><strong>导出当前行程</strong>
   <p class="acc-note">「${esc(current.title)}」· ${current.stops.length} 个地点 · ${current.tasks.length} 条任务</p>
   ${b("accExport", "下载 JSON 文件", "Download", "outline wide")}</section>`
    : "";
  let importing;
  if (!user) {
    importing = `<p class="acc-note">访客可导出当前行程，登录后可以导入文件并保存行程。</p>${b("login", "登录 / 注册", "User", "primary wide")}`;
  } else if (!writable()) {
    importing = '<p class="acc-note">当前账号仅可查看和导出行程。</p>';
  } else {
    importing = `<form class="acc-section" data-form="accImport">
    <label class="field">导入新行程
     <input type="file" name="file" accept=".json,.csv" required>
    </label>
    <p class="acc-note">支持 1 MB 以内的 JSON 或 UTF-8 CSV。CSV 可使用「名称、纬度、经度、停留分钟」列。每次导入都会新建一条行程，保留原有内容。</p>
    <button type="submit" class="primary wide">${icon("Upload")}导入新行程</button>
   </form>`;
  }
  modal("导入导出", `<div class="stack acc-form">${exporting}${importing}</div>`);
}

async function accountExport() {
  const trip = current;
  if (!trip) throw Error("请先选择一条行程");
  let blob;
  if (user) {
    const res = await api("export?trip_id=" + trip.id, "GET", null, true);
    blob = await res.blob();
  } else {
    const data = {
      title: trip.title,
      date: trip.date || null,
      note: trip.note || "",
      stops: trip.stops.map(({ name, lat, lng, minutes, note }) => ({ name, lat, lng, minutes, note })),
      tasks: trip.tasks.map(({ title, done }) => ({ title, done })),
    };
    blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "行迹-" + trip.title.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_") + ".json";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  toastMsg("已开始下载行程文件");
}

function accountChat() {
  if (!user) {
    modal(
      "旅行助手",
      `<div class="stack acc-form">
   <p class="acc-note">登录后可查询路线、整理出行清单或从文件提取待办。修改行程前会先展示预览。</p>
   ${b("login", "登录 / 注册", "User", "primary wide")}</div>`,
    );
    return;
  }
  if (!current) {
    modal(
      "旅行助手",
      `<div class="stack acc-form"><p class="acc-note">请先创建或导入一条行程。</p>
   ${writable() ? b("newTrip", "新建行程", "Plus", "primary wide") : ""}</div>`,
    );
    return;
  }
  const prompts = ["查看地点", "查看我的任务"];
  if (writable()) prompts.push("新增任务 带上相机");
  modal(
    "旅行助手",
    `<form data-form="accChat" class="acc-chat-form">
  <div class="acc-chat-head">
   <strong id="acc-trip">${esc(current.title)}</strong>
   <select name="provider" aria-label="选择识别方式">
    ${Object.entries(accountProviders)
      .map(([value, label]) => `<option value="${value}">${label}</option>`)
      .join("")}
   </select>
  </div>
  <p class="acc-note" id="acc-model">正在检查本机模型…</p>
  <div id="acc-feed" role="log" aria-live="polite">
   <div class="acc-message">可以问我这条路线经过哪些地点，或查看出行清单。${writable() ? "要新增、修改或删除任务，我会先请你确认。" : ""}</div>
  </div>
  <div class="acc-suggestions">${prompts.map((p, i) => b("accPrompt:" + i, p, "", "soft")).join("")}</div>
  <label class="field acc-compose">
   <textarea name="message" rows="2" maxlength="1000" placeholder="输入问题或清单指令" aria-label="消息" autofocus></textarea>
  </label>
  <div class="acc-chat-foot">
   ${writable() ? `<input type="file" aria-label="选择附件" name="file" accept=".txt,.csv,.json">` : '<span class="acc-note">当前账号只读</span>'}
   <button class="primary" type="submit">${icon("Send", 16)}发送</button>
  </div>
  <p class="acc-note">自动模式只用本机模型或规则。云端仅处理脱敏指令。${writable() ? "TXT 提取待办，CSV 和 JSON 新建行程。附件不发往云端。" : ""}</p>
 </form>`,
    "account-chat",
  );
  const status = $("#acc-model");
  api("ai/status")
    .then((data) => {
      status.textContent =
        (data.ollama ? data.model + " 可用" : "本机模型离线，使用本地规则") +
        " · 云端" +
        (data.cloud ? "已配置" : "未配置");
    })
    .catch(() => {
      status.textContent = "暂时无法检查模型状态，可使用本地规则。";
    });
}

function accountBubble(text, side = "", provider = "") {
  const feed = $("#acc-feed");
  const node = document.createElement("div");
  node.className = "acc-message " + side;
  node.textContent = text;
  if (provider) {
    const tag = document.createElement("small");
    tag.textContent = accountProviders[provider] || provider;
    node.append(tag);
  }
  feed.append(node);
  feed.scrollTop = feed.scrollHeight;
  return node;
}

function accountClearPreview() {
  const preview = $("#acc-review");
  if (preview) {
    accountPending.delete(preview);
    preview.remove();
  }
}

async function accountSend(form) {
  if (!current || !user) throw Error("请登录并选择行程");
  const data = new FormData(form);
  const message = String(data.get("message") || "").trim();
  const attachment = data.get("file");
  if (!attachment?.name) data.delete("file");
  if (!message && !data.has("file")) throw Error("请输入消息或选择附件");
  if (attachment?.size > (/\.txt$/i.test(attachment.name) ? 8192 : 1048576))
    throw Error("TXT 最大 8 KB，CSV 或 JSON 最大 1 MB");
  data.set("trip_id", current.id);
  data.set("message", message);
  accountClearPreview();
  accountBubble([message, attachment?.name].filter(Boolean).join("\n"), "mine");
  const wait = accountBubble("正在整理…", "waiting");
  const send = form.querySelector("button[type=submit]");
  send.disabled = true;
  try {
    const response = await api("chat", "POST", data);
    if (!form.isConnected || !dlg.open) return;
    wait.remove();
    if (form.elements.message.value.trim() === message) form.elements.message.value = "";
    if (form.elements.file?.files[0] === attachment) form.elements.file.value = "";
    const answer = accountBubble(response.reply, "", response.provider);
    if (response.confirmation) {
      const preview = document.createElement("div");
      preview.id = "acc-review";
      preview.innerHTML =
        b("accCancel", "取消", "", "outline") + b("accConfirm", "确认执行", "Check", "primary");
      accountPending.set(preview, response.confirmation);
      answer.append(preview);
      $("#acc-feed").scrollTop = $("#acc-feed").scrollHeight;
    }
  } catch (e) {
    wait.textContent = e.message;
    throw e;
  } finally {
    send.disabled = false;
  }
}

async function accountConfirm() {
  const preview = $("#acc-review");
  const confirmation = accountPending.get(preview);
  if (!confirmation) return;
  const form = preview.closest("form");
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  accountClearPreview();
  const owner = user;
  try {
    const response = await api("chat/confirm", "POST", { confirmation });
    if (owner !== user) return;
    const id = response.trip_id || current?.id;
    await reload(id, id !== current?.id);
    if (form.isConnected && dlg.open) {
      $("#acc-trip").textContent = current?.title || "";
      accountBubble(response.reply, "", response.provider);
    } else toastMsg(response.reply);
  } finally {
    button.disabled = false;
  }
}

async function accountAction(action, id) {
  switch (action) {
    case "login":
      return accountAuth();
    case "register":
      return accountAuth(true);
    case "profile":
      return accountProfile();
    case "admin":
      return accountAdmin();
    case "accLogout":
      try {
        await api("auth/logout", "POST", {});
      } finally {
        reset();
      }
      toastMsg("已退出登录");
      return;
    case "files":
      return accountFiles();
    case "accExport":
      return accountExport();
    case "chat":
      return accountChat();
    case "accPrompt": {
      const form = dlg.querySelector('[data-form="accChat"]');
      if (!form || form.querySelector("button[type=submit]").disabled) return;
      form.elements.message.value = form.querySelectorAll(".acc-suggestions button")[id].textContent;
      form.elements.message.focus();
      return;
    }
    case "accConfirm":
      return accountConfirm();
    case "accCancel":
      accountClearPreview();
      accountBubble("已取消，行程没有改动。");
      return;
  }
}

async function accountSubmit(name, form) {
  if (form.dataset.sending) return;
  form.dataset.sending = "1";
  try {
    if (name === "accChat") return await accountSend(form);
    const fields = new FormData(form);
    if (name === "login" || name === "accRegister") {
      const body = { username: String(fields.get("username")).trim(), password: fields.get("password") };
      const data = await api(name === "login" ? "auth/login" : "auth/register", "POST", body);
      form.reset();
      dlg.close();
      user = data.user;
      token = data.token;
      sessionStorage.setItem("trip_session", token);
      tab = "route";
      await reload(null, true);
      toastMsg(name === "login" ? "已登录" : "注册成功");
      return;
    }
    if (name === "accRole") {
      await api("admin/users/" + Number(form.dataset.person), "PATCH", { role: fields.get("role") });
      await accountAdmin();
      toastMsg("角色已保存");
      return;
    }
    if (name === "accImport") {
      if (fields.get("file")?.size > 1048576) throw Error("文件不能超过 1 MB");
      const result = await api("import", "POST", fields);
      dlg.close();
      tab = "route";
      await reload(result.trip_id, true);
      toastMsg(result.message);
    }
  } finally {
    delete form.dataset.sending;
  }
}
