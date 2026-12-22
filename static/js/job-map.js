// The overview's map: one pin per open job, coloured by priority. Solid pins
// need a case officer; hollow ones have one.
(function () {
  const element = document.getElementById("job-map");
  const data = document.getElementById("job-pins");
  if (!element || !data || !window.L) return;
  const pins = JSON.parse(data.textContent);

  const map = L.map(element);

  function fit(shown) {
    map.fitBounds(
      shown.map(function (pin) {
        return [pin.lat, pin.lng];
      }),
      { padding: [36, 36], maxZoom: 16 }
    );
  }

  // Set the view first: pins are only drawn once the map has one.
  fit(pins);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);

  function line(tag, text) {
    const part = document.createElement(tag);
    part.textContent = text;
    return part;
  }

  function details(pin) {
    const box = document.createElement("div");
    const reports =
      pin.reports === 0
        ? "Added by staff"
        : pin.reports + (pin.reports === 1 ? " report" : " reports");
    const link = line("a", "Open job");
    link.href = pin.url;
    link.className = "btn primary";
    box.append(
      line("b", pin.name),
      line("span", pin.priority + " priority · " + pin.status),
      line("span", reports + (pin.unassigned ? " · Needs a case officer" : "")),
      link
    );
    return box;
  }

  const markers = pins.map(function (pin, index) {
    const size = pin.unassigned ? 22 : 16;
    const label = pin.name + ", " + pin.priority + " priority, " + pin.status;
    const marker = L.marker([pin.lat, pin.lng], {
      icon: L.divIcon({
        className: "job-pin" + (pin.unassigned ? " unassigned" : ""),
        iconSize: [size, size],
      }),
      title: label,
      // Pins come least pressing first, so the pressing ones end up on top.
      zIndexOffset: index * 1000,
    });
    // Leaflet makes a new element each time a pin is put back on the map.
    marker.on("add", function () {
      marker.getElement().style.setProperty("--c", pin.colour);
      marker.getElement().setAttribute("aria-label", label);
    });
    return marker.bindPopup(details(pin));
  });

  const officer = document.getElementById("job-map-officer");
  const type = document.getElementById("job-map-type");
  const count = document.getElementById("job-map-count");
  const everything = count.textContent;

  function matches(pin) {
    if (type.value && pin.type !== type.value) return false;
    return !officer.value || pin.unassigned === (officer.value === "needed");
  }

  function show() {
    const shown = pins.filter(matches);
    markers.forEach(function (marker, index) {
      if (matches(pins[index])) marker.addTo(map);
      else marker.remove();
    });
    count.textContent =
      shown.length === pins.length
        ? everything
        : "Showing " + shown.length + " of " + pins.length + " open jobs";
    if (shown.length) fit(shown);
  }

  officer.addEventListener("change", show);
  type.addEventListener("change", show);
  show();
})();
