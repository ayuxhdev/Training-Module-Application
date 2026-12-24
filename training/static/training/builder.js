/* Progressive enhancement for Unified Training Course Builder.
   Handles collapsible steps, dynamic modules/lessons/quizzes/questions/options,
   Question Bank native <dialog> picker, publish confirmation <dialog>,
   post-interaction :user-invalid / aria-invalid sync, and JSON serialization. */
(() => {
  "use strict";

  const form = document.getElementById("course-builder-form");
  if (!form) return;

  const labels = form.dataset;
  const numbered = (message, value) => message.replace("__value__", () => String(value));
  const payloadInput = document.getElementById("builder-payload-input");
  const lockTokenInput = document.getElementById("builder-lock-token");
  const confirmedActionInput = document.getElementById("builder-confirmed-action");
  const modulesList = document.getElementById("builder-modules-list");
  const modulesEmpty = document.getElementById("builder-modules-empty");
  const finalQuestionsList = document.getElementById("builder-final-questions-list");
  const finalQuestionsEmpty = document.getElementById("builder-final-questions-empty");
  const dirtyStatus = document.getElementById("builder-dirty-status");
  const announcer = document.getElementById("builder-live-announcer");
  const readinessList = document.getElementById("builder-readiness-list");

  const moduleTemplate = document.getElementById("builder-module-template");
  const lessonTemplate = document.getElementById("builder-lesson-template");
  const questionTemplate = document.getElementById("builder-question-template");
  const optionTemplate = document.getElementById("builder-option-template");

  const bankDialog = document.getElementById("question-bank-dialog");
  const bankSearchInput = document.getElementById("bank-search-input");
  const bankResultsCount = document.getElementById("bank-results-count");
  const bankQuestionList = document.getElementById("bank-question-list");
  const publishDialog = document.getElementById("publish-confirm-dialog");
  const publishBtn = document.getElementById("builder-publish-btn");
  const publishWarnings = document.getElementById("publish-dialog-warnings");

  const bankJsonNode = document.getElementById("builder-question-bank-json");
  const bankItems = bankJsonNode ? JSON.parse(bankJsonNode.textContent || "[]") : [];
  const bankByRevId = new Map(bankItems.map((item) => [String(item.revision_id), item]));

  let clientCounter = 1;
  let isDirty = false;
  let isSubmitting = false;
  let activeBankTargetList = finalQuestionsList;
  let announceTimer = null;
  let announcedField = null;

  const singleChoiceSnapshots = new WeakMap();
  const flaggedInvalid = new WeakSet();
  const announcedInvalid = new WeakSet();
  const fallbackDirty = new WeakMap();
  const supportsUserInvalid = typeof CSS !== "undefined" && CSS.supports && CSS.supports("selector(:user-invalid)");

  function nextKey(prefix) {
    clientCounter += 1;
    return `${prefix}-${Date.now()}-${clientCounter}`;
  }

  function announceStatus(message) {
    if (!announcer || !message) return;
    clearTimeout(announceTimer);
    announcer.textContent = "";
    announceTimer = setTimeout(() => {
      announcer.textContent = message;
    }, 120);
  }

  function markDirty() {
    if (!isDirty) {
      isDirty = true;
      if (dirtyStatus) dirtyStatus.textContent = (labels.labelUnsaved || "Unsaved edits");
    }
    updateReadinessSummary();
  }

  function replaceToken(templateHtml, replacements) {
    let html = templateHtml;
    for (const [token, value] of Object.entries(replacements)) {
      html = html.split(token).join(String(value));
    }
    const wrapper = document.createElement("template");
    wrapper.innerHTML = html.trim();
    return wrapper.content.firstElementChild;
  }

  /* ---- Accessible :user-invalid <-> aria-invalid sync ---- */
  function spokenText(node) {
    const copy = node.cloneNode(true);
    copy.querySelectorAll('[aria-hidden="true"]').forEach((n) => n.remove());
    return copy.textContent.replace(/\s+/g, " ").trim();
  }

  function linkError(el, shown) {
    const errorId = el.dataset.error;
    if (!errorId) return;
    const ids = (el.getAttribute("aria-describedby") || "")
      .split(/\s+/)
      .filter((id) => id && id !== errorId);
    if (shown) ids.push(errorId);
    if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
    else el.removeAttribute("aria-describedby");
  }

  function announceFieldError(el) {
    const errorId = el.dataset.error;
    if (!errorId || !announcer) return;
    const errorNode = document.getElementById(errorId);
    if (!errorNode) return;
    const label = el.labels?.[0] ? `${spokenText(el.labels[0])}: ` : "";
    clearTimeout(announceTimer);
    announcer.textContent = "";
    announcedField = el;
    announceTimer = setTimeout(() => {
      announcer.textContent = label + spokenText(errorNode);
    }, 500);
  }

  function isControlUserInvalid(el) {
    if (!el.matches?.("input, select, textarea")) return false;
    if (supportsUserInvalid) {
      try {
        return el.matches(":user-invalid");
      } catch {
        return el.classList.contains("user-invalid-fallback");
      }
    }
    return el.classList.contains("user-invalid-fallback");
  }

  function syncAria(el, announce = false) {
    if (!el.matches?.("input, select, textarea")) return;
    const invalid = isControlUserInvalid(el);
    if (invalid) {
      if (announce && !announcedInvalid.has(el)) {
        announceFieldError(el);
        announcedInvalid.add(el);
      }
      el.setAttribute("aria-invalid", "true");
      linkError(el, true);
      flaggedInvalid.add(el);
    } else if (flaggedInvalid.has(el) || el.getAttribute("aria-invalid") !== "true") {
      el.setAttribute("aria-invalid", "false");
      linkError(el, false);
      flaggedInvalid.delete(el);
      announcedInvalid.delete(el);
      if (announcedField === el) {
        clearTimeout(announceTimer);
        if (announcer) announcer.textContent = "";
      }
    }
  }

  function initFieldValidation(root) {
    root.querySelectorAll("input, select, textarea").forEach((el) => {
      if (el.getAttribute("aria-invalid") === "true") {
        linkError(el, true);
      } else {
        el.setAttribute("aria-invalid", "false");
      }
    });
  }

  form.addEventListener("blur", (e) => {
    const el = e.target;
    if (!supportsUserInvalid && el.matches?.("input, select, textarea")) {
      const state = fallbackDirty.get(el) || { interacted: false, blurred: false };
      state.blurred = true;
      fallbackDirty.set(el, state);
      if (state.interacted) {
        el.classList.toggle("user-invalid-fallback", !el.validity.valid);
      }
    }
    syncAria(el, true);
  }, true);

  form.addEventListener("input", (e) => {
    const el = e.target;
    if (!supportsUserInvalid && el.matches?.("input, select, textarea")) {
      const state = fallbackDirty.get(el) || { interacted: false, blurred: false };
      state.interacted = true;
      fallbackDirty.set(el, state);
      if (state.blurred) {
        el.classList.toggle("user-invalid-fallback", !el.validity.valid);
      }
    }
    if (el.hasAttribute("aria-invalid")) syncAria(el, false);
    if (el.closest(".builder-field.has-server-error")) {
      el.closest(".builder-field").classList.remove("has-server-error");
    }
    markDirty();
  });

  form.addEventListener("change", (e) => {
    const el = e.target;
    if (!supportsUserInvalid && el.matches?.("input, select, textarea")) {
      const state = fallbackDirty.get(el) || { interacted: false, blurred: false };
      state.interacted = true;
      fallbackDirty.set(el, state);
      el.classList.toggle("user-invalid-fallback", !el.validity.valid);
    }
    syncAria(el, true);
    markDirty();
  }, true);

  form.addEventListener("invalid", (e) => {
    const el = e.target;
    const parentDetails = el.closest("details.builder-section");
    if (parentDetails && !parentDetails.open) parentDetails.open = true;
    if (!supportsUserInvalid && el.matches?.("input, select, textarea")) {
      fallbackDirty.set(el, { interacted: true, blurred: true });
      el.classList.add("user-invalid-fallback");
    }
    announcedInvalid.add(el);
    syncAria(el, false);
  }, true);

  /* ---- Step links & Delivery type ---- */
  document.querySelectorAll("[data-step-link]").forEach((link) => {
    link.addEventListener("click", () => {
      const step = link.dataset.stepLink;
      const details = document.querySelector(`details.builder-section[data-step="${CSS.escape(step)}"]`);
      if (details && !details.open) details.open = true;
      document.querySelectorAll("[data-step-link]").forEach((item) => {
        item.classList.toggle("is-active", item === link);
      });
    });
  });

  const physicalSettings = document.getElementById("physical-delivery-settings");
  const discardNotice = document.getElementById("discard-online-content");
  const discardOnline = document.getElementById("id_discard_online_content");
  const digitalSections = ["section-curriculum", "section-assessments"]
    .map((id) => document.getElementById(id)).filter(Boolean);
  const valueOf = (id) => document.getElementById(id)?.value.trim() || "";
  const checkedId = (id) => Boolean(document.getElementById(id)?.checked);

  function deliveryType() {
    return form.querySelector("[data-delivery-radio]:checked")?.value || "DIGITAL";
  }

  function hasOnlineContent() {
    return Array.from(modulesList.querySelectorAll(":scope > [data-module-card]")).some((card) => (
      card.dataset.moduleId
      || card.querySelector('[data-mod-field="title"]')?.value.trim()
      || card.querySelector('[data-mod-field="description"]')?.value.trim()
      || card.querySelector("[data-lesson-card]")
      || card.querySelector("[data-module-quiz-panel]:not([hidden])")
    )) || Boolean(
      document.getElementById("final-assessment-settings")?.dataset.finalId
      || finalQuestionsList.querySelector("[data-question-card]")
      || valueOf("id_final_title") !== "Final Assessment"
      || Number(valueOf("id_final_max_attempts")) !== 3
      || valueOf("id_final_time_limit"),
    );
  }

  function syncDeliveryUI() {
    const type = deliveryType();
    const isPhysicalOnly = type === "PHYSICAL";
    const needsDiscardConfirmation = isPhysicalOnly && hasOnlineContent();
    const heroBadge = document.getElementById("builder-hero-delivery-badge");
    if (physicalSettings) {
      physicalSettings.hidden = type === "DIGITAL";
      physicalSettings.disabled = physicalSettings.hidden;
    }
    const checklistLink = document.getElementById("builder-checklist-link");
    if (checklistLink) checklistLink.hidden = type === "DIGITAL";
    if (discardOnline) {
      discardNotice.hidden = !needsDiscardConfirmation;
      discardOnline.disabled = !needsDiscardConfirmation;
      discardOnline.required = needsDiscardConfirmation;
      if (!needsDiscardConfirmation) discardOnline.checked = false;
    }

    for (const section of digitalSections) {
      section.hidden = isPhysicalOnly;
      section.querySelector(".builder-online-fields").disabled = isPhysicalOnly;
    }
    for (const link of form.ownerDocument.querySelectorAll('[data-step-link="curriculum"], [data-step-link="assessments"]')) {
      link.parentElement.hidden = isPhysicalOnly;
    }
    if (heroBadge) {
      heroBadge.textContent = {
        PHYSICAL: (labels.labelPhysical || "Physical (instructor-led)"),
        HYBRID: (labels.labelHybrid || "Hybrid (blended)"),
        DIGITAL: (labels.labelDigital || "Digital (self-paced)"),
      }[type];
    }
  }

  form.querySelectorAll("[data-delivery-radio]").forEach((radio) => {
    radio.addEventListener("change", () => {
      syncDeliveryUI();
      updateReadinessSummary();
    });
  });

  /* ---- Module & Lesson sync ---- */
  function syncModulePositions() {
    const modCards = Array.from(modulesList.querySelectorAll(":scope > [data-module-card]"));
    if (modulesEmpty) modulesEmpty.hidden = modCards.length > 0;
    const meta = document.querySelector('[data-section-meta="curriculum"]');
    if (meta) {
      meta.textContent = numbered(modCards.length === 1
        ? labels.labelModule || "__value__ module"
        : labels.labelModules || "__value__ modules", modCards.length);
    }

    modCards.forEach((modCard, modIndex) => {
      const pos = modIndex + 1;
      const posNode = modCard.querySelector("[data-module-pos]");
      if (posNode) posNode.textContent = String(pos);
      const upBtn = modCard.querySelector('[data-move-module="up"]');
      const downBtn = modCard.querySelector('[data-move-module="down"]');
      if (upBtn) {
        upBtn.disabled = modIndex === 0;
        upBtn.setAttribute("aria-label", numbered(labels.labelModuleUp || "Move module __value__ up", pos));
      }
      if (downBtn) {
        downBtn.disabled = modIndex === modCards.length - 1;
        downBtn.setAttribute("aria-label", numbered(labels.labelModuleDown || "Move module __value__ down", pos));
      }
      const removeModBtn = modCard.querySelector("[data-remove-module]");
      if (removeModBtn) removeModBtn.setAttribute("aria-label", numbered(labels.labelRemoveModule || "Remove module __value__", pos));

      syncLessonPositions(modCard);
    });
    updateReadinessSummary();
  }

  function syncLessonPositions(modCard) {
    const lessonList = modCard.querySelector("[data-lesson-list]");
    const emptyBox = modCard.querySelector("[data-lessons-empty]");
    const countBadge = modCard.querySelector("[data-module-lesson-count]");
    if (!lessonList) return;
    const lessons = Array.from(lessonList.querySelectorAll(":scope > [data-lesson-card]"));
    if (emptyBox) emptyBox.hidden = lessons.length > 0;
    if (countBadge) countBadge.textContent = numbered(lessons.length === 1
        ? labels.labelLesson || "__value__ lesson"
        : labels.labelLessons || "__value__ lessons", lessons.length);

    lessons.forEach((lessonCard, idx) => {
      const pos = idx + 1;
      const posNode = lessonCard.querySelector("[data-lesson-pos]");
      if (posNode) posNode.textContent = String(pos);
      const upBtn = lessonCard.querySelector('[data-move-lesson="up"]');
      const downBtn = lessonCard.querySelector('[data-move-lesson="down"]');
      if (upBtn) {
        upBtn.disabled = idx === 0;
        upBtn.setAttribute("aria-label", numbered(labels.labelLessonUp || "Move lesson __value__ up", pos));
      }
      if (downBtn) {
        downBtn.disabled = idx === lessons.length - 1;
        downBtn.setAttribute("aria-label", numbered(labels.labelLessonDown || "Move lesson __value__ down", pos));
      }
      const removeBtn = lessonCard.querySelector("[data-remove-lesson]");
      if (removeBtn) removeBtn.setAttribute("aria-label", numbered(labels.labelRemoveLesson || "Remove lesson __value__", pos));
      syncLessonTypeUI(lessonCard);
    });
  }

  function syncLessonTypeUI(lessonCard) {
    const typeSelect = lessonCard.querySelector('[data-lesson-field="content_type"]');
    const videoPanel = lessonCard.querySelector("[data-lesson-video-panel]");
    const textPanel = lessonCard.querySelector("[data-lesson-text-panel]");
    const bodyTextarea = lessonCard.querySelector('[data-lesson-field="body"]');
    if (!typeSelect) return;
    const isText = typeSelect.value === "TEXT";
    if (videoPanel) videoPanel.hidden = isText;
    if (textPanel) textPanel.hidden = !isText;
    if (bodyTextarea) bodyTextarea.required = isText;
  }

  function syncModuleQuizUI(modCard) {
    const toggleBtn = modCard.querySelector("[data-toggle-module-quiz]");
    const panel = modCard.querySelector("[data-module-quiz-panel]");
    if (!toggleBtn || !panel) return;
    const enabled = !panel.hidden;
    toggleBtn.setAttribute("aria-expanded", enabled ? "true" : "false");
    toggleBtn.textContent = enabled ? (labels.labelRemoveQuiz || "Remove module quiz") : (labels.labelIncludeQuiz || "Include module quiz");
    const quizTitle = panel.querySelector('[data-quiz-field="title"]');
    if (quizTitle) quizTitle.required = enabled;

    const quizList = panel.querySelector("[data-quiz-questions-list]");
    if (quizList) {
      syncQuestionListPositions(quizList, enabled);
    }
  }

  /* ---- Question & Option sync ---- */
  const supportsQuiz = (type) => ["SINGLE_CHOICE", "TRUE_FALSE"].includes(type);
  const writtenQuestion = (type) => ["BEHAVIORAL", "DESCRIPTIVE"].includes(type);

  function syncQuestionCardUI(card, containerVisible = true) {
    const isFrozen = card.dataset.isFrozen === "true";
    const useBank = card.dataset.useBank === "true";
    const hasLoadedOptions = card.dataset.hasLoadedOptions === "true";
    const locked = isFrozen && useBank;

    const badge = card.querySelector("[data-question-status-badge]");
    const revNum = card.dataset.revisionNumber || "1";
    if (badge) {
      if (isFrozen && useBank) {
        badge.className = "status-badge status-badge--info";
        badge.textContent = numbered(labels.labelFrozenQuestion || "Linked from Question Bank / Frozen (Rev __value__)", revNum);
      } else if (isFrozen && !useBank) {
        badge.className = "status-badge status-badge--warning";
        badge.textContent = numbered(labels.labelCustomizedQuestion || "Customizing from Rev __value__ -> New Draft Revision", revNum);
      } else {
        badge.className = "status-badge status-badge--warning";
        badge.textContent = (labels.labelDraftQuestion || "Draft question");
      }
    }

    const frozenPanel = card.querySelector("[data-frozen-panel]");
    const customizeWrap = card.querySelector("[data-customize-wrap]");
    const bankSaveHint = card.querySelector("[data-bank-save-hint]");
    if (frozenPanel) frozenPanel.hidden = !isFrozen;
    if (customizeWrap) customizeWrap.hidden = !(isFrozen && hasLoadedOptions);
    if (bankSaveHint) bankSaveHint.hidden = !(isFrozen && !hasLoadedOptions);

    const typeSelect = card.querySelector('[data-q-field="question_type"]');
    const topicInput = card.querySelector('[data-q-field="topic"]');
    const promptInput = card.querySelector('[data-q-field="prompt"]');
    const explInput = card.querySelector('[data-q-field="explanation"]');
    const pointsInput = card.querySelector('[data-q-field="points"]');

    if (typeSelect) {
      typeSelect.disabled = locked;
      const quiz = Boolean(card.closest("[data-module-quiz-panel]"));
      for (const option of typeSelect.options) {
        option.hidden = option.disabled = quiz && !supportsQuiz(option.value);
      }
    }
    if (topicInput) topicInput.readOnly = locked;
    if (promptInput) {
      promptInput.readOnly = locked;
      promptInput.required = false;
    }
    if (explInput) explInput.readOnly = locked;
    if (pointsInput) pointsInput.required = containerVisible;

    const qtype = typeSelect ? typeSelect.value : "SINGLE_CHOICE";
    const isWritten = writtenQuestion(qtype);
    const isTrueFalse = qtype === "TRUE_FALSE";
    const isMultiple = qtype === "MULTIPLE_CHOICE";

    const descriptiveSettings = card.querySelector("[data-descriptive-settings]");
    if (descriptiveSettings) {
      descriptiveSettings.hidden = qtype !== "DESCRIPTIVE";
      descriptiveSettings.querySelectorAll("input, textarea").forEach((field) => {
        field.disabled = descriptiveSettings.hidden || deliveryType() === "PHYSICAL";
      });
    }
    card.dataset.activeQuestionType = qtype;
    const optionLegend = card.querySelector("[data-option-legend]");
    if (optionLegend) {
      optionLegend.textContent = isMultiple
        ? (labels.labelMultipleAnswers || "Answer options (select all correct answers)")
        : (labels.labelSingleAnswer || "Answer options (select exactly one correct answer)");
    }

    const optionsWrap = card.querySelector("[data-options-wrap]");
    const showOptions = !isWritten && !(isFrozen && !hasLoadedOptions);
    if (optionsWrap) optionsWrap.hidden = !showOptions;

    const optionRows = Array.from(card.querySelectorAll("[data-option-row]"));
    const addOptionBtn = card.querySelector("[data-add-option]");
    if (addOptionBtn) {
      addOptionBtn.hidden = isTrueFalse || !showOptions;
      addOptionBtn.disabled = locked;
    }

    optionRows.forEach((row, idx) => {
      const radio = row.querySelector("[data-option-correct]");
      const textInput = row.querySelector("[data-option-text]");
      const removeBtn = row.querySelector("[data-remove-option]");
      if (radio) {
        radio.type = isMultiple ? "checkbox" : "radio";
        radio.disabled = locked || !showOptions || !containerVisible;
      }
      if (textInput) {
        textInput.readOnly = locked || isTrueFalse;
        textInput.required = false;
      }
      if (removeBtn) {
        removeBtn.hidden = isTrueFalse;
        removeBtn.disabled = locked || optionRows.length <= 2;
      }
      const label = row.querySelector("label.visually-hidden");
      if (label) label.textContent = numbered(labels.labelOptionText || "Option __value__ text", idx + 1);
    });
  }

  function handleQuestionTypeChange(card) {
    const typeSelect = card.querySelector('[data-q-field="question_type"]');
    const optionList = card.querySelector("[data-option-list]");
    if (!typeSelect || !optionList) return;
    const qKey = card.dataset.questionKey;
    const newType = typeSelect.value;

    const currentRows = Array.from(optionList.querySelectorAll("[data-option-row]"));
    const oldType = card.dataset.activeQuestionType;
    if (writtenQuestion(newType) && !writtenQuestion(oldType)
        && currentRows.some((row) => row.querySelector("[data-option-text]")?.value.trim())
        && !window.confirm((labels.labelConfirmWritten || "Remove the existing options when saving a written question? You can switch back before saving."))) {
      typeSelect.value = oldType;
      return;
    }
    if (newType === "TRUE_FALSE") {
      if (!singleChoiceSnapshots.has(card)) {
        singleChoiceSnapshots.set(
          card,
          currentRows.map((row) => ({
            id: row.dataset.optionId || "",
            text: row.querySelector("[data-option-text]")?.value || "",
            isCorrect: Boolean(row.querySelector("[data-option-correct]")?.checked),
          })),
        );
      }
      while (optionList.querySelectorAll("[data-option-row]").length < 2) {
        appendOptionRow(card, false);
      }
      const rows = Array.from(optionList.querySelectorAll("[data-option-row]"));
      rows.slice(2).forEach((extra) => extra.remove());
      const kept = Array.from(optionList.querySelectorAll("[data-option-row]"));
      const hadSecondCorrect = kept[1]?.querySelector("[data-option-correct]")?.checked;
      kept.forEach((row, idx) => {
        const textInput = row.querySelector("[data-option-text]");
        const radio = row.querySelector("[data-option-correct]");
        if (textInput) {
          textInput.value = idx === 0 ? "True" : "False";
          textInput.readOnly = true;
        }
        if (radio) {
          radio.checked = idx === (hadSecondCorrect ? 1 : 0);
        }
      });
    } else if (!writtenQuestion(newType)) {
      const saved = singleChoiceSnapshots.get(card);
      if (saved && saved.length >= 2) {
        optionList.innerHTML = "";
        saved.forEach((item, idx) => {
          const row = createOptionRowElement(qKey, idx + 1, item);
          optionList.appendChild(row);
        });
        singleChoiceSnapshots.delete(card);
      } else {
        while (optionList.querySelectorAll("[data-option-row]").length < 2) {
          appendOptionRow(card, false);
        }
      }
      if (newType === "MULTIPLE_CHOICE" && optionList.querySelectorAll("[data-option-row]").length < 3) {
        appendOptionRow(card, false);
      }
    }
    const panel = card.closest("[data-module-quiz-panel]");
    const containerVisible = !panel || !panel.hidden;
    syncQuestionCardUI(card, containerVisible);
    updateReadinessSummary();
  }

  function createOptionRowElement(qKey, optNum, data = null) {
    const row = replaceToken(optionTemplate.innerHTML, {
      __Q_KEY__: qKey,
      __OPT_NUM__: optNum,
    });
    const textInput = row.querySelector("[data-option-text]");
    const radio = row.querySelector("[data-option-correct]");
    if (data) {
      row.dataset.optionId = data.id || "";
      if (textInput) textInput.value = data.text || "";
      if (radio) radio.checked = Boolean(data.isCorrect);
    }
    initFieldValidation(row);
    return row;
  }

  function appendOptionRow(card, focusNew = true) {
    const optionList = card.querySelector("[data-option-list]");
    if (!optionList) return null;
    const qKey = card.dataset.questionKey;
    const nextNum = optionList.querySelectorAll("[data-option-row]").length + 1;
    const row = createOptionRowElement(qKey, nextNum);
    optionList.appendChild(row);
    syncQuestionCardUI(card, true);
    if (focusNew) row.querySelector("[data-option-text]")?.focus();
    markDirty();
    return row;
  }

  function syncQuestionListPositions(list, containerVisible = true) {
    if (!list) return;
    const cards = Array.from(list.querySelectorAll(":scope > [data-question-card]"));
    const isFinal = list === finalQuestionsList;
    const emptyNode = isFinal
      ? finalQuestionsEmpty
      : list.parentElement?.querySelector("[data-quiz-questions-empty]");
    if (emptyNode) emptyNode.hidden = cards.length > 0;

    if (isFinal) {
      const meta = document.querySelector('[data-section-meta="assessments"]');
      if (meta) meta.textContent = numbered(cards.length === 1
        ? labels.labelQuestion || "__value__ question"
        : labels.labelQuestions || "__value__ questions", cards.length);
    }

    cards.forEach((card, idx) => {
      const pos = idx + 1;
      const posNode = card.querySelector("[data-question-pos]");
      if (posNode) posNode.textContent = String(pos);
      const upBtn = card.querySelector('[data-move-question="up"]');
      const downBtn = card.querySelector('[data-move-question="down"]');
      if (upBtn) {
        upBtn.disabled = idx === 0;
        upBtn.setAttribute("aria-label", numbered(labels.labelQuestionUp || "Move question __value__ up", pos));
      }
      if (downBtn) {
        downBtn.disabled = idx === cards.length - 1;
        downBtn.setAttribute("aria-label", numbered(labels.labelQuestionDown || "Move question __value__ down", pos));
      }
      const removeBtn = card.querySelector("[data-remove-question]");
      if (removeBtn) removeBtn.setAttribute("aria-label", numbered(labels.labelRemoveQuestion || "Remove question __value__", pos));
      syncQuestionCardUI(card, containerVisible);
    });
    updateReadinessSummary();
  }

  function reorderCard(card, direction, syncFn) {
    const sibling = direction === "up" ? card.previousElementSibling : card.nextElementSibling;
    if (!sibling) return false;
    const parent = card.parentElement;
    const activeBtn = document.activeElement;
    if (direction === "up") {
      parent.insertBefore(card, sibling);
    } else {
      parent.insertBefore(sibling, card);
    }
    syncFn();
    if (activeBtn && card.contains(activeBtn) && !activeBtn.disabled) {
      activeBtn.focus();
    }
    markDirty();
    return true;
  }

  /* ---- Add buttons & Delegated handlers ---- */
  form.addEventListener("click", (event) => {
    const addModBtn = event.target.closest("[data-add-module]");
    if (addModBtn && moduleTemplate) {
      const modKey = nextKey("mod");
      const nextNum = modulesList.querySelectorAll(":scope > [data-module-card]").length + 1;
      const card = replaceToken(moduleTemplate.innerHTML, {
        __MOD_KEY__: modKey,
        __MOD_NUM__: nextNum,
      });
      initFieldValidation(card);
      modulesList.appendChild(card);
      syncModulePositions();
      syncModuleQuizUI(card);
      card.querySelector('[data-mod-field="title"]')?.focus();
      markDirty();
      announceStatus(numbered(labels.labelModuleAdded || "Module __value__ added.", nextNum));
      return;
    }

    const moveModBtn = event.target.closest("[data-move-module]");
    if (moveModBtn) {
      const modCard = moveModBtn.closest("[data-module-card]");
      if (modCard && reorderCard(modCard, moveModBtn.dataset.moveModule, syncModulePositions)) {
        announceStatus((labels.labelModuleOrder || "Module order updated."));
      }
      return;
    }

    const removeModBtn = event.target.closest("[data-remove-module]");
    if (removeModBtn) {
      const modCard = removeModBtn.closest("[data-module-card]");
      if (modCard) {
        const nextFocus = modCard.nextElementSibling?.querySelector('[data-mod-field="title"]')
          || modCard.previousElementSibling?.querySelector('[data-mod-field="title"]')
          || form.querySelector("[data-add-module]");
        modCard.remove();
        syncModulePositions();
        nextFocus?.focus();
        markDirty();
        announceStatus((labels.labelModuleRemoved || "Module removed."));
      }
      return;
    }

    const addLessonBtn = event.target.closest("[data-add-lesson]");
    if (addLessonBtn && lessonTemplate) {
      const modCard = addLessonBtn.closest("[data-module-card]");
      const lessonList = modCard?.querySelector("[data-lesson-list]");
      if (!modCard || !lessonList) return;
      const lessonKey = nextKey("lesson");
      const nextNum = lessonList.querySelectorAll(":scope > [data-lesson-card]").length + 1;
      const lessonCard = replaceToken(lessonTemplate.innerHTML, {
        __LESSON_KEY__: lessonKey,
        __LESSON_NUM__: nextNum,
      });
      initFieldValidation(lessonCard);
      lessonList.appendChild(lessonCard);
      syncModulePositions();
      lessonCard.querySelector('[data-lesson-field="title"]')?.focus();
      markDirty();
      announceStatus(numbered(labels.labelLessonAdded || "Lesson __value__ added.", nextNum));
      return;
    }

    const moveLessonBtn = event.target.closest("[data-move-lesson]");
    if (moveLessonBtn) {
      const lessonCard = moveLessonBtn.closest("[data-lesson-card]");
      const modCard = lessonCard?.closest("[data-module-card]");
      if (lessonCard && modCard && reorderCard(lessonCard, moveLessonBtn.dataset.moveLesson, () => syncLessonPositions(modCard))) {
        announceStatus((labels.labelLessonOrder || "Lesson order updated."));
      }
      return;
    }

    const removeLessonBtn = event.target.closest("[data-remove-lesson]");
    if (removeLessonBtn) {
      const lessonCard = removeLessonBtn.closest("[data-lesson-card]");
      const modCard = lessonCard?.closest("[data-module-card]");
      if (lessonCard && modCard) {
        const nextFocus = lessonCard.nextElementSibling?.querySelector('[data-lesson-field="title"]')
          || lessonCard.previousElementSibling?.querySelector('[data-lesson-field="title"]')
          || modCard.querySelector("[data-add-lesson]");
        lessonCard.remove();
        syncModulePositions();
        nextFocus?.focus();
        markDirty();
        announceStatus((labels.labelLessonRemoved || "Lesson removed."));
      }
      return;
    }

    const toggleQuizBtn = event.target.closest("[data-toggle-module-quiz]");
    if (toggleQuizBtn) {
      const modCard = toggleQuizBtn.closest("[data-module-card]");
      const panel = modCard?.querySelector("[data-module-quiz-panel]");
      if (!modCard || !panel) return;
      panel.hidden = !panel.hidden;
      if (!panel.hidden) {
        const quizTitle = panel.querySelector('[data-quiz-field="title"]');
        const modTitle = modCard.querySelector('[data-mod-field="title"]')?.value?.trim();
        if (quizTitle && !quizTitle.value.trim()) {
          quizTitle.value = modTitle ? `${modTitle} Quiz` : "Module Quiz";
        }
        syncModuleQuizUI(modCard);
        quizTitle?.focus();
        announceStatus((labels.labelQuizIncluded || "Module quiz included."));
      } else {
        syncModuleQuizUI(modCard);
        announceStatus((labels.labelQuizRemoved || "Module quiz removed."));
      }
      markDirty();
      return;
    }

    const addQBtn = event.target.closest("[data-add-question]");
    if (addQBtn && questionTemplate) {
      const scope = addQBtn.dataset.addQuestion;
      const targetList = scope === "quiz"
        ? addQBtn.closest("[data-module-quiz-panel]")?.querySelector("[data-quiz-questions-list]")
        : finalQuestionsList;
      if (!targetList) return;
      const qKey = nextKey("q");
      const nextNum = targetList.querySelectorAll(":scope > [data-question-card]").length + 1;
      const card = replaceToken(questionTemplate.innerHTML, {
        __Q_KEY__: qKey,
        __Q_NUM__: nextNum,
      });
      initFieldValidation(card);
      targetList.appendChild(card);
      syncQuestionListPositions(targetList, true);
      card.querySelector('[data-q-field="prompt"]')?.focus();
      markDirty();
      announceStatus(numbered(labels.labelQuestionAdded || "Question __value__ added.", nextNum));
      return;
    }

    const moveQBtn = event.target.closest("[data-move-question]");
    if (moveQBtn) {
      const qCard = moveQBtn.closest("[data-question-card]");
      const qList = qCard?.parentElement;
      if (qCard && qList && reorderCard(qCard, moveQBtn.dataset.moveQuestion, () => syncQuestionListPositions(qList, true))) {
        announceStatus((labels.labelQuestionOrder || "Question order updated."));
      }
      return;
    }

    const removeQBtn = event.target.closest("[data-remove-question]");
    if (removeQBtn) {
      const qCard = removeQBtn.closest("[data-question-card]");
      const qList = qCard?.parentElement;
      if (qCard && qList) {
        const nextFocus = qCard.nextElementSibling?.querySelector('[data-q-field="prompt"]')
          || qCard.previousElementSibling?.querySelector('[data-q-field="prompt"]')
          || qList.parentElement?.querySelector("[data-add-question]");
        qCard.remove();
        syncQuestionListPositions(qList, true);
        nextFocus?.focus();
        markDirty();
        announceStatus((labels.labelQuestionRemoved || "Question removed."));
      }
      return;
    }

    const addOptBtn = event.target.closest("[data-add-option]");
    if (addOptBtn) {
      const qCard = addOptBtn.closest("[data-question-card]");
      if (qCard && !(qCard.dataset.isFrozen === "true" && qCard.dataset.useBank === "true")) {
        appendOptionRow(qCard, true);
      }
      return;
    }

    const removeOptBtn = event.target.closest("[data-remove-option]");
    if (removeOptBtn) {
      const qCard = removeOptBtn.closest("[data-question-card]");
      const optionList = qCard?.querySelector("[data-option-list]");
      const row = removeOptBtn.closest("[data-option-row]");
      if (!qCard || !optionList || !row) return;
      if (qCard.dataset.isFrozen === "true" && qCard.dataset.useBank === "true") return;
      const rows = Array.from(optionList.querySelectorAll("[data-option-row]"));
      if (rows.length <= 2) return;
      const wasCorrect = Boolean(row.querySelector("[data-option-correct]")?.checked);
      row.remove();
      const remaining = Array.from(optionList.querySelectorAll("[data-option-row]"));
      if (wasCorrect && remaining[0] && qCard.querySelector('[data-q-field="question_type"]').value !== "MULTIPLE_CHOICE") {
        const firstRadio = remaining[0].querySelector("[data-option-correct]");
        if (firstRadio) firstRadio.checked = true;
      }
      syncQuestionCardUI(qCard, true);
      qCard.querySelector("[data-add-option]")?.focus();
      markDirty();
      return;
    }

    const openBankBtn = event.target.closest("[data-open-bank-dialog]");
    if (openBankBtn && bankDialog) {
      const scope = openBankBtn.dataset.openBankDialog;
      activeBankTargetList = scope === "quiz"
        ? openBankBtn.closest("[data-module-quiz-panel]")?.querySelector("[data-quiz-questions-list]")
        : finalQuestionsList;
      refreshBankPickerItems();
      bankDialog.showModal();
      return;
    }
  });

  form.addEventListener("change", (event) => {
    const lessonTypeSelect = event.target.closest('[data-lesson-field="content_type"]');
    if (lessonTypeSelect) {
      const lessonCard = lessonTypeSelect.closest("[data-lesson-card]");
      if (lessonCard) syncLessonTypeUI(lessonCard);
      return;
    }

    const qTypeSelect = event.target.closest('[data-q-field="question_type"]');
    if (qTypeSelect) {
      const qCard = qTypeSelect.closest("[data-question-card]");
      if (qCard) handleQuestionTypeChange(qCard);
      return;
    }

    const customizeCheckbox = event.target.closest("[data-customize-revision]");
    if (customizeCheckbox) {
      const qCard = customizeCheckbox.closest("[data-question-card]");
      if (qCard) {
        qCard.dataset.useBank = customizeCheckbox.checked ? "false" : "true";
        syncQuestionCardUI(qCard, true);
      }
    }
  });

  /* ---- Question Bank <dialog> picker ---- */
  function refreshBankPickerItems() {
    if (!bankQuestionList || !activeBankTargetList) return;
    const existingQuestionIds = new Set();
    const existingRevIds = new Set();
    activeBankTargetList.querySelectorAll(":scope > [data-question-card]").forEach((card) => {
      if (card.dataset.questionId) existingQuestionIds.add(card.dataset.questionId);
      if (card.dataset.revisionId) existingRevIds.add(card.dataset.revisionId);
    });

    const query = (bankSearchInput?.value || "").trim().toLowerCase();
    let visibleCount = 0;
    const items = Array.from(bankQuestionList.querySelectorAll("[data-bank-item]"));
    items.forEach((li) => {
      const hay = `${li.dataset.code || ""} ${li.dataset.topic || ""} ${li.dataset.prompt || ""}`.toLowerCase();
      const matched = (activeBankTargetList === finalQuestionsList || supportsQuiz(li.dataset.questionType))
        && (!query || hay.includes(query));
      li.hidden = !matched;
      if (matched) visibleCount += 1;

      const btn = li.querySelector("[data-add-bank-question]");
      if (btn) {
        const already = existingRevIds.has(li.dataset.revisionId) || existingQuestionIds.has(li.dataset.questionId);
        btn.disabled = already;
        btn.textContent = already ? (labels.labelAlreadyAdded || "Already added") : (labels.labelAddToAssessment || "Add to Assessment");
      }
    });
    if (bankResultsCount) {
      bankResultsCount.textContent = items.length
        ? (items.length === 1
          ? labels.labelOneFrozenQuestion || "Showing __visible__ of __total__ frozen question"
          : labels.labelFrozenQuestions || "Showing __visible__ of __total__ frozen questions")
          .replace("__visible__", String(visibleCount)).replace("__total__", String(items.length))
        : (labels.labelNoBankQuestions || "No active frozen questions in Question Bank.");
    }
  }

  if (bankDialog) {
    document.querySelectorAll("[data-close-bank-dialog]").forEach((btn) => {
      btn.addEventListener("click", () => bankDialog.close("close"));
    });
    bankSearchInput?.addEventListener("input", refreshBankPickerItems);

    // Fallback light dismiss when closedby="any" is unsupported
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      let pressedOutside = false;
      const isOutside = (e) => {
        const r = bankDialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      bankDialog.addEventListener("pointerdown", (e) => {
        pressedOutside = isOutside(e);
      });
      bankDialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && isOutside(e)) bankDialog.close("dismiss");
      });
    }

    bankDialog.addEventListener("close", () => {
      bankDialog.returnValue = "";
    });

    bankQuestionList?.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-add-bank-question]");
      if (!btn || !questionTemplate || !activeBankTargetList) return;
      const revId = btn.dataset.addBankQuestion;
      const item = bankByRevId.get(String(revId));
      if (!item || (activeBankTargetList !== finalQuestionsList && !supportsQuiz(item.question_type))) return;

      const qKey = nextKey("bank");
      const nextNum = activeBankTargetList.querySelectorAll(":scope > [data-question-card]").length + 1;
      const card = replaceToken(questionTemplate.innerHTML, {
        __Q_KEY__: qKey,
        __Q_NUM__: nextNum,
      });

      card.dataset.questionId = String(item.question_id || "");
      card.dataset.revisionId = String(item.revision_id || "");
      card.dataset.revisionStatus = "FROZEN";
      card.dataset.revisionNumber = String(item.revision_number || 1);
      card.dataset.isFrozen = "true";
      card.dataset.useBank = "true";
      card.dataset.hasLoadedOptions = "false";

      const revNumSpan = card.querySelector("[data-frozen-rev-num]");
      if (revNumSpan) revNumSpan.textContent = String(item.revision_number || 1);

      const typeSelect = card.querySelector('[data-q-field="question_type"]');
      const codeInput = card.querySelector('[data-q-field="code"]');
      const topicInput = card.querySelector('[data-q-field="topic"]');
      const promptInput = card.querySelector('[data-q-field="prompt"]');

      if (typeSelect) typeSelect.value = item.question_type || "SINGLE_CHOICE";
      if (codeInput) {
        codeInput.value = item.code || "";
        codeInput.readOnly = true;
      }
      if (topicInput) topicInput.value = item.topic || "";
      if (promptInput) promptInput.value = item.prompt || "";

      const optList = card.querySelector("[data-option-list]");
      if (optList) optList.innerHTML = "";

      initFieldValidation(card);
      activeBankTargetList.appendChild(card);
      syncQuestionListPositions(activeBankTargetList, true);
      refreshBankPickerItems();
      markDirty();
      announceStatus(numbered(labels.labelBankQuestionAdded || "Added question __value__ from Question Bank.", item.code));
    });
  }

  /* ---- Serialization into builder_payload JSON ---- */
  function readQuestionCard(qCard) {
    const isFrozen = qCard.dataset.isFrozen === "true";
    const useBank = qCard.dataset.useBank === "true";
    const hasLoadedOptions = qCard.dataset.hasLoadedOptions === "true";
    const qtype = qCard.querySelector('[data-q-field="question_type"]')?.value || "SINGLE_CHOICE";
    const options = [];
    if (!writtenQuestion(qtype) && (hasLoadedOptions || !isFrozen)) {
      qCard.querySelectorAll("[data-option-row]").forEach((row) => {
        const text = row.querySelector("[data-option-text]")?.value || "";
        if (!text.trim() && !row.dataset.optionId) return;
        options.push({
          id: row.dataset.optionId ? Number(row.dataset.optionId) : null,
          position: options.length + 1,
          text,
          is_correct: Boolean(row.querySelector("[data-option-correct]")?.checked),
        });
      });
    }

    return {
      id: qCard.dataset.itemId ? Number(qCard.dataset.itemId) : null,
      question_id: qCard.dataset.questionId ? Number(qCard.dataset.questionId) : null,
      question_revision_id: qCard.dataset.revisionId ? Number(qCard.dataset.revisionId) : null,
      use_bank_revision: Boolean(isFrozen && useBank),
      code: qCard.querySelector('[data-q-field="code"]')?.value || "",
      topic: qCard.querySelector('[data-q-field="topic"]')?.value || "",
      question_type: qtype,
      prompt: qCard.querySelector('[data-q-field="prompt"]')?.value || "",
      explanation: qCard.querySelector('[data-q-field="explanation"]')?.value || "",
      points: qCard.querySelector('[data-q-field="points"]')?.value || "1.00",
      evaluation_criteria: qtype === "DESCRIPTIVE"
        ? qCard.querySelector('[data-q-field="evaluation_criteria"]')?.value || ""
        : "",
      minimum_passing_points: qtype === "DESCRIPTIVE"
        ? qCard.querySelector('[data-q-field="minimum_passing_points"]')?.value || null
        : null,
      options,
    };
  }

  function serializePayload() {
    const trainingIdRaw = form.dataset.trainingId;
    const versionIdRaw = form.dataset.versionId;
    const roleIds = Array.from(form.querySelectorAll("[data-job-role-checkbox]:checked"))
      .map((cb) => Number(cb.value))
      .filter((n) => Number.isInteger(n) && n > 0);

    const type = deliveryType();
    const isPhysicalOnly = type === "PHYSICAL";

    const modules = Array.from(modulesList.querySelectorAll(":scope > [data-module-card]")).map((modCard, modIdx) => {
      const lessons = Array.from(modCard.querySelectorAll("[data-lesson-list] > [data-lesson-card]")).map(
        (lessonCard, lessonIdx) => {
          const lessonKey = lessonCard.dataset.lessonKey;
          const fileInput = lessonCard.querySelector("[data-lesson-file]");
          const uploadName = fileInput ? fileInput.name : `lesson_video_${lessonKey}`;
          const contentType = lessonCard.querySelector('[data-lesson-field="content_type"]')?.value || "VIDEO";
          return {
            id: lessonCard.dataset.lessonId ? Number(lessonCard.dataset.lessonId) : null,
            title: lessonCard.querySelector('[data-lesson-field="title"]')?.value || "",
            position: lessonIdx + 1,
            content_type: contentType,
            body: contentType === "TEXT" ? (lessonCard.querySelector('[data-lesson-field="body"]')?.value || "") : "",
            is_required: Boolean(lessonCard.querySelector('[data-lesson-field="is_required"]')?.checked),
            minimum_watch_percent: lessonCard.querySelector('[data-lesson-field="minimum_watch_percent"]')?.value || "90.00",
            video_upload_key: uploadName,
            keep_existing_video: lessonCard.dataset.hasExistingVideo === "true",
          };
        },
      );

      const quizPanel = modCard.querySelector("[data-module-quiz-panel]");
      let quiz = null;
      if (quizPanel && !quizPanel.hidden) {
        const quizTimeRaw = quizPanel.querySelector('[data-quiz-field="time_limit_minutes"]')?.value?.trim() || "";
        const quizQuestions = Array.from(
          quizPanel.querySelectorAll("[data-quiz-questions-list] > [data-question-card]"),
        ).map(readQuestionCard);
        quiz = {
          id: quizPanel.dataset.quizId ? Number(quizPanel.dataset.quizId) : null,
          title: quizPanel.querySelector('[data-quiz-field="title"]')?.value || "",
          pass_percentage: quizPanel.querySelector('[data-quiz-field="pass_percentage"]')?.value || "80.00",
          max_attempts: quizPanel.querySelector('[data-quiz-field="max_attempts"]')?.value || "3",
          time_limit_minutes: quizTimeRaw || null,
          is_required: Boolean(quizPanel.querySelector('[data-quiz-field="is_required"]')?.checked),
          shuffle_questions: Boolean(quizPanel.querySelector('[data-quiz-field="shuffle_questions"]')?.checked),
          shuffle_options: Boolean(quizPanel.querySelector('[data-quiz-field="shuffle_options"]')?.checked),
          questions: quizQuestions,
        };
      }

      return {
        id: modCard.dataset.moduleId ? Number(modCard.dataset.moduleId) : null,
        title: modCard.querySelector('[data-mod-field="title"]')?.value || "",
        description: modCard.querySelector('[data-mod-field="description"]')?.value || "",
        position: modIdx + 1,
        lessons,
        quiz,
      };
    });

    const finalSettings = document.getElementById("final-assessment-settings");
    const finalTimeRaw = document.getElementById("id_final_time_limit")?.value?.trim() || "";
    const finalQuestions = Array.from(finalQuestionsList.querySelectorAll(":scope > [data-question-card]")).map(
      readQuestionCard,
    );

    const payload = {
      version_lock_token: lockTokenInput ? lockTokenInput.value : "",
      training: {
        id: trainingIdRaw ? Number(trainingIdRaw) : null,
        code: document.getElementById("id_training_code")?.value || "",
        catalog_title: document.getElementById("id_catalog_title")?.value || "",
        category: document.getElementById("id_training_category")?.value || "",
        description: document.getElementById("id_training_description")?.value || "",
        is_active: Boolean(document.getElementById("id_training_is_active")?.checked),
        target_job_role_ids: roleIds,
      },
      version: {
        id: versionIdRaw ? Number(versionIdRaw) : null,
        title: document.getElementById("id_version_title")?.value || "",
        change_summary: document.getElementById("id_version_change_summary")?.value || "",
        description: document.getElementById("id_version_description")?.value || "",
        learning_objectives: document.getElementById("id_learning_objectives")?.value || "",
        delivery_type: type,
        physical_delivery_notes: valueOf("id_physical_delivery_notes"),
        attendance_required: checkedId("id_attendance_required"),
        practical_evaluation_criteria: valueOf("id_practical_evaluation_criteria"),
        practical_maximum_marks: valueOf("id_practical_maximum_marks"),
        practical_passing_marks: valueOf("id_practical_passing_marks"),
        version_lock_token: lockTokenInput ? lockTokenInput.value : "",
      },
      modules: isPhysicalOnly ? [] : modules,
      final_assessment: isPhysicalOnly ? null : {
        id: finalSettings?.dataset.finalId ? Number(finalSettings.dataset.finalId) : null,
        title: document.getElementById("id_final_title")?.value || "Final Assessment",
        pass_percentage: "100.00",
        max_attempts: document.getElementById("id_final_max_attempts")?.value || "3",
        time_limit_minutes: finalTimeRaw || null,
        is_required: true,
        shuffle_questions: true,
        shuffle_options: true,
        questions: finalQuestions,
      },
    };

    if (payloadInput) payloadInput.value = JSON.stringify(payload);
    return payload;
  }

  /* ---- Readiness Checklist & Publish Confirmation Dialog ---- */
  function collectPublishWarnings() {
    const warnings = [];
    const type = deliveryType();
    if (type !== "DIGITAL") {
      if (!valueOf("id_physical_delivery_notes")) {
        warnings.push((labels.labelPhysicalInstructions || "Provide physical training instructions."));
      }
      const criteria = valueOf("id_practical_evaluation_criteria");
      const maximum = Number(valueOf("id_practical_maximum_marks"));
      const passing = Number(valueOf("id_practical_passing_marks"));
      const practicalConfigured = Boolean(criteria || maximum || passing);
      if (practicalConfigured && !(criteria && maximum > 0 && passing > 0 && passing <= maximum)) {
        warnings.push((labels.labelPracticalCriteria || "Enter practical criteria, maximum marks and passing marks within the maximum."));
      } else if (!practicalConfigured && !checkedId("id_attendance_required")) {
        warnings.push((labels.labelAttendanceOrPractical || "Require attendance, a practical evaluation, or both."));
      }
    }
    if (type === "PHYSICAL") return warnings;
    const modCards = Array.from(modulesList.querySelectorAll(":scope > [data-module-card]"));
    if (modCards.length === 0) {
      warnings.push((labels.labelModuleRequired || "Add at least one module with at least one lesson before publishing."));
    } else if (modCards.some((card) => card.querySelectorAll("[data-lesson-list] > [data-lesson-card]").length === 0)) {
      warnings.push((labels.labelLessonRequired || "Every module must contain at least one lesson before publishing."));
    }
    if (!valueOf("id_final_time_limit")) warnings.push((labels.labelExamDuration || "Set the final assessment duration."));
    const finalQuestions = Array.from(finalQuestionsList.querySelectorAll("[data-question-card]"), readQuestionCard);
    if (!finalQuestions.some((question) => !writtenQuestion(question.question_type))) {
      warnings.push((labels.labelObjectiveRequired || "Add at least one objective question to the final assessment."));
    }
    if (finalQuestions.some((question) => question.question_type === "DESCRIPTIVE"
        && (!question.evaluation_criteria.trim() || !question.minimum_passing_points
          || Number(question.minimum_passing_points) > Number(question.points)))) {
      warnings.push((labels.labelDescriptiveCriteria || "Set valid evaluation criteria and minimum passing points for every descriptive question."));
    }
    return warnings;
  }

  function updateReadinessSummary() {
    if (!readinessList) return;
    const warnings = collectPublishWarnings();
    const items = warnings.length ? warnings : [(labels.labelServerCheck || "The server will verify the saved requirements before publication.")];
    readinessList.replaceChildren(...items.map((message) => {
      const li = document.createElement("li");
      li.textContent = message;
      return li;
    }));
  }

  if (publishBtn && publishDialog) {
    document.querySelectorAll("[data-close-publish-dialog]").forEach((btn) => {
      btn.addEventListener("click", () => publishDialog.close("cancel"));
    });

    publishBtn.addEventListener("click", (event) => {
      event.preventDefault();
      // Open collapsed sections that contain invalid fields before browser validation runs
      form.querySelectorAll("details.builder-section").forEach((details) => {
        if (!details.open && details.querySelector(":invalid")) {
          details.open = true;
        }
      });
      if (!form.reportValidity()) return;

      const warnings = collectPublishWarnings();
      if (publishWarnings) {
        publishWarnings.innerHTML = "";
        if (warnings.length) {
          const heading = document.createElement("strong");
          heading.textContent = (labels.labelReadinessChecks || "Publication readiness checks:");
          const ul = document.createElement("ul");
          warnings.forEach((msg) => {
            const li = document.createElement("li");
            li.textContent = msg;
            ul.appendChild(li);
          });
          publishWarnings.append(heading, ul);
          publishWarnings.hidden = false;
        } else {
          publishWarnings.hidden = true;
        }
      }
      publishDialog.showModal();
    });

    publishDialog.addEventListener("close", () => {
      const decision = publishDialog.returnValue;
      publishDialog.returnValue = "";
      if (decision === "confirm") {
        serializePayload();
        if (confirmedActionInput) {
          confirmedActionInput.name = "submit_action";
          confirmedActionInput.value = "publish";
          confirmedActionInput.disabled = false;
        }
        isSubmitting = true;
        form.submit();
      }
    });
  }

  form.addEventListener("click", (event) => {
    const submitBtn = event.target.closest('button[type="submit"]');
    if (submitBtn && submitBtn !== publishBtn) {
      form.querySelectorAll("details.builder-section").forEach((details) => {
        if (!details.open && details.querySelector(":invalid")) {
          details.open = true;
        }
      });
    }
  });

  form.addEventListener("submit", () => {
    form.querySelectorAll("details.builder-section").forEach((details) => {
      if (!details.open && details.querySelector(":invalid")) {
        details.open = true;
      }
    });
    serializePayload();
    isSubmitting = true;
  });

  window.addEventListener("beforeunload", (event) => {
    if (isDirty && !isSubmitting) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  /* ---- Initial hydration ---- */
  initFieldValidation(form);
  syncDeliveryUI();
  Array.from(modulesList.querySelectorAll(":scope > [data-module-card]")).forEach(syncModuleQuizUI);
  syncModulePositions();
  syncQuestionListPositions(finalQuestionsList, true);
  serializePayload();
})();
