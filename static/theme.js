"use strict";
// Giao diện sáng/tối. Nạp trong <head> để trang không nháy màu khi mở.
{
  const root = document.documentElement, system = matchMedia("(prefers-color-scheme: dark)");
  const dark = () => (localStorage.theme ? localStorage.theme === "dark" : system.matches);
  const show = () => {
    root.style.colorScheme = dark() ? "dark" : "light";
    const button = document.getElementById("theme");
    if (button) button.textContent = dark() ? "☀️ Sáng" : "🌙 Tối";
  };
  show();
  system.addEventListener("change", show);
  addEventListener("storage", show); // đổi ở tab trình duyệt khác
  addEventListener("DOMContentLoaded", () => {
    show();
    document.getElementById("theme").onclick = () => {
      const next = !dark();
      // Chọn trùng với hệ thống thì bỏ ghi nhớ, để lại đổi theo hệ thống.
      if (next === system.matches) delete localStorage.theme; else localStorage.theme = next ? "dark" : "light";
      show();
    };
  });
}
