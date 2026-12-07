// Copy buttons.
async function copy(button, text) {
  const label = (button.dataset.label ||= button.textContent);
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Couldn’t copy";
  }
  setTimeout(() => { button.textContent = label; }, 1800);
}
for (const b of document.querySelectorAll("[data-copy]")) b.onclick = () => copy(b, document.getElementById(b.dataset.copy).value);
for (const b of document.querySelectorAll("[data-copy-link]")) b.onclick = () => copy(b, location.origin + location.pathname);

// Clicking a small number shows its evidence right there.
const pop = document.getElementById("pop");
let openedBy = null;
function close() { pop.hidden = true; openedBy = null; }

for (const a of document.querySelectorAll(".cite")) {
  a.setAttribute("aria-label", `Evidence ${a.dataset.note}`);
  a.onclick = (event) => {
    const fact = document.getElementById(`n${a.dataset.note}`);
    if (!fact) return;
    event.preventDefault();
    if (openedBy === a) return close();
    pop.replaceChildren(...[...fact.children].map((c) => c.cloneNode(true)));
    pop.hidden = false;
    openedBy = a;
    const at = a.getBoundingClientRect();
    const left = Math.min(Math.max(12, at.left - 20), document.documentElement.clientWidth - pop.offsetWidth - 12);
    const below = at.bottom + 8 + pop.offsetHeight < innerHeight;
    pop.style.left = `${left + scrollX}px`;
    pop.style.top = `${(below ? at.bottom + 8 : Math.max(8, at.top - pop.offsetHeight - 8)) + scrollY}px`;
  };
}
document.addEventListener("click", (e) => { if (!pop.hidden && !pop.contains(e.target) && !e.target.closest(".cite")) close(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !pop.hidden) { openedBy?.focus(); close(); } });
