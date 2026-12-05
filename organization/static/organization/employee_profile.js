for (const section of document.querySelectorAll("[data-employee-records]")) {
  const total = section.querySelector('input[name$="-TOTAL_FORMS"]');
  const list = section.querySelector("[data-employee-record-list]");
  const template = section.querySelector("template");
  const button = section.querySelector("[data-employee-record-add]");
  const limit = Number(section.dataset.limit);

  const updateButton = () => {
    button.hidden = Number(total.value) >= limit;
  };

  button.addEventListener("click", () => {
    const index = Number(total.value);
    if (!Number.isSafeInteger(index) || index < 0 || index >= limit) {
      return;
    }
    const record = template.content.cloneNode(true);
    const legend = record.querySelector("legend");
    legend.textContent = legend.textContent.replace("__number__", String(index + 1));
    for (const element of record.querySelectorAll("[id], [name], [for], [aria-describedby]")) {
      for (const attribute of ["id", "name", "for", "aria-describedby"]) {
        const value = element.getAttribute(attribute);
        if (value && value.includes("__prefix__")) {
          element.setAttribute(attribute, value.replaceAll("__prefix__", String(index)));
        }
      }
    }
    const field = record.querySelector('select, textarea, input:not([type="hidden"]):not([type="checkbox"])');
    list.append(record);
    total.value = String(index + 1);
    updateButton();
    field?.focus();
  });

  updateButton();
}
