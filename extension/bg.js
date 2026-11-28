// Live Translate EN -> VI: nút trên thanh công cụ Chrome / Edge.
// Extension chỉ là cái điều khiển: nó gọi app Live Translate đang chạy nền trên máy (cổng 127.0.0.1:8765).
// Bấm nút = bật / tắt dịch. App chưa chạy thì nút hiện dấu "×".
// Khớp hình: sync.js (chạy trong trang có video) hỏi qua đây xem app có đang dịch không; có thì nó giữ hình video
// trễ lại, và mỗi giây báo cho app biết để app giữ tiếng trễ theo. Bấm phải vào nút để bật / tắt khớp hình.

const API = "http://127.0.0.1:8765";
const LOOK = {
  on: { icon: "on", badge: "ON", color: "#0f9d58", title: "Đang dịch sang tiếng Việt. Bấm để tắt." },
  starting: { icon: "starting", badge: "...", color: "#e69500", title: "Đang bật ..." },
  off: { icon: "off", badge: "", color: "#5f6368", title: "Tắt: nghe bình thường. Bấm để dịch sang tiếng Việt." },
  error: { icon: "error", badge: "!", color: "#d93025", title: "Không bật được" },
  down: { icon: "down", badge: "×", color: "#5f6368", title: "Chưa mở app Live Translate (bấm đúp lối tắt trên Desktop)." },
};

async function call(path, method = "GET") {
  const r = await fetch(API + path, { method, headers: { "X-Live-Translate": "1" }, cache: "no-store" });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}

async function paint(state, message) {
  const look = LOOK[state] || LOOK.down;
  const title = state === "error" && message ? `Không bật được: ${message}` : look.title;
  await chrome.action.setBadgeText({ text: look.badge });
  await chrome.action.setBadgeBackgroundColor({ color: look.color });
  await chrome.action.setTitle({ title: `Live Translate: ${title}` });
  await chrome.action.setIcon({ path: { 16: `icons/${look.icon}16.png`, 32: `icons/${look.icon}32.png` } });
}

let last = { t: 0, s: null };   // trạng thái app gần nhất (service worker bị tắt thì mất, hỏi lại là xong)

function keep(s) {
  last = { t: Date.now(), s };
  if (s.sync) chrome.contextMenus.update("sync", { checked: !!s.sync.enabled }, () => void chrome.runtime.lastError);
  return s;
}

async function status(maxAge = 800) {
  if (last.s && Date.now() - last.t < maxAge) return last.s;
  try {
    return keep(await call("/status"));
  } catch (e) {
    return keep({ state: "down" });
  }
}

async function refresh() {
  const s = await status(0);
  await paint(s.state, s.message);
  return s.state;
}

// Gọi các trang đang mở kiểm tra lại ngay (vừa bật / tắt dịch), khỏi chờ nhịp 1 giây của chúng.
async function poke() {
  for (const tab of await chrome.tabs.query({})) {
    chrome.tabs.sendMessage(tab.id, { type: "lt-poke" }).catch(() => {});
  }
}

// Sau khi bấm: hỏi lại mỗi 0.5 giây tới khi app bật xong (hoặc báo lỗi), tối đa ~1 phút.
async function settle() {
  for (let i = 0; i < 120; i++) {
    const state = await refresh();
    if (state !== "starting") {
      poke();
      return state;
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  return "starting";
}

async function toggle() {
  try {
    const s = keep(await call("/toggle", "POST"));
    await paint(s.state, s.message);
  } catch (e) {
    await paint("down");
    return "down";
  }
  return settle();
}

function schedule() {
  chrome.alarms.create("poll", { periodInMinutes: 0.5 });
  chrome.contextMenus.create(
    { id: "sync", type: "checkbox", checked: true, contexts: ["action"], title: "Khớp hình: giữ video trễ lại cho khớp tiếng Việt" },
    () => void chrome.runtime.lastError
  );
  refresh();
}

chrome.contextMenus.onClicked.addListener(async (info) => {
  if (info.menuItemId !== "sync") return;
  try {
    keep(await call(info.checked ? "/sync/on" : "/sync/off", "POST"));
  } catch (e) {
    /* app chưa chạy: lần tới mở app sẽ lấy theo cấu hình của app */
  }
  poke();
});

// Trang có video hỏi: có giữ trễ hình không, bao nhiêu giây. `holding` = trang đó đang giữ thật -> báo cho app.
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (!msg || msg.type !== "lt-sync") return;
  (async () => {
    const s = await status();
    const on = s.state === "on" && !!s.sync && s.sync.enabled;
    if (on && msg.holding) call("/sync/beat", "POST").then(keep, () => {});
    reply({ on, delay: on ? s.sync.delay : 0 });
  })();
  return true;      // trả lời sau khi hỏi app xong
});

chrome.action.onClicked.addListener(() => toggle());
chrome.commands.onCommand.addListener((c) => {
  if (c === "toggle-translate") toggle();
});
// Chrome chỉ gắn content script (sync.js) vào trang mở SAU khi cài / cập nhật extension. Video đang xem dở mà phải
// tải lại trang thì có thể mất chỗ đang xem, nên gắn luôn vào mọi tab web đang mở (sync.js tự chặn gắn 2 lần).
async function injectOpenTabs() {
  let tabs = [];
  try {
    tabs = await chrome.tabs.query({ url: ["http://*/*", "https://*/*"] });
  } catch (e) {
    return;
  }
  for (const t of tabs) {
    if (t.discarded) continue;
    chrome.scripting.executeScript({ target: { tabId: t.id, allFrames: true }, files: ["sync.js"] }).catch(() => {});
  }
}

chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onInstalled.addListener(() => injectOpenTabs());
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener(() => refresh());
chrome.tabs.onActivated.addListener(() => refresh());
chrome.windows.onFocusChanged.addListener(() => refresh());
