(() => {
  "use strict";

  const form = document.querySelector("form[data-trainer-options-url]");
  const version = form?.querySelector("#id_version");
  const trainer = form?.querySelector("#id_trainer");
  if (!form || !version || !trainer) return;

  const help = document.getElementById("id_trainer_helptext");
  let requestId = 0;
  let controller;

  version.addEventListener("change", async () => {
    requestId += 1;
    const currentRequestId = requestId;
    controller?.abort();
    controller = null;
    trainer.replaceChildren(new Option(form.dataset.trainerPlaceholder, ""));
    trainer.disabled = true;

    if (!version.value) {
      if (help) help.textContent = form.dataset.trainerUnselected;
      return;
    }

    if (help) help.textContent = form.dataset.trainerLoading;
    controller = new AbortController();
    const url = new URL(form.dataset.trainerOptionsUrl, window.location.href);
    url.searchParams.set("version_id", version.value);

    try {
      const response = await fetch(url, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("Trainer choices request failed.");
      const payload = await response.json();
      if (currentRequestId !== requestId) return;

      const options = (payload.results || []).map(
        (item) => new Option(item.label, String(item.id)),
      );
      trainer.replaceChildren(new Option(form.dataset.trainerPlaceholder, ""), ...options);
      trainer.disabled = options.length === 0;
      if (help) {
        help.textContent = options.length
          ? ""
          : form.dataset.trainerEmpty;
      }
    } catch (error) {
      if (error.name === "AbortError" || currentRequestId !== requestId) return;
      if (help) help.textContent = form.dataset.trainerError;
    }
  });
})();
