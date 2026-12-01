"use strict";
if (window.lucide) window.lucide.createIcons();
const refresh = document.getElementById("refresh");
if (refresh) refresh.addEventListener("click", () => { refresh.disabled = true; window.location.reload(); });
const copy = document.getElementById("copy");
if (copy) copy.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(document.getElementById("code").textContent);
    document.getElementById("feedback").textContent = "已复制";
  } catch (_) {
    document.getElementById("feedback").textContent = "复制未完成";
  }
});
const received = document.querySelector("time");
if (received) received.textContent = new Date(received.dateTime).toLocaleString("zh-CN", { hour12: false });
