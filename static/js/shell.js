/* App shell: open / close the sidebar on narrow screens. */
(function () {
  "use strict";

  var body = document.body;

  function setOpen(open) {
    body.classList.toggle("is-sidebar-open", open);
  }

  document.addEventListener("click", function (event) {
    if (event.target.closest("[data-sidebar-open]")) setOpen(true);
    else if (event.target.closest("[data-sidebar-close]")) setOpen(false);
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && body.classList.contains("is-sidebar-open")) setOpen(false);
  });
})();
