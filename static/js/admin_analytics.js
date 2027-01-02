/**
 * Admin analytics 
 */
(function () {
  // Part 01. Analytics data and text helpers
  var data = window.PAWHUB_ADMIN_ANALYTICS;
  if (!data) return;

  var reducedMotion =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function esc(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setText(id, text) {
    var el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  // Both bar charts scale each count against the largest count in that chart.
  function barPercentage(count, maxCount) {
    if (maxCount === 0) return 0;
    return (count / maxCount) * 100;
  }

  // Part 02. Monthly registrations use vertical bars.
  function renderRegistrationChart(container, trend) {
    if (!container) return;
    if (!trend.length) {
      container.textContent = "No registration data available yet.";
      container.setAttribute("aria-label", container.textContent);
      return;
    }

    // 第一步取得 [10, 5, 0]，第二步找到最大值 10。
    var counts = trend.map(function (month) { return month.users; });
    var maxCount = Math.max(...counts);
    container.innerHTML = trend.map(function (month) {
      // algorithm to calculate percentage height of bar based on count and max count
      var height = barPercentage(month.users, maxCount);
      return `
        <div class="registration-month">
          <div class="registration-track">
            <div class="registration-bar" style="height: ${height}%">
              <span class="registration-count">${month.users}</span>
            </div>
          </div>
          <span>${esc(month.label)}</span>
        </div>`;
    }).join("");

    var summary = trend.map(function (month) {
      return month.label + ": " + month.users + " new users";
    });
    container.setAttribute("aria-label", "Monthly user registrations. " + summary.join("; "));
  }

  function renderLegend(legendEl) {
    if (!legendEl) return;
    legendEl.innerHTML =
      '<span class="d-inline-flex align-items-center gap-2 small text-muted">' +
      '<span class="dash-legend-dot" style="background:#3b82f6"></span>New users registered</span>';
  }

  // Part 03. Sitter rankings
  function renderSitterRanking(ol, rows, emptyMessage) {
    if (!ol) return;
    if (!rows || !rows.length) {
      ol.innerHTML =
        '<li class="text-muted small py-2">' + esc(emptyMessage) + '</li>';
      return;
    }
    ol.innerHTML = rows
      .map(function (s, idx) {
        var r = idx + 1;
        var avg = s.avgRating != null ? Number(s.avgRating).toFixed(1) : "—";
        return (
          '<li class="aa-analytics-list-item d-flex align-items-center justify-content-between gap-2">' +
          '<span class="d-flex align-items-center gap-2 min-w-0">' +
          '<span class="aa-rank-badge flex-shrink-0">' +
          r +
          "</span>" +
          '<span class="fw-semibold text-truncate">' +
          esc(s.username) +
          "</span></span>" +
          '<span class="text-muted small flex-shrink-0">' +
          avg +
          ' <i class="bi bi-star-fill text-warning" aria-hidden="true"></i></span></li>'
        );
      })
      .join("");
  }

  // Part 04. Most Popular services
  function renderPopularServices(ul) {
    if (!ul) return;
    var rows = data.popularServices || [];
    if (!rows.length) {
      ul.innerHTML =
        '<li class="text-muted small">No completed services yet.</li>';
      return;
    }
    var counts = rows.map(function (row) { return row.count; });
    var maxCount = Math.max(...counts);
    ul.innerHTML = rows
      .map(function (r) {
        // algorithm to calculate percentage width of bar based on count and max count
        var pct = barPercentage(r.count, maxCount);
        return (
          '<li class="mb-3">' +
          '<div class="d-flex justify-content-between small mb-1">' +
          '<span class="fw-medium">' +
          esc(r.serviceType) +
          "</span>" +
          '<span class="text-muted">' +
          (r.count || 0) +
          "</span></div>" +
          '<div class="aa-analytics-bar-track">' +
          '<div class="aa-analytics-bar-fill" style="width:' +
          (reducedMotion ? pct : 0) +
          '%"></div></div></li>'
        );
      })
      .join("");

    if (!reducedMotion) {
      window.requestAnimationFrame(function () {
        ul.querySelectorAll(".aa-analytics-bar-fill").forEach(function (bar, i) {
          var row = rows[i];
          var pct = barPercentage(row.count, maxCount);
          window.setTimeout(function () {
            bar.style.width = pct + "%";
          }, 40 + i * 70);
        });
      });
    }
  }

  // Part 05. Display totals and charts
  setText("aa-total-services", String(data.totalServices != null ? data.totalServices : "—"));
  setText(
    "aa-total-applications",
    String(data.totalApplications != null ? data.totalApplications : "—")
  );
  setText(
    "aa-popular-service",
    data.popularServiceName != null ? data.popularServiceName : "—"
  );

  renderRegistrationChart(document.getElementById("aa-registration-chart"), data.monthlyRegistrations || []);
  renderLegend(document.getElementById("aa-registration-legend"));

  // Part 06.  sitter rankings and popular services
  renderSitterRanking(
    document.getElementById("aa-top-sitters"),
    data.topSitters,
    "Not enough reviews to rank sitters yet."
  );
  renderSitterRanking(
    document.getElementById("aa-attention-sitters"),
    data.attentionSitters,
    "No sitters have an average rating below 3 stars."
  );
  renderPopularServices(document.getElementById("aa-popular-services"));
})();
