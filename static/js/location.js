document.addEventListener("DOMContentLoaded", () => {
  const section = document.querySelector("[data-location-endpoint]");
  if (!section) return;
  const button = document.getElementById("detect-location");
  const status = document.getElementById("location-status");
  const form = section.closest("form");
  button.hidden = false;
  button.addEventListener("click", () => {
    if (!window.isSecureContext || !navigator.geolocation) {
      status.textContent = "Location detection is unavailable in this browser. Please enter your shop address manually.";
      return;
    }
    button.disabled = true;
    const addressFields = ["address", "locality", "city", "district", "state", "pin_code", "country"];
    const previousValues = Object.fromEntries(addressFields.map(name => [name, form.elements[name].value]));
    button.textContent = "⌛ Detecting your location…";
    status.textContent = "Waiting for your location. You can always enter the address manually.";
    const finish = () => { button.disabled = false; button.textContent = "📍 Detect Again"; };
    navigator.geolocation.getCurrentPosition(async position => {
      const latitude = position.coords.latitude.toFixed(6);
      const longitude = position.coords.longitude.toFixed(6);
      form.elements.latitude.value = latitude;
      form.elements.longitude.value = longitude;
      document.getElementById("location-coordinates").textContent = `${latitude}, ${longitude}`;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 9000);
      try {
        status.textContent = "Location detected. Looking up your shop address…";
        const response = await fetch(section.dataset.locationEndpoint, {
          method: "POST", credentials: "same-origin", signal: controller.signal,
          headers: { "Content-Type": "application/json", "X-CSRFToken": form.elements.csrfmiddlewaretoken.value },
          body: JSON.stringify({ latitude, longitude })
        });
        const result = await response.json();
        if (!response.ok || !result.success) throw new Error(result.error || "Address lookup failed. Please enter it manually.");
        for (const name of addressFields) {
          if (result.location[name] && form.elements[name].value === previousValues[name]) form.elements[name].value = result.location[name];
        }
        const accuracy = Number.isFinite(position.coords.accuracy) ? ` — approximately ${Math.round(position.coords.accuracy)} m accuracy` : "";
        status.textContent = `✓ Location detected${accuracy}. Review and edit the address before submitting.`;
      } catch (error) {
        status.textContent = error.name === "AbortError" ? "Address lookup took too long. Your coordinates were detected; please enter the address manually." : (error instanceof TypeError ? "We couldn't look up the address. Please enter it manually." : error.message);
      } finally { clearTimeout(timer); finish(); }
    }, error => {
      status.textContent = ({
        1: "Location permission was denied. Please enter your shop address manually.",
        2: "We couldn't detect your current location. Please try again or enter the address manually.",
        3: "Location detection took too long. Please try again."
      })[error.code] || "We couldn't detect your current location. Please enter the address manually.";
      finish();
    }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
  });
});
