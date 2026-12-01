// Adds a "Copy" button to every <pre data-copy> block.
document.querySelectorAll("pre[data-copy]").forEach((pre) => {
  const btn = document.createElement("button");
  btn.className = "copy";
  btn.type = "button";
  btn.textContent = "Copy";
  btn.addEventListener("click", async () => {
    const text = pre.dataset.copy || pre.querySelector("code").innerText;
    try {
      await navigator.clipboard.writeText(text.trim());
      btn.textContent = "Copied";
    } catch {
      btn.textContent = "Select & copy";
    }
    setTimeout(() => (btn.textContent = "Copy"), 1500);
  });
  pre.appendChild(btn);
});
