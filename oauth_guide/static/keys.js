// The visitor's API keys and the drop-down notification.
// Keys stay in this browser tab, and are sent only to check them or make a guide.
(() => {
  const NAMES = ["openrouter_key", "tavily_key"];
  const $ = (id) => document.getElementById(id);
  const saved = (name) => sessionStorage.getItem(name) || "";
  const dialog = $("keys"), form = $("keys-form"), toast = $("toast");
  let timer;

  function drop(text, { keys = false, good = false } = {}) {
    clearTimeout(timer);
    $("toast-text").textContent = text;
    $("toast-keys").textContent = NAMES.some(saved) ? "Change keys" : "Add keys";
    $("toast-keys").hidden = !keys;
    toast.classList.toggle("good", good);
    toast.hidden = true;
    void toast.offsetWidth; // so it drops again, even with the same words
    toast.hidden = false;
    if (good) timer = setTimeout(() => { toast.hidden = true; }, 6000);
  }

  async function send(url, fields) {
    try {
      const reply = await fetch(url, { method: "POST", body: new URLSearchParams(fields), headers: { accept: "application/json" } });
      return await reply.json();
    } catch {
      return {};
    }
  }

  function showStatus() {
    for (const name of NAMES) {
      const status = $(`${name}-status`);
      status.textContent = saved(name) ? "Added" : "Not added";
      status.classList.toggle("added", !!saved(name));
    }
    const all = NAMES.every(saved);
    $("keys-button").classList.toggle("added", all);
    $("keys-button-status").textContent = all ? "added" : "not added";
    $("keys-remove").hidden = !NAMES.some(saved);
  }

  function hideKeys() {
    for (const button of form.querySelectorAll("[data-show]")) {
      $(button.dataset.show).type = "password";
      button.textContent = "Show";
      button.setAttribute("aria-pressed", "false");
    }
  }

  function openKeys() {
    toast.hidden = true;
    $("keys-problem").hidden = true;
    for (const name of NAMES) $(name).value = saved(name);
    hideKeys();
    showStatus();
    dialog.showModal();
  }

  $("keys-button").addEventListener("click", openKeys);
  $("toast-keys").addEventListener("click", openKeys);
  $("toast-close").addEventListener("click", () => { toast.hidden = true; });
  $("keys-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); }); // outside the box
  dialog.addEventListener("close", () => {
    hideKeys();
    for (const name of NAMES) $(name).value = "";
  });

  for (const button of form.querySelectorAll("[data-show]")) {
    button.addEventListener("click", () => {
      const input = $(button.dataset.show), show = input.type === "password";
      input.type = show ? "text" : "password";
      button.textContent = show ? "Hide" : "Show";
      button.setAttribute("aria-pressed", show);
    });
  }

  $("keys-remove").addEventListener("click", () => {
    NAMES.forEach((name) => sessionStorage.removeItem(name));
    showStatus();
    dialog.close();
    drop("API keys removed.", { good: true });
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fields = Object.fromEntries(NAMES.map((name) => [name, $(name).value.trim()]));
    $("keys-save").disabled = true;
    $("keys-save").textContent = "Checking…";
    const reply = await send("/keys", fields);
    $("keys-save").disabled = false;
    $("keys-save").textContent = "Save keys";
    if (!dialog.open) return; // they closed it while we checked
    if (!reply.ok) {
      $("keys-problem").textContent = reply.problem || "We couldn't check those keys. Please try again.";
      $("keys-problem").hidden = false;
      return;
    }
    for (const name of NAMES) fields[name] ? sessionStorage.setItem(name, fields[name]) : sessionStorage.removeItem(name);
    showStatus();
    dialog.close();
    if (NAMES.some(saved)) drop("API keys saved. You can make a guide now.", { good: true });
  });

  for (const make of document.querySelectorAll('form[action="/runs"]')) {
    const button = make.querySelector('button[type="submit"]'), label = button.textContent;
    const ready = () => { button.disabled = false; button.textContent = label; };
    addEventListener("pageshow", ready); // after the back button
    make.addEventListener("submit", async (e) => {
      e.preventDefault();
      button.disabled = true;
      button.textContent = "Starting…";
      const reply = await send("/runs", { ...Object.fromEntries(new FormData(make)), ...Object.fromEntries(NAMES.map((name) => [name, saved(name)])) });
      if (reply.go) { location.href = reply.go; return; }
      ready();
      drop(reply.problem || "Something went wrong. Please try again.", reply);
    });
  }

  showStatus();
})();
