(() => {
  const root = document.querySelector("[data-org-chart-root]");
  if (!root) {
    return;
  }

  function setExpanded(item, expanded) {
    const toggle = item.querySelector(":scope > .org-chart-card [data-org-toggle]");
    const children = item.querySelector(":scope > .org-chart-children");
    if (!toggle || !children) {
      return;
    }
    toggle.setAttribute("aria-expanded", String(expanded));
    item.setAttribute("aria-expanded", String(expanded));
    children.hidden = !expanded;
  }

  root.addEventListener("click", (event) => {
    const button = event.target.closest("[data-org-toggle]");
    if (!button) {
      return;
    }
    const item = button.closest("[data-org-node]");
    if (!item) {
      return;
    }
    const isExpanded = button.getAttribute("aria-expanded") !== "false";
    setExpanded(item, !isExpanded);
  });

  const expandAll = document.querySelector("[data-org-expand-all]");
  const collapseAll = document.querySelector("[data-org-collapse-all]");
  if (expandAll) {
    expandAll.addEventListener("click", () => {
      root.querySelectorAll("[data-org-node]").forEach((item) => setExpanded(item, true));
    });
  }
  if (collapseAll) {
    collapseAll.addEventListener("click", () => {
      root.querySelectorAll("[data-org-node]").forEach((item) => setExpanded(item, false));
    });
  }
})();
