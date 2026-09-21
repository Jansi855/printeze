document.addEventListener("DOMContentLoaded", () => {
  const section = document.querySelector("[data-location-endpoint]");
  if (!section) return;
  const button = document.getElementById("detect-location");
  const status = document.getElementById("location-status");
  const form = section.closest("form");
  const showError = () => {
    status.className = "location-status field-error";
    status.textContent = "Could not detect your location. Enter the address manually.";
  };
  button.hidden = false;
  button.addEventListener("click", () => {
    if (!window.isSecureContext || !navigator.geolocation) {
      showError();
      return;
    }
    button.disabled = true;
    const addressFields = ["address", "locality", "city", "district", "state", "pin_code", "country"];
    const previousValues = Object.fromEntries(addressFields.map(name => [name, form.elements[name].value]));
    button.textContent = "Detecting location…";
    status.className = "location-status";
    status.textContent = "Waiting for your location. You can always enter the address manually.";
    const finish = () => { button.disabled = false; button.textContent = "📍 Use current location"; };
    navigator.geolocation.getCurrentPosition(async position => {
      const latitude = position.coords.latitude.toFixed(6);
      const longitude = position.coords.longitude.toFixed(6);
      form.elements.latitude.value = latitude;
      form.elements.longitude.value = longitude;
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
        status.className = "location-status location-success";
        status.textContent = "✓ Location found. Please review your address.";
      } catch (error) {
        showError();
      } finally { clearTimeout(timer); finish(); }
    }, error => {
      showError();
      finish();
    }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
  });
});
