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
  const nextAssignment = data.next_assignment || null;

  // Nothing else to wire up unless an assignment with logs is open.
  if (!logIds.length) return;

  /* ------------------------------------------------------------------
     State
     ------------------------------------------------------------------ */
  let index = 0;
  let current = null; // the loaded log: {log_id, ai_log, added, tags, comments, spans}

  // Text selected in the log for token-level annotation: null, or
  // {start, end} as code-point offsets into current.ai_log (the server's
  // string indices). The span with exactly that range, if there is one, is
  // the active span (see activeSpan()).
  let selection = null;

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
    const atLast = index === logIds.length - 1;
    $next.prop("disabled", atLast && !nextAssignment);
    $next.attr("title", atLast && nextAssignment
      ? "Next assignment: " + nextAssignment.course_code + " / " + nextAssignment.name + " (\u2192)"
      : "Next log (\u2192)");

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
    resetSelection();
    renderAnnotations(null);
    logTagPicker.reset();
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
    if (index < logIds.length - 1) {
      if (confirmLeaveLog()) loadLog(index + 1);
      return;
    }
    if (!nextAssignment || !confirmLeaveLog()) return;

    // Past the last log: open the next assignment with logs (possibly in
    // another course), from its first log.
    hasUnsavedEdits = function () { return false; }; // already confirmed; skip beforeunload
    $("#log-col-body").children().not($loader).addClass("is-hidden-for-loading");
    showLoader("Loading next assignment…");
    window.location.href = "/annotate?course=" + encodeURIComponent(nextAssignment.course_id)
      + "&assignment=" + encodeURIComponent(nextAssignment.assignment_id);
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

  // Shows either the current (possibly edited) text, with its annotated
  // spans highlighted, or the student's original, and keeps the toggle +
  // Edit buttons in step.
  function renderLogBody() {
    const hasOriginal = !!(current && current.ai_log_original !== null && current.ai_log_original !== undefined);
    if (!hasOriginal) viewingOriginal = false;

    if (current && !viewingOriginal) renderHighlightedLog();
    else $logBody.text(current ? current.ai_log_original : "");

    $logBody
      .toggleClass("is-original", viewingOriginal)
      .toggleClass("is-selectable", !!current && !viewingOriginal);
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
    resetSelection(); // spans refer to the current text, not the original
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
    closeSpanPanel();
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
        current.spans = resp.spans; // moved by the server to match the new text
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

  // Arrow keys move between logs and Escape closes the selected text,
  // unless the annotator is typing.
  $(document).on("keydown", function (event) {
    if ($(event.target).is("input, textarea, select, [contenteditable]")) return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === "ArrowLeft") $prev.trigger("click");
    if (event.key === "ArrowRight") $next.trigger("click");
    if (event.key === "Escape") closeSpanPanel();
  });

  /* ------------------------------------------------------------------
     Column 2: selecting text + highlighting annotated spans
     ------------------------------------------------------------------ */

  // Span offsets count code points (like Python), but JS strings index
  // UTF-16 code units; they only differ when the text has characters
  // outside the BMP (e.g. emoji).
  function hasAstral(str) {
    return /[\uD800-\uDFFF]/.test(str);
  }

  function cpToUnit(str, cp) {
    if (!hasAstral(str)) return cp;
    let i = 0;
    for (let n = 0; n < cp && i < str.length; n++) i += str.codePointAt(i) > 0xffff ? 2 : 1;
    return i;
  }

  function unitToCp(str, unit) {
    if (!hasAstral(str)) return unit;
    let n = 0;
    for (let i = 0; i < unit; n++) i += str.codePointAt(i) > 0xffff ? 2 : 1;
    return n;
  }

  function sameRange(span, sel) {
    return !!sel && span.start_offset === sel.start && span.end_offset === sel.end;
  }

  function visibleSpans() {
    return (current?.spans || []).filter(function (s) { return !s.detached; });
  }

  function activeSpan() {
    if (!current || !selection) return null;
    return visibleSpans().find(function (s) { return sameRange(s, selection); }) || null;
  }

  // The log text split at every span boundary; each piece covered by one or
  // more spans (or the not-yet-annotated selection) is wrapped in a <mark>.
  function renderHighlightedLog() {
    const text = current.ai_log;
    const ranges = visibleSpans().map(function (s) {
      return {
        id: s.span_id,
        start: cpToUnit(text, s.start_offset),
        end: cpToUnit(text, s.end_offset),
        active: sameRange(s, selection),
      };
    });

    if (selection && !activeSpan()) {
      ranges.push({ id: null, start: cpToUnit(text, selection.start), end: cpToUnit(text, selection.end), pending: true });
    }

    const cuts = new Set([0, text.length]);
    ranges.forEach(function (r) {
      cuts.add(Math.min(r.start, text.length));
      cuts.add(Math.min(r.end, text.length));
    });
    const points = Array.from(cuts).sort(function (a, b) { return a - b; });

    const frag = document.createDocumentFragment();
    for (let i = 0; i < points.length - 1; i++) {
      const a = points[i];
      const b = points[i + 1];
      const piece = text.slice(a, b);
      const over = ranges.filter(function (r) { return r.start <= a && r.end >= b; });

      if (!over.length) {
        frag.appendChild(document.createTextNode(piece));
        continue;
      }

      const saved = over.filter(function (r) { return r.id; });
      const mark = document.createElement("mark");
      mark.className = "log-span"
        + (over.some(function (r) { return r.active; }) ? " is-active" : "")
        + (over.some(function (r) { return r.pending; }) ? " is-pending" : "")
        + (saved.length > 1 ? " is-overlap" : "");
      mark.dataset.spans = saved.map(function (r) { return r.id; }).join(" ");
      mark.textContent = piece;
      frag.appendChild(mark);
    }

    $logBody.empty()[0].appendChild(frag);
  }

  // Offset (in UTF-16 units) of a DOM position within the log text.
  function textOffset(node, offset) {
    const range = document.createRange();
    range.selectNodeContents($logBody[0]);
    range.setEnd(node, offset);
    return range.toString().length;
  }

  function openSelection(start, end) {
    const changed = !selection || selection.start !== start || selection.end !== end;
    selection = { start: start, end: end };
    if (changed) resetSpanInputs();
    renderLogBody();
    renderSpanPanel();
  }

  // Forget the selection without re-rendering the log (callers that also
  // replace the log text use this).
  function resetSelection() {
    selection = null;
    resetSpanInputs();
    renderSpanPanel();
  }

  function closeSpanPanel() {
    if (!selection) return;
    resetSelection();
    renderLogBody();
  }

  // Clicking highlighted text opens the innermost span under the pointer.
  function openSpanAt(mark) {
    const ids = (mark.dataset.spans || "").split(" ").filter(Boolean);
    const spans = visibleSpans().filter(function (s) { return ids.includes(s.span_id); });
    if (!spans.length) return;
    spans.sort(function (a, b) { return (a.end_offset - a.start_offset) - (b.end_offset - b.start_offset); });
    openSelection(spans[0].start_offset, spans[0].end_offset);
  }

  function handleLogMouseUp(target) {
    const body = $logBody[0];
    const sel = window.getSelection();

    if (!sel || !sel.rangeCount || sel.isCollapsed) {
      const mark = $(target).closest(".log-span")[0];
      if (mark && body.contains(mark) && mark.dataset.spans) openSpanAt(mark);
      else if (!mark) closeSpanPanel();
      return;
    }

    // A drag that ends outside the log is clamped to its start / end.
    const range = sel.getRangeAt(0);
    const text = current.ai_log;
    let start = body.contains(range.startContainer) ? textOffset(range.startContainer, range.startOffset) : 0;
    let end = body.contains(range.endContainer) ? textOffset(range.endContainer, range.endOffset) : text.length;

    while (start < end && /\s/.test(text[start])) start++;
    while (end > start && /\s/.test(text[end - 1])) end--;
    if (start >= end) return;

    sel.removeAllRanges();
    openSelection(unitToCp(text, start), unitToCp(text, end));
  }

  let selectingInLog = false;

  $logBody.on("mousedown", function (event) {
    if (event.button === 0) selectingInLog = true;
  });

  // On document, not the log, so a drag released outside it still counts.
  $(document).on("mouseup", function (event) {
    if (!selectingInLog) return;
    selectingInLog = false;
    if (!current || editing || viewingOriginal) return;
    const target = event.target;
    // Let the browser finish updating the selection first.
    setTimeout(function () { handleLogMouseUp(target); }, 0);
  });

  /* ------------------------------------------------------------------
     Column 3: shared renderers for tag chips + comment lists
     ------------------------------------------------------------------ */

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

  // `picker` (from createTagPicker) handles the remove / also-apply buttons.
  function renderTagChips($wrap, tags, picker, emptyText) {
    $wrap.empty();

    if (!tags.length) {
      if (emptyText) $wrap.append($("<p>", { class: "annotation-empty", text: emptyText }));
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
          }).on("click", function () { picker.remove(tag.tag_id); })
        );
      } else {
        $chip.append(
          $("<button>", {
            class: "tag-chip__action",
            type: "button",
            "aria-label": "Also apply " + tag.name,
            title: "Also apply this tag",
            text: "+",
          }).on("click", function () { picker.add(tag.tag_id); })
        );
      }

      $wrap.append($chip);
    });
  }

  function renderCommentList($list, comments, emptyText) {
    $list.empty();

    if (!comments.length) {
      if (emptyText) $list.append($("<li>", { class: "annotation-empty", text: emptyText }));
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

  function postJSON(url, body) {
    return $.ajax({ url: url, method: "POST", contentType: "application/json", data: JSON.stringify(body) });
  }

  function logUrl(suffix) {
    return "/api/annotate/log/" + encodeURIComponent(current.log_id) + (suffix || "");
  }

  /* ------------------------------------------------------------------
     Column 3: tag picker (combobox to apply / create tags), used for both
     the whole log and the selected text
     ------------------------------------------------------------------ */
  function normalize(name) {
    return name.trim().replace(/\s+/g, " ");
  }

  // o.key():        identifies what's being tagged, or null when nothing is;
  //                 a response is ignored if this changed meanwhile
  // o.tags():       the tags currently applied to it
  // o.add(tagId), o.remove(tagId): send the request, returning the jqXHR
  // o.onResult(resp): apply a successful response
  function createTagPicker(o) {
    const $input = o.$input;
    const $suggestions = o.$suggestions;
    const $status = o.$status;
    let highlighted = -1;
    let busy = false;

    function suggestionItems() {
      const query = normalize($input.val()).toLowerCase();
      const mine = new Set(o.tags().filter(function (t) { return t.mine; }).map(function (t) { return t.tag_id; }));

      const items = allTags
        .filter(function (t) { return !mine.has(t.tag_id) && t.name.toLowerCase().includes(query); })
        .slice(0, 50)
        .map(function (t) { return { kind: "existing", tag: t }; });

      const exact = allTags.some(function (t) { return t.name.toLowerCase() === query; });
      if (query && !exact) items.push({ kind: "create", name: normalize($input.val()) });

      return items;
    }

    function closeSuggestions() {
      $suggestions.prop("hidden", true).empty();
      $input.attr("aria-expanded", "false");
      highlighted = -1;
    }

    function renderSuggestions() {
      if (busy) return; // keep the pending item (and its spinner) on screen
      if (!o.key()) return closeSuggestions();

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

      highlighted = items.length && normalize($input.val()) ? 0 : -1;
      updateHighlight();
      $suggestions.prop("hidden", false);
      $input.attr("aria-expanded", "true");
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
      $input.prop("readonly", true);
    }

    function chooseSuggestion(item, $li) {
      if (!o.key() || busy) return;
      markPending($li);
      if (item.kind === "create") createAndAdd(item.name);
      else add(item.tag.tag_id);
    }

    function finish() {
      busy = false;
      $input.prop("readonly", false).prop("disabled", !o.key());
      const $pending = $suggestions.find(".is-pending");
      if ($pending.length) {
        // The request failed or the annotator moved on: drop the spinner and
        // refresh the list if it's still in use.
        if ($input.is(":focus") && o.key()) renderSuggestions();
        else closeSuggestions();
      }
    }

    function run(request, fallback, clearInput) {
      const key = o.key();
      if (!key || busy) return;
      busy = true;
      setStatus($status, "");

      request()
        .done(function (resp) {
          if (o.key() !== key) return;
          if (clearInput) {
            $input.val("");
            closeSuggestions();
          }
          o.onResult(resp);
        })
        .fail(function (xhr) {
          if (o.key() !== key) return;
          setStatus($status, apiError(xhr, fallback), "error");
        })
        .always(finish);
    }

    function add(tagId) {
      run(function () { return o.add(tagId); }, "Couldn't add the tag. Please try again.", true);
    }

    function remove(tagId) {
      run(function () { return o.remove(tagId); }, "Couldn't remove the tag. Please try again.", false);
    }

    function createAndAdd(name) {
      const key = o.key();
      if (!key || busy) return;
      busy = true;
      setStatus($status, "");

      postJSON("/api/annotate/tags", { name: name })
        .done(function (resp) {
          if (!allTags.some(function (t) { return t.tag_id === resp.tag.tag_id; })) {
            allTags.push(resp.tag);
            allTags.sort(function (a, b) { return a.name.toLowerCase().localeCompare(b.name.toLowerCase()); });
          }
          busy = false;
          if (o.key() === key) add(resp.tag.tag_id);
          else finish();
        })
        .fail(function (xhr) {
          setStatus($status, apiError(xhr, "Couldn't create the tag. Please try again."), "error");
          finish();
        });
    }

    $input.on("focus input", renderSuggestions);
    $input.on("blur", closeSuggestions);

    $input.on("keydown", function (event) {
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
        $input.trigger("blur");
      }
    });

    return {
      add: add,
      remove: remove,
      // Clear the status (and optionally the typed text) when what's being
      // tagged changes.
      reset: function (clearInput) {
        closeSuggestions();
        setStatus($status, "");
        if (clearInput) $input.val("");
      },
    };
  }

  /* ------------------------------------------------------------------
     Column 3: the whole log's tags + comments
     ------------------------------------------------------------------ */
  const logTagPicker = createTagPicker({
    $input: $("#tag-input"),
    $suggestions: $("#tag-suggestions"),
    $status: $("#tag-status"),
    key: function () { return current ? current.log_id : null; },
    tags: function () { return current?.tags || []; },
    add: function (tagId) { return postJSON(logUrl("/tags"), { tag_id: tagId }); },
    remove: function (tagId) {
      return $.ajax({ url: logUrl("/tags/" + encodeURIComponent(tagId)), method: "DELETE" });
    },
    onResult: applyAnnotations,
  });

  function renderAnnotations(log) {
    const enabled = !!log;
    $("#tag-input, #comment-input, #comment-submit-btn").prop("disabled", !enabled);
    renderTagChips($("#applied-tags"), log ? log.tags : [], logTagPicker, log ? "No tags yet." : "");
    renderCommentList($("#comment-list"), log ? log.comments : [], enabled ? "No comments yet." : "");
    renderSpanPanel();
  }

  function applyAnnotations(resp) {
    if (!current) return;
    current.tags = resp.tags;
    current.comments = resp.comments;
    renderAnnotations(current);
  }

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

    postJSON(logUrl("/comments"), { comment: comment })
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

  /* ------------------------------------------------------------------
     Column 3: the selected text's tags + comments (token-level)
     ------------------------------------------------------------------ */
  const $spanPanel = $("#span-panel");
  const $spanPrompt = $("#span-prompt");
  const $spanCommentForm = $("#span-comment-form");
  const $spanCommentInput = $("#span-comment-input");
  const $spanCommentBtn = $("#span-comment-submit-btn");
  const $spanCommentStatus = $("#span-comment-status");

  function selectionKey() {
    return current && selection ? current.log_id + ":" + selection.start + "-" + selection.end : null;
  }

  // What the server needs to find the span, or create it on the first tag /
  // comment: the range plus the log version it was selected in.
  function spanTarget() {
    return {
      span_id: activeSpan()?.span_id || null,
      start: selection.start,
      end: selection.end,
      version: current.version,
    };
  }

  const spanTagPicker = createTagPicker({
    $input: $("#span-tag-input"),
    $suggestions: $("#span-tag-suggestions"),
    $status: $("#span-tag-status"),
    key: selectionKey,
    tags: function () { return activeSpan()?.tags || []; },
    add: function (tagId) { return postJSON(logUrl("/spans/tags"), $.extend(spanTarget(), { tag_id: tagId })); },
    remove: function (tagId) {
      return $.ajax({
        url: logUrl("/spans/" + encodeURIComponent(activeSpan().span_id) + "/tags/" + encodeURIComponent(tagId)),
        method: "DELETE",
      });
    },
    onResult: applySpans,
  });

  function resetSpanInputs() {
    spanTagPicker.reset(true);
    $spanCommentInput.val("");
    setStatus($spanCommentStatus, "");
  }

  function renderSpanPanel() {
    const open = !!(current && selection);
    $spanPanel.prop("hidden", !open);
    $spanPrompt.prop("hidden", open || !current || viewingOriginal);
    $("#span-tag-input, #span-comment-input, #span-comment-submit-btn").prop("disabled", !open);

    if (!open) {
      $("#span-tags, #span-comment-list, #span-quote").empty();
      return;
    }

    const span = activeSpan();
    const text = current.ai_log;
    $("#span-quote").text(text.slice(cpToUnit(text, selection.start), cpToUnit(text, selection.end)));
    $("#span-panel-title").text(span ? "Annotated text" : "Selected text");
    $("#span-hint").prop("hidden", !!span);
    renderTagChips($("#span-tags"), span ? span.tags : [], spanTagPicker, span ? "No tags yet." : "");
    renderCommentList($("#span-comment-list"), span ? span.comments : [], span ? "No comments yet." : "");
  }

  function applySpans(resp) {
    if (!current) return;
    current.spans = resp.spans;
    renderLogBody();
    renderSpanPanel();
  }

  $("#span-close-btn").on("click", closeSpanPanel);

  $spanCommentForm.on("submit", function (event) {
    event.preventDefault();
    if (!current || !selection) return;

    const comment = $spanCommentInput.val().trim();
    if (!comment) {
      setStatus($spanCommentStatus, "Comment cannot be empty.", "error");
      return;
    }

    const logId = current.log_id;
    const key = selectionKey();
    $spanCommentBtn.prop("disabled", true).text("Posting…");
    setStatus($spanCommentStatus, "");

    postJSON(logUrl("/spans/comments"), $.extend(spanTarget(), { comment: comment }))
      .done(function (resp) {
        if (current?.log_id !== logId) return;
        if (selectionKey() === key) $spanCommentInput.val("");
        applySpans(resp);
      })
      .fail(function (xhr) {
        if (selectionKey() !== key) return;
        setStatus($spanCommentStatus, apiError(xhr, "Couldn't post the comment. Please try again."), "error");
      })
      .always(function () {
        $spanCommentBtn.prop("disabled", !selection).text("Comment");
      });
  });

  $spanCommentInput.on("keydown", function (event) {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      $spanCommentForm.trigger("submit");
    } else if (event.key === "Escape") {
      closeSpanPanel();
    }
  });

  loadLog(index);
});
