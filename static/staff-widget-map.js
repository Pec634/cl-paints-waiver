/* Opt-in browser-only route preview. No address/location sent before a
 * staff member explicitly requests the map and consents to device location. */
(() => {
  const panel = document.getElementById('inline-route');
  if (!panel) return;
  const show = document.getElementById('show-route');
  const hide = document.getElementById('hide-route');
  const status = document.getElementById('route-status');
  const frame = document.getElementById('route-frame');
  let generation = 0;
  function close() {
    generation++;
    frame.replaceChildren();
    hide.hidden = true;
    show.disabled = false;
    status.textContent = '';
  }
  hide.addEventListener('click', close);
  window.addEventListener('pagehide', close);
  show.addEventListener('click', () => {
    close();
    const requested = generation;
    if (!window.isSecureContext || !navigator.geolocation) {
      status.textContent = 'Location unavailable. Use Preview route in Google Maps or Start live navigation above.';
      return;
    }
    show.disabled = true;
    hide.hidden = false;
    status.textContent = 'Waiting for your current location…';
    function failed() {
      if (requested !== generation) return;
      show.disabled = false;
      hide.hidden = true;
      status.textContent = 'Location unavailable or not shared. Use the Google Maps buttons above instead.';
    }
    navigator.geolocation.getCurrentPosition(position => {
      if (requested !== generation) return;
      const {latitude, longitude} = position.coords;
      if (!Number.isFinite(latitude) || !Number.isFinite(longitude) ||
          latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) return failed();
      const map = new URL('https://www.google.com/maps/embed/v1/directions');
      map.searchParams.set('key', panel.dataset.mapsKey);
      map.searchParams.set('origin', latitude.toFixed(6)+','+longitude.toFixed(6));
      map.searchParams.set('destination', panel.dataset.destination);
      map.searchParams.set('mode', 'driving');
      if (map.href.length > 4096) return failed();
      const iframe = document.createElement('iframe');
      iframe.title = 'Google Maps interactive route preview';
      // Google requires base-domain referrer for an appropriately restricted
      // Embed browser key; never send the protected event page URL as referrer.
      iframe.referrerPolicy = 'strict-origin-when-cross-origin';
      iframe.allowFullscreen = true;
      iframe.src = map.href;
      frame.replaceChildren(iframe);
      show.disabled = false;
      status.textContent = 'Route preview requested. If Maps cannot display it, use the Google Maps buttons above.';
    }, failed, {enableHighAccuracy:false, timeout:12000, maximumAge:0});
  });
})();
