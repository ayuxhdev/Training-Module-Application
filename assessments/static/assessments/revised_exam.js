(() => {
  "use strict";

  const form = document.querySelector("[data-revised-exam]");
  const bootstrap = document.getElementById("exam-bootstrap");
  if (!form || !bootstrap) return;

  const fields = Array.from(form.querySelectorAll("[data-exam-answer]"));
  const status = form.querySelector("[data-exam-save-status]");
  const timer = form.querySelector("[data-exam-countdown]");
  const submit = form.querySelector("[data-exam-submit]");
  const retry = form.querySelector("[data-exam-retry]");
  const csrf = form.elements.csrfmiddlewaretoken.value;
  const stateUrl = form.dataset.stateUrl;
  const submitUrl = form.action;
  const initial = JSON.parse(bootstrap.textContent);
  const message = (key, fallback) => initial.messages?.[key] || fallback;

  if (!status || !timer || !submit || !retry) return;

  let revision = initial.response_version;
  let saved = initial.saved_answers;
  let deadline = 0;
  let debounce;
  let inFlight;
  let submitting = false;
  let expired = false;
  let conflict = false;
  let checking = false;

  function snapshot() {
    const answers = {};
    for (const field of fields) {
      const key = field.dataset.examAnswer;
      if (field.type === "radio" && field.checked) answers[key] = Number(field.value);
      if (field.type === "checkbox" && field.checked) {
        (answers[key] ??= []).push(Number(field.value));
      }
      if (field.tagName === "TEXTAREA" && field.value.trim()) answers[key] = field.value;
    }
    for (const value of Object.values(answers)) {
      if (Array.isArray(value)) value.sort((left, right) => left - right);
    }
    return answers;
  }

  function sameAnswers(left, right) {
    const keys = Object.keys(left);
    return keys.length === Object.keys(right).length && keys.every((key) => (
      JSON.stringify(left[key]) === JSON.stringify(right[key])
    ));
  }

  function updateIndicators(answers) {
    for (const element of form.querySelectorAll("[data-exam-indicator]")) {
      element.textContent = Object.hasOwn(answers, element.dataset.examIndicator)
        ? message("answered", "Answered") : message("unanswered", "Unanswered");
    }
  }

  function setAvailability() {
    for (const field of fields) field.disabled = expired || conflict || submitting;
    submit.disabled = expired || conflict || submitting;
    retry.disabled = submitting || conflict;
  }

  async function request(url, body) {
    const options = { headers: { Accept: "application/json" }, cache: "no-store" };
    if (body !== undefined) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.headers["X-CSRFToken"] = csrf;
      options.body = JSON.stringify(body);
    }
    const response = await fetch(url, options);
    const data = await response.json();
    return { response, data };
  }

  function updateClock(data) {
    const remaining = Date.parse(data.deadline_at) - Date.parse(data.server_now);
    if (!Number.isFinite(remaining)) {
      expired = true;
      setAvailability();
      status.textContent = message("deadline_error", "Couldn't verify the deadline. Reload to continue.");
      return;
    }
    deadline = performance.now() + remaining;
    expired = remaining <= 0;
    setAvailability();
  }

  function terminal(data) {
    if (data.status === "IN_PROGRESS") return false;
    expired = true;
    setAvailability();
    window.location.reload();
    return true;
  }

  async function checkDeadline() {
    if (checking) return;
    checking = true;
    try {
      const { response, data } = await request(stateUrl);
      if (!response.ok) throw new Error();
      if (!terminal(data)) updateClock(data);
    } catch {
      status.textContent = message("status_error", "Couldn't verify the exam status. Reconnect and select Retry.");
    } finally {
      checking = false;
    }
  }

  function tick() {
    const seconds = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
    timer.textContent = String(Math.floor(seconds / 60)).padStart(2, "0")
      + ":" + String(seconds % 60).padStart(2, "0");
    if (seconds === 0 && !expired) {
      expired = true;
      setAvailability();
      status.textContent = message("checking", "Checking the final assessment status.");
      void checkDeadline();
    }
  }

  async function save(answers) {
    status.textContent = message("saving", "Saving answers...");
    try {
      let { response, data } = await request(stateUrl, { revision, answers });
      if (response.status === 409) {
        ({ response, data } = await request(stateUrl));
        if (!response.ok || terminal(data)) return false;
        if (!sameAnswers(answers, data.saved_answers)) {
          conflict = true;
          status.textContent = message("reload_conflict", "Answers changed in another session. Reload to use the answers saved on the server.");
          setAvailability();
          return false;
        }
      }
      if (!response.ok) throw new Error();
      if (terminal(data)) return false;
      revision = data.response_version;
      saved = data.saved_answers;
      updateClock(data);
      status.textContent = sameAnswers(snapshot(), saved) ? message("saved", "Answers saved.") : message("unsaved", "Unsaved changes.");
      return true;
    } catch {
      status.textContent = message("save_error", "Answers are unsaved. Reconnect and select Retry.");
      return false;
    }
  }

  async function flush() {
    while (inFlight) {
      if (!(await inFlight)) return false;
    }
    if (conflict || expired) return false;
    const answers = snapshot();
    if (sameAnswers(answers, saved)) return true;
    inFlight = save(answers);
    const result = await inFlight;
    inFlight = null;
    return result;
  }

  function changed() {
    if (submitting || expired || conflict) return;
    updateIndicators(snapshot());
    status.textContent = message("unsaved", "Unsaved changes.");
    clearTimeout(debounce);
    debounce = setTimeout(() => void flush(), 400);
  }

  form.addEventListener("input", changed);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (expired || conflict || submitting || !window.confirm(message("confirm", "Submit this final assessment?"))) return;
    submitting = true;
    setAvailability();
    clearTimeout(debounce);
    try {
      if (!(await flush())) return;
      const { response, data } = await request(submitUrl, { revision });
      if (response.ok) {
        terminal(data);
      } else if (response.status === 409) {
        conflict = true;
        status.textContent = message("submit_conflict", "The saved answers changed. Reload before submitting.");
      } else {
        throw new Error();
      }
    } catch {
      status.textContent = message("submit_error", "Submission could not be confirmed. Retry to check the server before submitting again.");
      await checkDeadline();
    } finally {
      submitting = false;
      setAvailability();
    }
  });

  retry.addEventListener("click", async () => {
    if (expired) await checkDeadline();
    else await flush();
  });
  window.addEventListener("online", () => {
    if (expired) void checkDeadline();
    else if (!submitting && !conflict) void flush();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      tick();
      if (!submitting && !conflict && !inFlight) void checkDeadline();
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (!expired && !sameAnswers(snapshot(), saved)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  updateClock(initial);
  updateIndicators(snapshot());
  tick();
  setInterval(tick, 250);
  if (expired) void checkDeadline();
})();
