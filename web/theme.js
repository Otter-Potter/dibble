"use strict";
try {
  document.documentElement.dataset.theme = localStorage.getItem("dibble.theme") || "light";
} catch {
  // Storage may be unavailable in a private browser.
}
