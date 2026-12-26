(() => {
  window.CL_REPORT_INIT_CHARTS = function (preferences = {}) {
  const tabs = document.querySelectorAll('[data-report-tab]');
  const validViews = ['overview', 'targets', 'details', 'locations'];
  function selectView(view) {
    if (!validViews.includes(view)) view = 'overview';
    document.querySelectorAll('[data-report-view]').forEach(panel => { panel.hidden = panel.dataset.reportView !== view; });
    document.getElementById('report-view-input').value = view;
    tabs.forEach(tab => {
      tab.classList.toggle('primary', tab.dataset.reportTab === view);
      tab.setAttribute('aria-pressed', String(tab.dataset.reportTab === view));
    });
    window.dispatchEvent(new Event('report-view-change'));
  }
  tabs.forEach(tab => {
    if (tab.dataset.reportsBound) return;
    tab.dataset.reportsBound = '1';
    tab.addEventListener('click', () => {
    const url = new URL(window.location.href);
    url.searchParams.set('view', tab.dataset.reportTab);
    history.replaceState(null, '', url);
    selectView(tab.dataset.reportTab);
    });
  });
  selectView(preferences.view || new URLSearchParams(location.search).get('view'));
  document.querySelectorAll('.report-suggest-target').forEach(button => {
    if (button.dataset.reportsBound) return;
    button.dataset.reportsBound = '1';
    button.addEventListener('click', () => {
      const field = document.querySelector(`input[name="${button.dataset.targetInput}"]`);
      const value = Number(button.dataset.baseline) * 1.1;
      field.value = button.dataset.money === 'true' ? value.toFixed(2) : Math.ceil(value);
      field.dispatchEvent(new Event('input', {bubbles: true}));
    });
  });
  const data = JSON.parse(document.getElementById('reportChartData').textContent);
  const colours = ['#ff87bd', '#92c7ff', '#75ddba', '#b9acff', '#ffd084', '#77dce9', '#e8a8ec'];
  const pieColours = ['#8d55be','#4985bd','#3b9f7d','#d2659f','#cc9638','#37a2ad','#9a7ba8'];
  const svgNS = 'http://www.w3.org/2000/svg';
  function svgElement(tag, attrs, text) {
    const element = document.createElementNS(svgNS, tag);
    Object.entries(attrs).forEach(([key, value]) => element.setAttribute(key, value));
    if (text !== undefined) element.textContent = text;
    return element;
  }
  const targetContainer = document.getElementById('report-target-line');
  if (targetContainer && !targetContainer.dataset.chartReady) {
    targetContainer.dataset.chartReady = "1";
    const {labels, metrics} = JSON.parse(document.getElementById('report-target-line-data').textContent);
    const hasNegative = metrics.some(metric => metric.comparison.some(value => Number(value) < 0));
    const min = hasNegative ? -100 : 0;
    const x = index => 96 + index * 112;
    const y = percent => 224 - (percent - min) / (100 - min) * 202;
    const chart = svgElement('svg', {viewBox: '0 0 840 280', role: 'img',
      'aria-label': 'Financial-year figures and targets on a shared percentage scale. Exact figures follow in the table.'});
    const legend = document.createElement('div');
    legend.className = 'report-target-legend';
    for (let percent = min; percent <= 100; percent += 50) {
      chart.append(svgElement('line', {x1: 54, x2: 814, y1: y(percent), y2: y(percent),
        stroke: percent === 0 ? '#a58ba8' : '#ffffff24'}));
      chart.append(svgElement('text', {x: 47, y: y(percent) + 4, 'text-anchor': 'end', 'font-size': 13}, `${percent}%`));
    }
    labels.forEach((label, index) => {
      const words = label.split(' ');
      const text = svgElement('text', {x: x(index), y: 246, 'text-anchor': 'middle', 'font-size': 13});
      text.append(svgElement('tspan', {x: x(index)}, words.slice(0, 2).join(' ')),
        svgElement('tspan', {x: x(index), dy: 16}, words.slice(2).join(' ')));
      chart.append(text);
    });
    metrics.forEach((metric, index) => {
      const colour = colours[index];
      const scale = Math.max(...metric.comparison.map(value => Math.abs(Number(value)))) || 1;
      const points = metric.comparison.flatMap((value, column) => value === null ? [] :
        [{x: x(column), y: y(Number(value) / scale * 100), value, label: labels[column]}]);
      const series = svgElement('g', {stroke: colour, fill: colour});
      series.append(svgElement('polyline', {points: points.map(point => `${point.x},${point.y}`).join(' '),
        fill: 'none', 'stroke-width': 2.5}));
      const formatter = new Intl.NumberFormat('en-GB', metric.money ?
        {style: 'currency', currency: 'GBP'} : {maximumFractionDigits: 0});
      points.forEach(point => {
        const dot = svgElement('circle', {cx: point.x, cy: point.y, r: 4, stroke: '#fff'});
        dot.append(svgElement('title', {}, `${metric.label} · ${point.label}: ${formatter.format(Number(point.value))}`));
        series.append(dot);
      });
      chart.append(series);
      const option = document.createElement('label');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.checked = true;
      checkbox.style.accentColor = colour;
      checkbox.addEventListener('change', () => series.setAttribute('display', checkbox.checked ? 'inline' : 'none'));
      const swatch = document.createElement('span');
      swatch.className = 'report-chart-swatch';
      swatch.style.backgroundColor = colour;
      swatch.setAttribute('aria-hidden', 'true');
      option.append(checkbox, swatch, document.createTextNode(metric.label));
      legend.append(option);
    });
    const scroll = document.createElement('div');
    scroll.className = 'report-target-line-scroll';
    scroll.append(chart);
    targetContainer.append(legend, scroll);
    targetContainer.hidden = false;
  }
  document.querySelectorAll('[data-pie-chart]').forEach(container => {
    const rows = data[container.dataset.pieChart].filter(row => row.value > 0);
    const total = rows.reduce((sum, row) => sum + row.value, 0);
    if (!total) { container.textContent = 'No records in this period.'; return; }
    const layout = document.createElement('div'); layout.className = 'report-donut-layout';
    const chart = svgElement('svg', {viewBox: '0 0 200 200', role: 'img', 'aria-label': 'Distribution; exact values listed alongside'});
    let offset = 0;
    const circumference = 2 * Math.PI * 70;
    const legend = document.createElement('ul'); legend.className = 'report-chart-legend';
    rows.forEach((row, index) => {
      const fraction = row.value / total;
      chart.append(svgElement('circle', {cx: 100, cy: 100, r: 70, fill: 'none', stroke: pieColours[index % pieColours.length], 'stroke-width': 30,
        'stroke-dasharray': `${fraction * circumference} ${circumference}`, 'stroke-dashoffset': -offset * circumference, transform: 'rotate(-90 100 100)'}));
      offset += fraction;
      const item = document.createElement('li');
      const swatch = document.createElement('span'); swatch.style.backgroundColor = pieColours[index % pieColours.length]; swatch.className = 'report-chart-swatch';
      item.append(swatch, document.createTextNode(`${row.label}: ${row.value} (${(fraction * 100).toFixed(1)}%)`));
      legend.append(item);
    });
    chart.append(svgElement('text', {x: 100, y: 106, 'text-anchor': 'middle', 'font-size': 26}, total));
    layout.append(chart, legend); container.append(layout);
  });
  const dateFormats = {
    month: new Intl.DateTimeFormat('en-GB', {month: 'short', year: 'numeric', timeZone: 'UTC'}),
    shortDate: new Intl.DateTimeFormat('en-GB', {day: 'numeric', month: 'short', timeZone: 'UTC'}),
    fullDate: new Intl.DateTimeFormat('en-GB', {day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC'}),
  };
  const dateOf = label => {
    const [year, month, day = '01'] = label.split('-');
    return new Date(`${year.padStart(4, '0')}-${month}-${day}T00:00:00Z`);
  };
  const numberFormat = measure => new Intl.NumberFormat('en-GB', {maximumFractionDigits: measure === 'workload' ? 2 : 0});
  const maximum = rows => rows.reduce((max, row) => Math.max(max, row.value), 0);
  const dateLabel = (row, grain) => {
    if (grain === 'month') return dateFormats.month.format(dateOf(row.label));
    const first = dateFormats.fullDate.format(dateOf(row.label));
    return row.end && row.end !== row.label ? `${first} – ${dateFormats.fullDate.format(dateOf(row.end))}` : first;
  };

  function trendTicks(max, measure) {
    const units = measure === 'workload' ? 100 : 1;
    const limit = Math.round(max * units);
    const ideal = Math.max(1, Math.ceil(limit / 8));
    const magnitude = 10 ** Math.floor(Math.log10(ideal));
    const step = [1, 2, 2.5, 5, 10].map(factor => Math.ceil(factor * magnitude)).find(value => value >= ideal);
    return Array.from({length: Math.ceil(limit / step) + 1}, (_, index) => index * step / units);
  }

  function drawTrend(container, rows, grain) {
    const max = maximum(rows);
    if (!max) {
      container.textContent = 'No records in this period.';
      container.removeAttribute('tabindex');
      return;
    }
    container.tabIndex = 0;
    const measure = container.dataset.lineChart;
    const number = numberFormat(measure);
    const ticks = trendTicks(max, measure);
    const top = ticks.at(-1);
    const width = 600, bottom = 190, right = 564;
    const left = Math.max(48, number.format(top).length * 7 + 12);
    const x = index => rows.length === 1 ? (left + right) / 2 : left + index / (rows.length - 1) * (right - left);
    const y = value => bottom - (value / top) * 166;
    const months = [];
    if (grain !== 'month') {
      for (const [index, row] of rows.entries()) {
        const month = row.label.slice(0, 7);
        if (months.at(-1)?.label !== month) months.push({label: month, start: index, end: index});
        else months.at(-1).end = index;
      }
    }
    const groupMonths = grain !== 'month' && months.length <= 6;
    const showYears = !groupMonths && grain !== 'month' && rows[0].label.slice(0, 4) !== rows.at(-1).label.slice(0, 4);
    const colour = colours[['bookings', 'waivers', 'participants', 'workload'].indexOf(measure)];
    const chart = svgElement('svg', {viewBox: `0 0 ${width} ${groupMonths || showYears ? 250 : 230}`, role: 'img',
      'aria-label': `${container.dataset.chartLabel} by ${grain}. Exact figures below.`});
    ticks.forEach(value => {
      const lineY = y(value);
      chart.append(svgElement('line', {x1: left, y1: lineY, x2: right, y2: lineY, stroke: value ? '#ffffff24' : '#ffffff58'}));
      chart.append(svgElement('text', {x: left - 8, y: lineY + 4, 'text-anchor': 'end', 'font-size': 12,
        class: 'report-y-tick'}, number.format(value)));
    });
    if (groupMonths) {
      for (const month of months) {
        if (month.start > 0) {
          const boundary = (x(month.start - 1) + x(month.start)) / 2;
          chart.append(svgElement('line', {x1: boundary, x2: boundary, y1: 24, y2: bottom + 5, stroke: '#ffffff24'}));
        }
        chart.append(svgElement('text', {x: (x(month.start) + x(month.end)) / 2, y: 237, 'text-anchor': 'middle',
          'font-size': 12, class: 'report-month-label'}, dateFormats.month.format(dateOf(month.label))));
      }
    }
    const points = rows.map((row, index) => [x(index), y(row.value)]);
    const coordinates = points.map(point => point.join(',')).join(' ');
    const gradientId = `report-area-${measure}`;
    const gradient = svgElement('linearGradient', {id: gradientId, x2: '0%', y2: '100%'});
    gradient.append(svgElement('stop', {offset: '0%', 'stop-color': colour, 'stop-opacity': .55}),
      svgElement('stop', {offset: '100%', 'stop-color': colour, 'stop-opacity': .08}));
    const defs = svgElement('defs', {});
    defs.append(gradient);
    chart.append(defs);
    if (points.length > 1) chart.append(svgElement('polygon', {
      points: `${points[0][0]},${bottom} ${coordinates} ${points.at(-1)[0]},${bottom}`, fill: `url(#${gradientId})`}));
    chart.append(svgElement('polyline', {points: coordinates, fill: 'none', stroke: colour, 'stroke-width': 3, 'stroke-linejoin': 'round'}));
    if (rows.length <= 120) {
      rows.forEach((row, index) => {
        const [cx, cy] = points[index];
        const point = svgElement('circle', {cx, cy, r: rows.length > 45 ? 2 : 3.5, fill: colour});
        point.append(svgElement('title', {}, `${dateLabel(row, grain)}: ${number.format(row.value)}${container.dataset.chartUnit}`));
        chart.append(point);
      });
    }
    const labelCount = Math.min(rows.length, groupMonths ? 15 : 10);
    for (let slot = 0; slot < labelCount; slot += 1) {
      const index = labelCount === 1 ? 0 : Math.round(slot * (rows.length - 1) / (labelCount - 1));
      const row = rows[index];
      const date = dateOf(row.label);
      const label = grain === 'month' ? dateFormats.month.format(date)
        : groupMonths ? date.getUTCDate() : dateFormats.shortDate.format(date);
      const tick = svgElement('text', {x: x(index), y: 213, 'text-anchor': 'middle', 'font-size': 11, class: 'report-x-tick'}, label);
      if (showYears) tick.append(svgElement('tspan', {x: x(index), dy: 15}, date.getUTCFullYear()));
      tick.append(svgElement('title', {}, dateLabel(row, grain)));
      chart.append(tick);
    }
    container.replaceChildren(chart);
  }

  const measure = document.getElementById('report-trend-measure');
  const breakdown = document.getElementById('report-trend-breakdown');
  if (measure && breakdown) {
    const panels = [...document.querySelectorAll('[data-trend-panel]')];
    const monthCount = data.bookings.length;
    if (data.breakdowns?.week) breakdown.value = monthCount === 1 ? 'day' : monthCount <= 4 ? 'week' : 'month';
    if (preferences.measure && [...measure.options].some(option => option.value === preferences.measure)) measure.value = preferences.measure;
    if (preferences.breakdown && [...breakdown.options].some(option => option.value === preferences.breakdown)) breakdown.value = preferences.breakdown;
    const trendRows = key => data.breakdowns?.[breakdown.value]?.[key] || data[key];
    function showFigures(panel) {
      const list = panel.querySelector('[data-trend-figures]');
      if (!list.closest('details').open) return;
      const rows = trendRows(panel.dataset.trendPanel);
      const max = maximum(rows);
      const number = numberFormat(panel.dataset.trendPanel);
      const unit = panel.querySelector('[data-line-chart]').dataset.chartUnit;
      const output = document.createDocumentFragment();
      for (const row of rows) {
        const item = document.createElement('div');
        item.className = 'report-bar-row';
        const label = document.createElement('span');
        label.textContent = dateLabel(row, breakdown.value);
        const track = document.createElement('div');
        track.className = 'report-bar-track';
        const bar = document.createElement('div');
        bar.style.width = `${max ? row.value / max * 100 : 0}%`;
        track.append(bar);
        const value = document.createElement('strong');
        value.textContent = number.format(row.value) + unit;
        item.append(label, track, value);
        output.append(item);
      }
      list.replaceChildren(output);
    }
    function showTrend() {
      const grain = breakdown.value;
      for (const panel of panels) {
        panel.hidden = panel.dataset.trendPanel !== measure.value;
        if (panel.hidden) continue;
        const note = panel.querySelector('[data-trend-note]');
        note.textContent = `${note.dataset.trendNote} each ${grain}.`;
        drawTrend(panel.querySelector('[data-line-chart]'), trendRows(measure.value), grain);
        showFigures(panel);
      }
    }
    for (const panel of panels) panel.querySelector('details').addEventListener('toggle', () => showFigures(panel));
    measure.addEventListener('change', showTrend);
    breakdown.addEventListener('change', showTrend);
    showTrend();
  }
  };
  window.CL_REPORT_INIT_CHARTS();
})();
