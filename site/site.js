// Checkout links for each plan, from Polar. Until a plan has one, its button says "Coming soon".
const CHECKOUT = { free: "", plus: "", pro: "", max: "" };
document.querySelectorAll("[data-plan]").forEach((el) => {
  const url = CHECKOUT[el.dataset.plan];
  if (!url) return;
  const a = document.createElement("a");
  a.className = el.dataset.plan === "plus" ? "btn btn-primary" : "btn btn-quiet";
  a.href = url;
  a.textContent = el.dataset.plan === "free" ? "Get a free key" : "Choose " + el.closest(".plan").querySelector("h3").textContent;
  el.replaceWith(a);
});

// Copy buttons for the install commands.
document.querySelectorAll(".code").forEach((box) => {
  const code = box.querySelector("code");
  if (!code) return;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "copy";
  btn.textContent = "Copy";
  btn.setAttribute("aria-label", "Copy command");
  btn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(code.textContent);
      btn.textContent = "Copied";
      btn.classList.add("done");
    } catch {
      getSelection().selectAllChildren(code);
      btn.textContent = "Press Ctrl+C";
    }
    setTimeout(() => { btn.textContent = "Copy"; btn.classList.remove("done"); }, 2000);
  });
  box.classList.add("has-copy");
  box.appendChild(btn);
});
