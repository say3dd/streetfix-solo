// Draws the analytics page's charts from the figures the server worked out.
// Selecting a bar highlights it and shows its breakdown underneath; selecting
// it again (or pressing Escape) clears it.
(function () {
  'use strict';

  var data = JSON.parse(document.getElementById('analytics-data').textContent);
  var ACCENT = '#0f6b63';
  var SECOND = '#7fb8b1';
  var DIMMED = '#e2e5ea';
  var MUTED = '#6b7280';
  var GRID = '#eef0f3';

  Chart.defaults.font.family = '"IBM Plex Sans", system-ui, sans-serif';
  Chart.defaults.color = MUTED;

  // Make an element with an optional class and text, safely (no HTML).
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function stat(label, value) {
    var box = el('div', 'stat');
    box.appendChild(el('span', '', label));
    box.appendChild(el('b', '', value));
    return box;
  }

  function list(rows, empty) {
    var box = el('div', 'rows');
    if (!rows.length) {
      box.appendChild(el('p', 'muted small', empty));
      return box;
    }
    rows.forEach(function (row) {
      var line = el('div', 'row-line');
      line.appendChild(el('span', '', row[0]));
      line.appendChild(el('b', 'num', row[1]));
      box.appendChild(line);
    });
    return box;
  }

  function hint(target, text) {
    target.replaceChildren(el('p', 'muted small', text));
  }

  // The axis of numbers: a scale with faint gridlines and its unit named.
  // Counts get whole numbers only; days can be fractions.
  function valueAxis(unit, wholeNumbers) {
    return {
      beginAtZero: true,
      grace: '10%',
      border: { display: false },
      grid: { color: GRID },
      ticks: { precision: wholeNumbers ? 0 : undefined, maxTicksLimit: 6 },
      title: { display: true, text: unit, font: { size: 12 } },
    };
  }

  // The axis of categories: labels only, no gridlines.
  var LABEL_AXIS = { grid: { display: false }, border: { display: false } };

  // Options shared by every chart: a scale up the side, no legend.
  function options(unit, wholeNumbers, extra) {
    var base = {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false }, tooltip: { displayColors: false } },
      scales: { x: LABEL_AXIS, y: valueAxis(unit, wholeNumbers) },
      onHover: function (event, active) {
        event.native.target.style.cursor = active.length ? 'pointer' : 'default';
      },
    };
    return Object.assign(base, extra);
  }

  // Wire up selecting a bar: dim the others and show the detail.
  function selectable(chart, colours, detail, show, emptyText) {
    var selected = null;
    function paint() {
      chart.data.datasets.forEach(function (set, i) {
        set.backgroundColor = chart.data.labels.map(function (_, j) {
          return selected === null || selected === j ? colours[i] : DIMMED;
        });
      });
      chart.update();
      if (selected === null) hint(detail, emptyText);
      else show(selected);
    }
    chart.options.onClick = function (_, active) {
      if (!active.length) return;
      var index = active[0].index;
      selected = selected === index ? null : index;
      paint();
    };
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && selected !== null) {
        selected = null;
        paint();
      }
    });
    paint();
  }

  // Reports per week (or month).
  (function () {
    var bars = data.volume.bars;
    var detail = document.getElementById('volume-detail');
    var chart = new Chart(document.getElementById('volume-chart'), {
      type: 'bar',
      data: {
        labels: bars.map(function (b) { return b.label; }),
        datasets: [{
          data: bars.map(function (b) { return b.count; }),
          borderRadius: 4,
          maxBarThickness: 32,
        }],
      },
      options: options('Reports', true, {
        plugins: {
          legend: { display: false },
          tooltip: {
            displayColors: false,
            callbacks: { label: function (c) { return c.raw + ' report' + (c.raw === 1 ? '' : 's'); } },
          },
        },
      }),
    });
    selectable(chart, [ACCENT], detail, function (i) {
      var bar = bars[i];
      var stats = el('div', 'stats');
      stats.appendChild(stat('Reports', bar.count));
      stats.appendChild(stat('Added to an existing job', bar.duplicates));
      stats.appendChild(stat('New jobs', bar.new_jobs));
      stats.appendChild(stat('Median time to book in', bar.book_in));
      stats.appendChild(stat('Fixed so far', bar.fixed_percent === null ? '—' : bar.fixed_percent + '%'));
      detail.replaceChildren(
        el('h3', '', 'From ' + bar.label),
        stats,
        el('h3', '', 'By problem type'),
        list(bar.types, 'No reports came in.')
      );
    }, 'Select a bar to see what came in and how it went.');
  })();

  // Response times by priority: two bars each, to book in and to fix.
  (function () {
    var bars = data.speed.bars;
    var detail = document.getElementById('speed-detail');
    if (!bars.length) {
      hint(detail, 'No jobs came in during this period.');
      return;
    }
    var chart = new Chart(document.getElementById('speed-chart'), {
      type: 'bar',
      data: {
        labels: bars.map(function (b) { return b.label; }),
        datasets: [
          { label: 'To book in', data: bars.map(function (b) { return b.book_in_days; }), borderRadius: 4, maxBarThickness: 24 },
          { label: 'To fix', data: bars.map(function (b) { return b.fix_days; }), borderRadius: 4, maxBarThickness: 24 },
        ],
      },
      options: options('Days (median)', false, {
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: function (c) {
                var bar = bars[c.dataIndex];
                return c.dataset.label + ': ' + (c.datasetIndex === 0 ? bar.book_in : bar.fix);
              },
            },
          },
        },
      }),
    });
    selectable(chart, [ACCENT, SECOND], detail, function (i) {
      var bar = bars[i];
      var stats = el('div', 'stats');
      stats.appendChild(stat('Jobs', bar.jobs));
      stats.appendChild(stat('Median time to book in', bar.book_in));
      stats.appendChild(stat('Median time to fix', bar.fix));
      stats.appendChild(stat('Took over a week to book in', bar.slow));
      stats.appendChild(stat('Still waiting to be booked in', bar.waiting));
      detail.replaceChildren(el('h3', '', bar.label + ' priority'), stats);
    }, 'Select a priority to see its jobs.');
  })();

  // How the work ended.
  (function () {
    var bars = data.outcomes.bars;
    var detail = document.getElementById('outcomes-detail');
    var chart = new Chart(document.getElementById('outcomes-chart'), {
      type: 'bar',
      data: {
        labels: bars.map(function (b) { return b.label; }),
        datasets: [{
          data: bars.map(function (b) { return b.count; }),
          borderRadius: 4,
          maxBarThickness: 24,
        }],
      },
      options: options('Jobs', true, {
        indexAxis: 'y',
        scales: { y: LABEL_AXIS, x: valueAxis('Jobs', true) },
      }),
    });
    selectable(chart, [ACCENT], detail, function (i) {
      var bar = bars[i];
      detail.replaceChildren(
        el('h3', '', bar.label + ': ' + bar.count),
        el('p', 'muted small', bar.note),
        list(bar.reasons, 'Nothing here in this period.')
      );
    }, 'Select an outcome to see the reasons behind it.');
  })();
})();
