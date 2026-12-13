$(function () {
  "use strict";

  const data = JSON.parse($("#tasks-data").text() || "{}");
  const courses = data.courses || [];

  /* ------------------------------------------------------------------
     Course -> assignment selects. Both the "start annotating" form and
     the table filters have a course select whose choice limits the
     assignment select to that course's assignments.
     ------------------------------------------------------------------ */
  function fillAssignments($assignmentSelect, courseId, selected) {
    const showRemaining = $assignmentSelect.is("[data-show-remaining]");
    const pool = courseId
      ? courses.filter(function (c) { return c.course_id === courseId; })
      : courses;

    // Clear everything but "All assignments", including the per-course
    // <optgroup> headings left over from an "All courses" listing.
    $assignmentSelect.children().not(":first").remove();

    pool.forEach(function (course) {
      const $group = courseId ? $assignmentSelect : $("<optgroup>", { label: course.course_code });
      course.assignments.forEach(function (a) {
        let label = a.name;
        if (showRemaining) label += a.log_count && !a.remaining ? " (done)" : " (" + (a.remaining_text || a.remaining + " logs") + " left)";
        $group.append($("<option>", { value: a.assignment_id, text: label }));
      });
      if (!courseId && course.assignments.length) $assignmentSelect.append($group);
    });

    $assignmentSelect.val(selected && $assignmentSelect.find('option[value="' + selected + '"]').length ? selected : "");
  }

  // Which course an assignment belongs to, for picking an assignment while
  // "All courses" is selected.
  function courseOf(assignmentId) {
    const course = courses.find(function (c) {
      return c.assignments.some(function (a) { return a.assignment_id === assignmentId; });
    });
    return course ? course.course_id : "";
  }

  $("[data-course-form]").each(function () {
    const $form = $(this);
    const $course = $form.find("[data-course-select]");
    const $assignment = $form.find("[data-assignment-select]");
    const autoSubmit = $form.is("#tasks-filter-form");

    $course.val($course.data("selected") || "");
    if ($course.val() == null) $course.val("");
    fillAssignments($assignment, $course.val(), $assignment.data("selected"));

    $course.on("change", function () {
      fillAssignments($assignment, $course.val(), "");
      if (autoSubmit) $form.trigger("submit");
    });

    $assignment.on("change", function () {
      if ($assignment.val() && !$course.val()) $course.val(courseOf($assignment.val()));
      if (autoSubmit) $form.trigger("submit");
    });
  });

  // Filters apply as soon as they change. Drop empty fields so URLs stay tidy.
  const $filterForm = $("#tasks-filter-form");
  $filterForm.find("select[name='tag']").on("change", function () {
    $filterForm.trigger("submit");
  });

  $("[data-course-form]").on("submit", function () {
    $(this).find("select").each(function () {
      $(this).prop("disabled", !$(this).val());
    });
  });

  // Coming back via the back/forward cache: re-enable fields disabled above.
  $(window).on("pageshow", function () {
    $("[data-course-form] select").prop("disabled", false);
  });

  /* ------------------------------------------------------------------
     Comments modal
     ------------------------------------------------------------------ */
  const $overlay = $("#comments-modal-overlay");
  const $list = $("#comments-modal-list");
  const $loader = $("#comments-loader");
  const $error = $("#comments-modal-error");
  let $opener = null;
  let request = null;

  function openModal() {
    $overlay.prop("hidden", false);
    $overlay.find(".modal__close-x").trigger("focus");
  }

  function closeModal() {
    if (request) request.abort();
    $overlay.prop("hidden", true);
    if ($opener) $opener.trigger("focus");
  }

  function renderComments(comments) {
    $list.empty();
    if (!comments.length) {
      $list.append($("<li>", { class: "annotation-empty", text: "No comments on this log." }));
      return;
    }
    comments.forEach(function (c) {
      $list.append(
        $("<li>", { class: "comment" + (c.mine ? " comment--mine" : "") }).append(
          $("<div>", { class: "comment__head" }).append(
            $("<span>", { class: "comment__author", text: (c.author || "Unknown") + (c.mine ? " (you)" : "") }),
            $("<span>", { class: "comment__time", text: c.added })
          ),
          // .text(), never .html(): comments are user-written.
          $("<p>", { class: "comment__body", text: c.comment })
        )
      );
    });
  }

  $(document).on("click", "[data-view-comments]", function () {
    const $btn = $(this);
    $opener = $btn;

    $("#comments-modal-context").text($btn.data("context"));
    $("#comments-modal-open").attr("href", $btn.data("open-href"));
    $list.empty();
    $error.prop("hidden", true).text("");
    $loader.prop("hidden", false);
    openModal();

    if (request) request.abort();
    request = $.ajax({
      url: "/api/annotate/log/" + encodeURIComponent($btn.data("log-id")) + "/comments",
      method: "GET",
    })
      .done(function (resp) {
        renderComments(resp.comments || []);
      })
      .fail(function (xhr, status) {
        if (status === "abort") return;
        $error.prop("hidden", false).text(xhr?.responseJSON?.error || "Couldn't load the comments. Please try again.");
      })
      .always(function () {
        $loader.prop("hidden", true);
        request = null;
      });
  });

  $overlay.on("click", "[data-close-modal]", closeModal);

  let mouseDownTarget = null;
  $overlay.on("mousedown", function (event) { mouseDownTarget = event.target; });
  $overlay.on("click", function (event) {
    if (event.target === this && mouseDownTarget === this) closeModal();
    mouseDownTarget = null;
  });

  $(document).on("keydown", function (event) {
    if (event.key === "Escape" && !$overlay.prop("hidden")) closeModal();
  });
});
