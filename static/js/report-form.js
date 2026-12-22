// Map pin for the public report form: tap the map or use the device location.
(function () {
  const mapEl = document.getElementById("report-map");
  if (!mapEl || !window.L) return;

  const lat = document.getElementById("id_latitude");
  const lng = document.getElementById("id_longitude");
  const source = document.getElementById("id_location_source");
  const status = document.getElementById("pin-status");
  const button = document.getElementById("use-location");

  const centre = [parseFloat(mapEl.dataset.lat), parseFloat(mapEl.dataset.lng)];
  const map = L.map(mapEl).setView(centre, 14);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);

  let marker = null;

  function place(latlng, how) {
    const point = [latlng.lat, latlng.lng];
    if (marker) {
      marker.setLatLng(point);
    } else {
      marker = L.marker(point, { draggable: true }).addTo(map);
      marker.on("dragend", function () {
        place(marker.getLatLng(), "PIN");
      });
    }
    lat.value = latlng.lat.toFixed(6);
    lng.value = latlng.lng.toFixed(6);
    source.value = how;
    status.textContent =
      how === "GPS" ? "Pin placed at your location" : "Pin placed. Drag it to adjust.";
    // Tells report-nearby.js to look for problems already reported here.
    document.dispatchEvent(new CustomEvent("pinplaced"));
  }

  // Keep the pin when the form comes back with errors.
  if (lat.value && lng.value) {
    const saved = { lat: parseFloat(lat.value), lng: parseFloat(lng.value) };
    place(saved, source.value || "PIN");
    map.setView([saved.lat, saved.lng], 16);
  }

  map.on("click", function (event) {
    place(event.latlng, "PIN");
  });

  if (!navigator.geolocation) {
    button.hidden = true;
    return;
  }
  button.addEventListener("click", function () {
    status.textContent = "Finding your location…";
    navigator.geolocation.getCurrentPosition(
      function (position) {
        const here = { lat: position.coords.latitude, lng: position.coords.longitude };
        place(here, "GPS");
        map.setView([here.lat, here.lng], 17);
      },
      function () {
        status.textContent = "Couldn't get your location. Tap the map instead.";
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  });
})();
