(function () {
  // Part 01. Restore saved form values
  var form = document.getElementById("create-service-form");
  var savedValues = JSON.parse(form.dataset.savedValues);
  Object.keys(savedValues).forEach(function (name) {
    var field = form.elements.namedItem(name);
    if (field) field.value = savedValues[name];
  });
  // Part 02. Pet taxi addresses and form submission
  // Retrieve Service Type from create_service.html 
  var serviceType = form.elements.namedItem("service_type");
  function syncTaxiAddresses() {
    var isTaxi = serviceType.value === "Pet Taxi";
    document.getElementById("taxi-address-fields").hidden = !isTaxi;
    document.getElementById("full-address-field").hidden = isTaxi;
    // Disable the full address field when Pet Taxi is selected, and enable pickup/destination fields.
    form.elements.namedItem("full_address").disabled = isTaxi;
    ["pickup_address", "destination_address"].forEach(function (name) {
      var field = form.elements.namedItem(name);
      field.disabled = !isTaxi;
      field.required = isTaxi;
    });
  }
  serviceType.addEventListener("change", syncTaxiAddresses);
  syncTaxiAddresses();
  form.addEventListener("submit", function (event) {
    if (!form.reportValidity()) event.preventDefault();
  });
  var dateEl = document.getElementById("service-date");
  var timeEl = document.getElementById("service-time");
  if (!dateEl || !timeEl) return;
  // Part 03. Earliest booking time in Kuala Lumpur
  var KL_TIMEZONE = "Asia/Kuala_Lumpur";

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function klNowParts() {
    var parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: KL_TIMEZONE,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(new Date());
    var out = {};
    parts.forEach(function (p) {
      out[p.type] = p.value;
    });
    return out;
  }

  function syncMinTime() {
    var now = klNowParts();
    var ymd = now.year + "-" + now.month + "-" + now.day;
    var hm = now.hour + ":" + now.minute;
    dateEl.min = ymd;
    if (!dateEl.value) {
      timeEl.removeAttribute("min");
      return;
    }
    if (dateEl.value === ymd) {
      timeEl.min = hm;
    } else {
      timeEl.removeAttribute("min");
    }
  }

  dateEl.addEventListener("change", syncMinTime);
  syncMinTime();
})();
