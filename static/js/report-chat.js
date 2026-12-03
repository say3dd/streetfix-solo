// Report a problem by chat: talk to the assistant, then pick the spot on a
// map, add photos and check a summary, which is sent like the ordinary form.
// Speaking instead of typing uses the browser's own speech recognition;
// replies can be read aloud with the browser's own speech.
(function () {
  "use strict";

  const log = document.getElementById("chat-log");
  const input = document.getElementById("chat-form");
  const box = document.getElementById("chat-message");
  const sendButton = document.getElementById("chat-send");
  const status = document.getElementById("chat-status");
  const csrf = input.querySelector("[name=csrfmiddlewaretoken]").value;

  const MAX_PHOTOS = 3;
  const MAX_PHOTO_BYTES = 10 * 1024 * 1024;
  const MAX_LISTEN_SECONDS = 60;

  let draft = { description: "", issue_type: null, location_text: "" };
  let busy = false;

  // ---------- messages ----------

  const canSpeak = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

  function readAloud(text) {
    window.speechSynthesis.cancel();
    const words = new SpeechSynthesisUtterance(text);
    words.lang = "en-GB";
    words.rate = 0.95;
    window.speechSynthesis.speak(words);
  }

  function scrollDown() {
    log.scrollTop = log.scrollHeight;
  }

  // Add a chat bubble. Text only: nothing from the server is read as HTML.
  function bubble(who, text) {
    const node = document.createElement("div");
    node.className = "chat-bubble " + who;
    node.textContent = text;
    if (who === "bot" && canSpeak) {
      const play = document.createElement("button");
      play.type = "button";
      play.className = "chat-read";
      play.setAttribute("aria-label", "Read this aloud");
      play.title = "Read aloud";
      play.setAttribute("uk-icon", "icon: play-circle; ratio: 0.9");
      play.addEventListener("click", function () { readAloud(text); });
      node.appendChild(play);
    }
    log.appendChild(node);
    scrollDown();
    return node;
  }

  // Move one of the page's hidden steps to the end of the chat and show it.
  function showStep(step) {
    log.appendChild(step);
    step.hidden = false;
    scrollDown();
  }

  function say(text) {
    status.textContent = text;
  }

  // ---------- talking to the assistant ----------

  const PROBLEMS = {
    empty: "Type or say something first.",
    too_long: "That's a bit long. Try saying it in fewer words.",
    too_many: "You've sent a lot of messages. Please use the form instead.",
    start_again: "This chat has expired. Reload the page to start again.",
  };

  async function send(event) {
    event.preventDefault();
    stopListening();
    const text = box.value.trim();
    if (busy) return;
    if (!text) {
      say(PROBLEMS.empty);
      return;
    }
    busy = true;
    sendButton.disabled = true;
    say("");
    bubble("me", text);
    box.value = "";
    const typing = bubble("bot typing", "…");

    let data = null;
    let state = 0;
    try {
      const body = new FormData();
      body.append("message", text);
      const reply = await fetch(log.dataset.messageUrl, {
        method: "POST",
        headers: { "X-CSRFToken": csrf },
        body: body,
        credentials: "same-origin",
      });
      state = reply.status;
      data = await reply.json();
    } catch (error) {
      data = { error: "unavailable" };
    }
    typing.remove();
    busy = false;
    sendButton.disabled = false;

    if (data.error === "unavailable" || state >= 500) {
      unavailable(data.form_url);
      return;
    }
    if (data.error) {
      box.value = text;
      say(PROBLEMS[data.error] || "Something went wrong. Try again.");
      return;
    }
    draft = data.draft;
    bubble("bot", data.reply);
    if (data.ready) {
      input.hidden = true;
      showMap();
    } else {
      box.focus();
    }
  }

  // The assistant can't be reached: carry on with the form, keeping the words.
  function unavailable(formUrl) {
    bubble("bot", "Sorry, I can't chat right now. Your words are saved, so you can finish on the form.");
    const link = document.createElement("a");
    link.className = "uk-button uk-button-primary chat-fallback";
    link.href = formUrl || log.dataset.formUrl;
    link.textContent = "Continue on the form";
    log.appendChild(link);
    input.hidden = true;
    scrollDown();
  }

  input.addEventListener("submit", send);
  box.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) send(event);
  });

  // ---------- the exact spot ----------

  const mapStep = document.getElementById("chat-map-step");
  const mapEl = document.getElementById("chat-map");
  const pinStatus = document.getElementById("chat-pin-status");
  const pinDone = document.getElementById("chat-pin-done");
  const here = document.getElementById("chat-use-location");
  let map = null;
  let marker = null;
  let pin = null;

  function place(latlng, how) {
    pin = { lat: latlng.lat, lng: latlng.lng, how: how };
    if (marker) {
      marker.setLatLng(latlng);
    } else {
      marker = L.marker(latlng, { draggable: true }).addTo(map);
      marker.on("dragend", function () { place(marker.getLatLng(), "PIN"); });
    }
    pinStatus.textContent =
      how === "GPS" ? "Pin placed at your location. Drag it if it's not quite right." : "Pin placed. Drag it to adjust.";
    pinDone.disabled = false;
  }

  function showMap() {
    showStep(mapStep);
    const centre = [parseFloat(mapEl.dataset.lat), parseFloat(mapEl.dataset.lng)];
    map = L.map(mapEl).setView(centre, 14);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
    map.on("click", function (event) { place(event.latlng, "PIN"); });
    if (!navigator.geolocation) here.hidden = true;
  }

  here.addEventListener("click", function () {
    pinStatus.textContent = "Finding your location…";
    navigator.geolocation.getCurrentPosition(
      function (position) {
        const spot = { lat: position.coords.latitude, lng: position.coords.longitude };
        place(spot, "GPS");
        map.setView([spot.lat, spot.lng], 17);
      },
      function () {
        pinStatus.textContent = "Couldn't get your location. Tap the map instead.";
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  });

  pinDone.addEventListener("click", function () {
    if (!pin) return;
    mapStep.querySelectorAll("button").forEach(function (b) { b.disabled = true; });
    map.dragging.disable();
    map.off("click");
    if (marker) marker.dragging.disable();
    bubble("bot", "Perfect. A photo really helps the officer, but it's optional.");
    showStep(photoStep);
  });

  // ---------- photos ----------

  const photoStep = document.getElementById("chat-photo-step");
  const photoInput = document.getElementById("chat-photo-input");
  const thumbs = document.getElementById("chat-thumbs");
  const photoDone = document.getElementById("chat-photo-done");
  const photoError = document.getElementById("chat-photo-error");
  const photos = [];

  function drawThumbs() {
    thumbs.replaceChildren();
    photos.forEach(function (file, index) {
      const item = document.createElement("div");
      item.className = "chat-thumb";
      const img = document.createElement("img");
      img.alt = "Photo " + (index + 1);
      img.src = URL.createObjectURL(file);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.setAttribute("aria-label", "Remove photo " + (index + 1));
      remove.textContent = "×";
      remove.addEventListener("click", function () {
        photos.splice(index, 1);
        drawThumbs();
      });
      item.append(img, remove);
      thumbs.appendChild(item);
    });
    photoDone.textContent = photos.length ? "Done" : "Skip";
    photoInput.disabled = photos.length >= MAX_PHOTOS;
  }

  photoInput.addEventListener("change", function () {
    photoError.hidden = true;
    const file = photoInput.files[0];
    photoInput.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      photoError.textContent = "That isn't a photo.";
      photoError.hidden = false;
      return;
    }
    if (file.size > MAX_PHOTO_BYTES) {
      photoError.textContent = "That photo is too big (10 MB at most).";
      photoError.hidden = false;
      return;
    }
    photos.push(file);
    drawThumbs();
  });

  photoDone.addEventListener("click", function () {
    photoStep.querySelectorAll("button, input").forEach(function (b) { b.disabled = true; });
    thumbs.querySelectorAll("button").forEach(function (b) { b.remove(); });
    showSummary();
  });

  // ---------- the summary, sent like the form ----------

  const summary = document.getElementById("chat-summary");

  function showSummary() {
    bubble("bot", "Here's your report. Check it over, change anything that's wrong, then send it.");
    document.getElementById("chat-description").value = draft.description || "";
    document.getElementById("chat-location-text").value = draft.location_text || "";
    if (draft.issue_type) document.getElementById("chat-issue-type").value = String(draft.issue_type);
    document.getElementById("chat-latitude").value = pin.lat.toFixed(6);
    document.getElementById("chat-longitude").value = pin.lng.toFixed(6);
    document.getElementById("chat-location-source").value = pin.how;
    document.getElementById("chat-summary-place").textContent =
      "Pin set on the map" + (photos.length ? " · " + photos.length + " photo" + (photos.length > 1 ? "s" : "") : "");
    if (photos.length) {
      const files = new DataTransfer();
      photos.forEach(function (file) { files.items.add(file); });
      document.getElementById("chat-photos").files = files.files;
    }
    showStep(summary);
  }

  // ---------- speaking instead of typing ----------

  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = document.getElementById("chat-mic");
  let listener = null;
  let timer = null;

  function stopListening() {
    if (listener) listener.stop();
  }

  function listening(on) {
    mic.classList.toggle("on", on);
    mic.setAttribute("aria-pressed", on ? "true" : "false");
    mic.setAttribute("aria-label", on ? "Stop listening" : "Speak instead of typing");
  }

  function startListening() {
    const before = box.value.trim();
    const started = Date.now();
    let heard = false;
    listener = new Recognition();
    listener.lang = "en-GB";
    listener.interimResults = true;
    // One sentence at a time: the browser stops by itself after a pause.
    listener.continuous = false;

    listener.onresult = function (event) {
      let words = "";
      for (let i = 0; i < event.results.length; i++) words += event.results[i][0].transcript;
      heard = words.trim().length > 0;
      box.value = (before ? before + " " : "") + words.trim();
    };
    listener.onerror = function (event) {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        say("The microphone is blocked. Allow it in your browser's settings, or type instead.");
      } else if (event.error === "no-speech") {
        say("I didn't catch anything. Tap the microphone to try again, or type instead.");
      } else if (event.error !== "aborted") {
        say("Voice input stopped. You can try again, or type instead.");
      }
    };
    listener.onend = function () {
      clearInterval(timer);
      listener = null;
      listening(false);
      if (heard) {
        say("Stopped after a pause. Check the words, then press Send.");
        box.focus();
      }
    };

    listening(true);
    say("Listening… 0:00");
    timer = setInterval(function () {
      const seconds = Math.floor((Date.now() - started) / 1000);
      say("Listening… 0:" + String(seconds).padStart(2, "0"));
      // A safety net in case background noise keeps it going.
      if (seconds >= MAX_LISTEN_SECONDS) stopListening();
    }, 500);
    listener.start();
  }

  if (Recognition) {
    mic.hidden = false;
    document.getElementById("chat-voice-note").hidden = false;
    mic.addEventListener("click", function () {
      if (listener) stopListening();
      else startListening();
    });
    // Never leave the microphone on in the background.
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) stopListening();
    });
    window.addEventListener("pagehide", stopListening);
  }
})();
