$(function () {
  "use strict";

  /* ------------------------------------------------------------------
     Column 1: expand / collapse courses
     ------------------------------------------------------------------ */
  $(".annotate-course__toggle").on("click", function () {
    const $btn = $(this);
    const expanded = $btn.attr("aria-expanded") === "true";
    $btn.attr("aria-expanded", expanded ? "false" : "true");
    $btn.closest(".annotate-course").toggleClass("is-expanded", !expanded);
    $("#" + $btn.attr("aria-controls")).prop("hidden", expanded);
  });

  /* ------------------------------------------------------------------
     Column 2: loading spinner
     ------------------------------------------------------------------ */
  const $loader = $("#log-loader");

  // Replaced below once a log can be edited; checked before leaving a log.
  let hasUnsavedEdits = function () { return false; };
  const DISCARD_PROMPT = "You have unsaved edits to this log. Discard them?";

  function showLoader(text) {
    $("#log-loader-text").text(text);
    $loader.prop("hidden", false);
  }

  // Clicking an assignment is a full page load; show the spinner right away
  // (in place of whatever column 2 currently holds) so it's clear the logs
  // are on their way.
  $(".annotate-course .entity-item").on("click", function (event) {
    // Let new-tab / new-window clicks behave normally.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;

    if (hasUnsavedEdits() && !window.confirm(DISCARD_PROMPT)) {
      event.preventDefault();
      return;
    }
    hasUnsavedEdits = function () { return false; }; // already confirmed; skip beforeunload

    $(".annotate-course .entity-item").removeClass("is-pending");
    $(this).addClass("is-pending");
    $("#log-col-body").children().not($loader).addClass("is-hidden-for-loading");
    $(".log-nav").addClass("is-hidden-for-loading");
    showLoader("Loading logs…");
  });

  // Coming back via the back/forward cache restores the page as it was left,
  // spinner included: undo the click state.
  $(window).on("pageshow", function (event) {
    if (!event.originalEvent.persisted) return;
    $(".is-pending").removeClass("is-pending");
    $(".is-hidden-for-loading").removeClass("is-hidden-for-loading");
    $loader.prop("hidden", !$("#log-body").length || !$("#log-body").prop("hidden"));
  });

  const data = JSON.parse($("#annotate-data").text() || "{}");
  const logIds = data.log_ids || [];
  let allTags = data.tags || [];

  // Nothing else to wire up unless an assignment with logs is open.
  if (!logIds.length) return;

  /* ------------------------------------------------------------------
     State
     ------------------------------------------------------------------ */
  let index = 0;
  let current = null; // the loaded log: {log_id, ai_log, added, tags, comments}

  const params = new URLSearchParams(window.location.search);
  const startAt = parseInt(params.get("log"), 10);
  if (startAt >= 1 && startAt <= logIds.length) index = startAt - 1;

  const $logBody = $("#log-body");
  const $logMeta = $("#log-meta");
  const $logToolbar = $("#log-toolbar");
  const $logError = $("#log-error");
  const $position = $("#log-position");
  const $prev = $("#prev-log-btn");
  const $next = $("#next-log-btn");

  function apiError(xhr, fallback) {
    return xhr?.responseJSON?.error || fallback;
  }

  function setStatus($el, message, type) {
    $el.text(message || "").removeClass("is-success is-error");
    if (type) $el.addClass("is-" + type);
  }

  /* ------------------------------------------------------------------
     Column 2: log navigation
     ------------------------------------------------------------------ */
  function loadLog(i) {
    index = i;
    const logId = logIds[index];

    $position.text("Log " + (index + 1) + " of " + logIds.length);
    $prev.prop("disabled", index === 0);
    $next.prop("disabled", index === logIds.length - 1);

    params.set("log", index + 1);
    window.history.replaceState(null, "", window.location.pathname + "?" + params.toString());

    current = null;
    exitEditMode();
    viewingOriginal = false;
    $logBody.attr("aria-busy", "true").prop("hidden", true).text("");
    showLoader("Loading log…");
    $logMeta.text("");
    $logToolbar.prop("hidden", true);
    $logError.prop("hidden", true).text("");
    renderAnnotations(null);
    setStatus($("#tag-status"), "");
    setStatus($("#comment-status"), "");

    $.getJSON("/api/annotate/log/" + encodeURIComponent(logId))
      .done(function (resp) {
        if (logIds[index] !== logId) return; // user already moved on
        current = resp;
        $loader.prop("hidden", true);
        $logBody.attr("aria-busy", "false").prop("hidden", false);
        renderLogBody();
        $logBody.scrollTop(0);
        $logBody.closest(".col__body").scrollTop(0);
        renderLogMeta(resp);
        $logToolbar.prop("hidden", false);
        renderAnnotations(resp);
      })
      .fail(function (xhr) {
        if (logIds[index] !== logId) return;
        $loader.prop("hidden", true);
        $logBody.attr("aria-busy", "false").prop("hidden", false).text("");
        $logError.prop("hidden", false).text(apiError(xhr, "Couldn't load this log. Please try again."));
      });
  }

  function confirmLeaveLog() {
    return !hasUnsavedEdits() || window.confirm(DISCARD_PROMPT);
  }

  $prev.on("click", function () {
    if (index > 0 && confirmLeaveLog()) loadLog(index - 1);
  });

  $next.on("click", function () {
    if (index < logIds.length - 1 && confirmLeaveLog()) loadLog(index + 1);
  });

  /* ------------------------------------------------------------------
     Column 2: editing the log text
     ------------------------------------------------------------------ */
  const $editor = $("#log-editor");
  const $editBtn = $("#edit-log-btn");
  const $cancelEditBtn = $("#cancel-edit-btn");
  const $saveEditBtn = $("#save-edit-btn");
  const $editStatus = $("#log-edit-status");
  const $viewOriginalBtn = $("#view-original-btn");
  const $originalNote = $("#original-note");
  let editing = false;
  let saving = false;
  let viewingOriginal = false;

  // Shows either the current (possibly edited) text or the student's
  // original, and keeps the toggle + Edit buttons in step.
  function renderLogBody() {
    const hasOriginal = !!(current && current.ai_log_original !== null && current.ai_log_original !== undefined);
    if (!hasOriginal) viewingOriginal = false;

    $logBody
      .text(current ? (viewingOriginal ? current.ai_log_original : current.ai_log) : "")
      .toggleClass("is-original", viewingOriginal);
    $originalNote.prop("hidden", !viewingOriginal);

    $viewOriginalBtn
      .prop("hidden", !hasOriginal || editing)
      .attr("aria-pressed", viewingOriginal ? "true" : "false")
      .text(viewingOriginal ? "View edited" : "View original");
    $editBtn.prop("hidden", editing || viewingOriginal);
  }

  $viewOriginalBtn.on("click", function () {
    if (!current || editing) return;
    viewingOriginal = !viewingOriginal;
    renderLogBody();
  });

  hasUnsavedEdits = function () {
    return editing && !!current && $editor.val() !== current.ai_log;
  };

  function renderLogMeta(log) {
    let text = "Submitted " + log.added;
    if (log.last_edit) {
      text += " \u00b7 Edited by " + (log.last_edit.by || "an annotator") + " on " + log.last_edit.added;
    }
    $logMeta.text(text);
  }

  function setEditMode(on) {
    editing = on;
    $editBtn.prop("hidden", on || viewingOriginal);
    $viewOriginalBtn.prop("hidden", on || !(current && current.ai_log_original != null));
    $cancelEditBtn.prop("hidden", !on);
    $saveEditBtn.prop("hidden", !on);
    $logBody.prop("hidden", on);
    $editor.prop("hidden", !on);
  }

  function exitEditMode() {
    saving = false;
    $saveEditBtn.prop("disabled", false).text("Save");
    $cancelEditBtn.prop("disabled", false);
    setStatus($editStatus, "");
    if (editing) setEditMode(false);
  }

  $editBtn.on("click", function () {
    if (!current) return;
    setStatus($editStatus, "");
    $editor.val(current.ai_log);
    setEditMode(true);
    // Match the editor to the rendered log's height so the page doesn't jump.
    $editor.css("height", Math.max($logBody.outerHeight() || 0, 0) || "");
    $editor.trigger("focus");
    $editor[0].setSelectionRange(0, 0);
    $editor.scrollTop(0);
  });

  $cancelEditBtn.on("click", function () {
    if (saving) return;
    if (hasUnsavedEdits() && !window.confirm(DISCARD_PROMPT)) return;
    exitEditMode();
  });

  $saveEditBtn.on("click", function () {
    if (!current || saving) return;

    const text = $editor.val();
    if (!text.trim()) {
      setStatus($editStatus, "The log cannot be empty.", "error");
      return;
    }

    if (text === current.ai_log) {
      exitEditMode();
      return;
    }

    const logId = current.log_id;
    saving = true;
    $saveEditBtn.prop("disabled", true).text("Saving…");
    $cancelEditBtn.prop("disabled", true);
    setStatus($editStatus, "");

    $.ajax({
      url: "/api/annotate/log/" + encodeURIComponent(logId),
      method: "PUT",
      contentType: "application/json",
      data: JSON.stringify({ ai_log: text, version: current.version }),
    })
      .done(function (resp) {
        if (current?.log_id !== logId) return;
        current.ai_log = resp.ai_log;
        current.version = resp.version;
        current.last_edit = resp.last_edit;
        current.ai_log_original = resp.ai_log_original;
        renderLogMeta(current);
        exitEditMode();
        renderLogBody();
        setStatus($editStatus, "Edits saved.", "success");
      })
      .fail(function (xhr) {
        if (current?.log_id !== logId) return;
        saving = false;
        $saveEditBtn.prop("disabled", false).text("Save");
        $cancelEditBtn.prop("disabled", false);
        setStatus($editStatus, apiError(xhr, "Couldn't save your edits. Please try again."), "error");
      });
  });

  $editor.on("keydown", function (event) {
    if ((event.metaKey || event.ctrlKey) && (event.key === "s" || event.key === "Enter")) {
      event.preventDefault();
      $saveEditBtn.trigger("click");
    } else if (event.key === "Escape") {
      $cancelEditBtn.trigger("click");
    }
  });

  $(window).on("beforeunload", function (event) {
    if (hasUnsavedEdits()) {
      event.preventDefault();
      return DISCARD_PROMPT;
    }
  });

  // Arrow keys move between logs, unless the annotator is typing.
  $(document).on("keydown", function (event) {
    if ($(event.target).is("input, textarea, select, [contenteditable]")) return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "ArrowLeft") $prev.trigger("click");
    if (event.key === "ArrowRight") $next.trigger("click");
  });

  /* ------------------------------------------------------------------
     Column 3: render tags + comments
     ------------------------------------------------------------------ */
  function renderAnnotations(log) {
    const enabled = !!log;
    $("#tag-input, #comment-input, #comment-submit-btn").prop("disabled", !enabled);
    renderTags(log ? log.tags : []);
    renderComments(log ? log.comments : [], enabled);
  }

  function applyAnnotations(resp) {
    if (!current) return;
    current.tags = resp.tags;
    current.comments = resp.comments;
    renderAnnotations(current);
  }

  // Each tag gets a stable color from a fixed palette (see .tag-color-N in
  // dashboard.css), derived from its id so it looks the same on every log
  // and for every annotator.
  const TAG_COLOR_COUNT = 8;

  function tagColorClass(tagId) {
    let hash = 0;
    for (let i = 0; i < tagId.length; i++) {
      hash = (hash * 31 + tagId.charCodeAt(i)) >>> 0;
    }
    return "tag-color-" + (hash % TAG_COLOR_COUNT);
  }

  function renderTags(tags) {
    const $wrap = $("#applied-tags").empty();

    if (!tags.length) {
      $wrap.append($("<p>", { class: "annotation-empty", text: current ? "No tags yet." : "" }));
      return;
    }

    tags.forEach(function (tag) {
      const names = tag.applied_by.map(function (a) { return a.name; }).join(", ");
      const $chip = $("<span>", {
        class: "tag-chip " + tagColorClass(tag.tag_id) + (tag.mine ? " tag-chip--mine" : " tag-chip--other"),
        title: "Applied by " + names,
      });

      $chip.append($("<span>", { class: "tag-chip__name", text: tag.name }));

      if (tag.applied_by.length > 1) {
        $chip.append($("<span>", { class: "tag-chip__count", text: tag.applied_by.length }));
      }

      if (tag.mine) {
        $chip.append(
          $("<button>", {
            class: "tag-chip__action",
            type: "button",
            "aria-label": "Remove your " + tag.name + " tag",
            title: "Remove your tag",
            html: "&times;",
          }).on("click", function () { removeTag(tag.tag_id); })
        );
      } else {
        $chip.append(
          $("<button>", {
            class: "tag-chip__action",
            type: "button",
            "aria-label": "Also apply " + tag.name,
            title: "Also apply this tag",
            text: "+",
          }).on("click", function () { addTag(tag.tag_id); })
        );
      }

      $wrap.append($chip);
    });
  }

  function renderComments(comments, enabled) {
    const $list = $("#comment-list").empty();

    if (!comments.length) {
      if (enabled) $list.append($("<li>", { class: "annotation-empty", text: "No comments yet." }));
      return;
    }

    comments.forEach(function (c) {
      const $item = $("<li>", { class: "comment" + (c.mine ? " comment--mine" : "") });
      const $head = $("<div>", { class: "comment__head" });
      $head.append($("<span>", { class: "comment__author", text: c.mine ? "You" : (c.author || "Unknown") }));
      $head.append($("<span>", { class: "comment__time", text: c.added }));
      $item.append($head);
      $item.append($("<p>", { class: "comment__body", text: c.comment }));
      $list.append($item);
    });

    $list.scrollTop($list[0].scrollHeight);
  }

  /* ------------------------------------------------------------------
     Column 3: tag actions
     ------------------------------------------------------------------ */
  const $tagInput = $("#tag-input");
  const $suggestions = $("#tag-suggestions");
  const $tagStatus = $("#tag-status");
  let highlighted = -1;
  let tagBusy = false;

  function normalize(name) {
    return name.trim().replace(/\s+/g, " ");
  }

  function suggestionItems() {
    const query = normalize($tagInput.val()).toLowerCase();
    const mine = new Set((current?.tags || []).filter(function (t) { return t.mine; }).map(function (t) { return t.tag_id; }));

    const items = allTags
      .filter(function (t) { return !mine.has(t.tag_id) && t.name.toLowerCase().includes(query); })
      .slice(0, 50)
      .map(function (t) { return { kind: "existing", tag: t }; });

    const exact = allTags.some(function (t) { return t.name.toLowerCase() === query; });
    if (query && !exact) items.push({ kind: "create", name: normalize($tagInput.val()) });

    return items;
  }

  function closeSuggestions() {
    $suggestions.prop("hidden", true).empty();
    $tagInput.attr("aria-expanded", "false");
    highlighted = -1;
  }

  function renderSuggestions() {
    if (tagBusy) return; // keep the pending item (and its spinner) on screen
    if (!current) return closeSuggestions();

    const items = suggestionItems();
    $suggestions.empty();

    if (!items.length) {
      $suggestions.append($("<li>", { class: "tag-suggestions__empty", text: allTags.length ? "No matching tags." : "Type to create the first tag." }));
    }

    items.forEach(function (item, i) {
      const $li = $("<li>", {
        class: "tag-suggestions__item" + (item.kind === "create" ? " tag-suggestions__item--create" : ""),
        role: "option",
        "data-index": i,
      });

      const $label = $("<span>", { class: "tag-suggestions__label" });
      if (item.kind === "create") {
        $label.append(document.createTextNode("Create tag "));
        $label.append($("<strong>", { text: "“" + item.name + "”" }));
      } else {
        $label.append($("<span>", { class: "tag-dot " + tagColorClass(item.tag.tag_id), "aria-hidden": "true" }));
        $label.append($("<span>", { text: item.tag.name }));
      }
      $li.append($label);

      // mousedown (not click) so the input doesn't blur and close the list first
      $li.on("mousedown", function (event) {
        event.preventDefault();
        chooseSuggestion(item, $li);
      });

      $suggestions.append($li);
    });

    highlighted = items.length && normalize($tagInput.val()) ? 0 : -1;
    updateHighlight();
    $suggestions.prop("hidden", false);
    $tagInput.attr("aria-expanded", "true");
  }

  function updateHighlight() {
    $suggestions.children(".tag-suggestions__item").each(function (i) {
      $(this).toggleClass("is-highlighted", i === highlighted).attr("aria-selected", i === highlighted ? "true" : "false");
      if (i === highlighted) this.scrollIntoView({ block: "nearest" });
    });
  }

  // Spinner at the right of the chosen suggestion while it's being
  // created/applied. The input goes read-only rather than disabled so it
  // keeps focus and the list stays open.
  function markPending($li) {
    if (!$li || !$li.length) return;
    $li.addClass("is-pending").attr("aria-busy", "true");
    $li.append($("<span>", { class: "spinner spinner--small", "aria-hidden": "true" }));
    $tagInput.prop("readonly", true);
  }

  function chooseSuggestion(item, $li) {
    if (!current || tagBusy) return;
    markPending($li);
    if (item.kind === "create") createAndAddTag(item.name);
    else addTag(item.tag.tag_id);
  }

  function finishTagAction() {
    tagBusy = false;
    $tagInput.prop("readonly", false).prop("disabled", !current);
    const $pending = $suggestions.find(".is-pending");
    if ($pending.length) {
      // The request failed or the annotator moved to another log: drop the
      // spinner and refresh the list if it's still in use.
      if ($tagInput.is(":focus") && current) renderSuggestions();
      else closeSuggestions();
    }
  }

  function addTag(tagId) {
    if (!current || tagBusy) return;
    const logId = current.log_id;
    tagBusy = true;
    setStatus($tagStatus, "");

    $.ajax({
      url: "/api/annotate/log/" + encodeURIComponent(logId) + "/tags",
      method: "POST",
      contentType: "application/json",
      data: JSON.stringify({ tag_id: tagId }),
    })
      .done(function (resp) {
        if (current?.log_id !== logId) return;
        $tagInput.val("");
        closeSuggestions();
        applyAnnotations(resp);
      })
      .fail(function (xhr) {
        setStatus($tagStatus, apiError(xhr, "Couldn't add the tag. Please try again."), "error");
      })
      .always(finishTagAction);
  }

  function createAndAddTag(name) {
    if (!current || tagBusy) return;
    tagBusy = true;
    setStatus($tagStatus, "");

    $.ajax({
      url: "/api/annotate/tags",
      method: "POST",
      contentType: "application/json",
      data: JSON.stringify({ name: name }),
    })
      .done(function (resp) {
        if (!allTags.some(function (t) { return t.tag_id === resp.tag.tag_id; })) {
          allTags.push(resp.tag);
          allTags.sort(function (a, b) { return a.name.toLowerCase().localeCompare(b.name.toLowerCase()); });
        }
        tagBusy = false;
        addTag(resp.tag.tag_id);
      })
      .fail(function (xhr) {
        setStatus($tagStatus, apiError(xhr, "Couldn't create the tag. Please try again."), "error");
        finishTagAction();
      });
  }

  function removeTag(tagId) {
    if (!current || tagBusy) return;
    const logId = current.log_id;
    tagBusy = true;
    setStatus($tagStatus, "");

    $.ajax({
      url: "/api/annotate/log/" + encodeURIComponent(logId) + "/tags/" + encodeURIComponent(tagId),
      method: "DELETE",
    })
      .done(function (resp) {
        if (current?.log_id === logId) applyAnnotations(resp);
      })
      .fail(function (xhr) {
        setStatus($tagStatus, apiError(xhr, "Couldn't remove the tag. Please try again."), "error");
      })
      .always(finishTagAction);
  }

  $tagInput.on("focus input", renderSuggestions);
  $tagInput.on("blur", closeSuggestions);

  $tagInput.on("keydown", function (event) {
    const count = $suggestions.children(".tag-suggestions__item").length;

    if (event.key === "ArrowDown" && count) {
      event.preventDefault();
      if ($suggestions.prop("hidden")) renderSuggestions();
      highlighted = (highlighted + 1) % count;
      updateHighlight();
    } else if (event.key === "ArrowUp" && count) {
      event.preventDefault();
      highlighted = (highlighted - 1 + count) % count;
      updateHighlight();
    } else if (event.key === "Enter") {
      event.preventDefault();
      const items = suggestionItems();
      if (highlighted >= 0 && items[highlighted]) {
        chooseSuggestion(items[highlighted], $suggestions.children(".tag-suggestions__item").eq(highlighted));
      }
    } else if (event.key === "Escape") {
      closeSuggestions();
      $tagInput.trigger("blur");
    }
  });

  /* ------------------------------------------------------------------
     Column 3: comments
     ------------------------------------------------------------------ */
  const $commentForm = $("#comment-form");
  const $commentInput = $("#comment-input");
  const $commentBtn = $("#comment-submit-btn");
  const $commentStatus = $("#comment-status");

  $commentForm.on("submit", function (event) {
    event.preventDefault();
    if (!current) return;

    const comment = $commentInput.val().trim();
    if (!comment) {
      setStatus($commentStatus, "Comment cannot be empty.", "error");
      return;
    }

    const logId = current.log_id;
    $commentBtn.prop("disabled", true).text("Posting…");
    setStatus($commentStatus, "");

    $.ajax({
      url: "/api/annotate/log/" + encodeURIComponent(logId) + "/comments",
      method: "POST",
      contentType: "application/json",
      data: JSON.stringify({ comment: comment }),
    })
      .done(function (resp) {
        if (current?.log_id !== logId) return;
        $commentInput.val("");
        applyAnnotations(resp);
      })
      .fail(function (xhr) {
        setStatus($commentStatus, apiError(xhr, "Couldn't post the comment. Please try again."), "error");
      })
      .always(function () {
        $commentBtn.prop("disabled", !current).text("Comment");
      });
  });

  $commentInput.on("keydown", function (event) {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      $commentForm.trigger("submit");
    }
  });

  loadLog(index);
});
