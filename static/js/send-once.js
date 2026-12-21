// Forms marked data-send-once: after the first send, the button greys out
// and says "Sending…", so a second click doesn't send the report again.
// The server also spots a repeat (see submit_report), so this is a courtesy.
(function () {
  document.querySelectorAll("form[data-send-once]").forEach(function (form) {
    const button = form.querySelector('button[type="submit"]');
    if (!button) return;
    const label = button.textContent;

    form.addEventListener("submit", function (event) {
      if (form.dataset.sending) {
        event.preventDefault();
        return;
      }
      form.dataset.sending = "yes";
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      button.textContent = "Sending…";
    });

    // Coming back with the browser's back button shows the page as it was
    // left, so make the button usable again.
    window.addEventListener("pageshow", function (event) {
      if (!event.persisted) return;
      delete form.dataset.sending;
      button.disabled = false;
      button.removeAttribute("aria-busy");
      button.textContent = label;
    });
  });
})();
