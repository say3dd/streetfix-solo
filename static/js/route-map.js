// An employee's open jobs: numbered stops in the order to visit them, joined
// by straight lines, with paused jobs as plain pins.
(function () {
  const element = document.getElementById("route-map");
  const data = document.getElementById("route-points");
  if (!element || !data || !window.L) return;
  const { depot, on_site: onSite, stops, waiting } = JSON.parse(data.textContent);

  function at(point) {
    return [point.lat, point.lng];
  }

  // Set the view first: pins are only drawn once the map has one.
  const map = L.map(element).fitBounds([depot, ...stops, ...waiting].map(at), {
    padding: [36, 36],
    maxZoom: 16,
  });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);

  function line(tag, text) {
    const part = document.createElement(tag);
    part.textContent = text;
    return part;
  }

  function details(job) {
    const box = document.createElement("div");
    const link = line("a", "Open job");
    link.href = job.url;
    link.className = "btn primary";
    box.append(
      line("b", job.name),
      line("span", job.address),
      line("span", job.priority + " priority · " + job.status),
      link
    );
    return box;
  }

  function pin(point, className, size, text, label, order) {
    const marker = L.marker(at(point), {
      icon: L.divIcon({ className, iconSize: [size, size], html: text }),
      title: label,
      zIndexOffset: order * 1000,
    }).addTo(map);
    const drawn = marker.getElement();
    if (point.colour) drawn.style.setProperty("--c", point.colour);
    drawn.setAttribute("aria-label", label);
    return marker;
  }

  if (stops.length) {
    const start = onSite ? [] : [depot];
    L.polyline([...start, ...stops, depot].map(at), {
      color: "#0f6b63",
      weight: 3,
      dashArray: "6 6",
      interactive: false,
    }).addTo(map);
  }
  pin(depot, "depot-pin", 16, "", depot.name, 0).bindPopup(line("b", depot.name));
  waiting.forEach(function (job) {
    const label = job.name + ", " + job.status;
    pin(job, "job-pin", 16, "", label, 1).bindPopup(details(job));
  });
  stops.forEach(function (job, index) {
    const label = "Stop " + (index + 1) + ": " + job.name + ", " + job.status;
    // The first stops go on top where pins overlap.
    pin(job, "stop-pin", 26, String(index + 1), label, 2 + stops.length - index)
      .bindPopup(details(job));
  });
})();
