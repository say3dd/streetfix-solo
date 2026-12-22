// "Already reported near your pin": lists open problems close to the pin, so
// a resident can add themselves to one instead of describing it again.
(function () {
  const section = document.getElementById("nearby-reports");
  if (!section) return;

  const list = document.getElementById("nearby-list");
  const status = document.getElementById("nearby-status");
  const type = document.getElementById("id_issue_type");
  const lat = document.getElementById("id_latitude");
  const lng = document.getElementById("id_longitude");
  const sameAs = document.getElementById("id_same_as");
  const token = section.closest("form").querySelector("[name=csrfmiddlewaretoken]");
  let latest = 0;

  function choose(id) {
    sameAs.value = id;
    list.querySelectorAll("button").forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.dataset.id === id));
    });
    status.textContent = id
      ? "We'll add you to this one, so you can skip the description. Tap it again to undo."
      : "";
  }

  function option(problem) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "nearby-option";
    button.dataset.id = String(problem.id);
    const what = document.createElement("b");
    what.textContent = problem.type + ", " + problem.metres + " m away";
    const when = document.createElement("span");
    when.className = "uk-text-small uk-text-muted";
    when.textContent =
      "Since " + problem.since + (problem.booked ? " · Booked in" : " · On our list");
    button.append(what, when);
    button.addEventListener("click", function () {
      choose(sameAs.value === button.dataset.id ? "" : button.dataset.id);
    });
    const item = document.createElement("li");
    item.append(button);
    return item;
  }

  function show(problems) {
    const picked = sameAs.value;
    list.replaceChildren(...problems.map(option));
    section.hidden = problems.length === 0;
    // Keep the choice only while it's still in the list.
    const kept = problems.some(function (problem) {
      return String(problem.id) === picked;
    });
    choose(kept ? picked : "");
  }

  async function look() {
    if (!lat.value || !lng.value) return;
    const mine = ++latest;
    let problems = [];
    try {
      const response = await fetch(section.dataset.url, {
        method: "POST",
        headers: { "X-CSRFToken": token.value },
        body: new URLSearchParams({
          issue_type: type.value,
          latitude: lat.value,
          longitude: lng.value,
        }),
      });
      if (response.ok) problems = (await response.json()).problems;
    } catch {
      // The list is only a help: without it the form works as usual.
    }
    // The pin or type may have changed again while this was on its way.
    if (mine === latest) show(problems);
  }

  document.addEventListener("pinplaced", look);
  type.addEventListener("change", look);
  look();
})();
