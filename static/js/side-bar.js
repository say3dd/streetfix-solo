// Hides the manager's side bar and brings it back. "Hide menu" is in the bar;
// "Show menu" is at the top of the page and only appears while it's hidden.
// The choice is remembered in this browser; manager_base.html applies it
// before the page is drawn, so a hidden bar never flashes up.
(function () {
  const hide = document.getElementById("side-hide");
  const show = document.getElementById("side-show");
  if (!hide || !show) return;

  function set(hidden) {
    document.documentElement.classList.toggle("side-hidden", hidden);
    try {
      localStorage.setItem("side-bar", hidden ? "hidden" : "shown");
    } catch {
      // Storage is blocked, so the choice lasts for this page only.
    }
    // The button just used has gone, so keyboard users move to the other one.
    (hidden ? show : hide).focus();
    // Maps only re-measure themselves when the window changes size.
    window.dispatchEvent(new Event("resize"));
  }

  hide.addEventListener("click", function () {
    set(true);
  });
  show.addEventListener("click", function () {
    set(false);
  });
  hide.hidden = false;
})();
