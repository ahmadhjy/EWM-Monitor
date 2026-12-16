(() => {
  const root = document.querySelector('[data-market]');
  if (!root) return;
  const ar = document.documentElement.lang === 'ar';
  const strings = ar ? {
    live: 'مباشر', last: 'آخر سعر', empty: 'بانتظار السعر', chartEmpty: 'لا تتوفر بيانات لهذه الفترة بعد.',
    loading: 'جارٍ تحميل الرسم البياني…', candles: 'شمعة', high: 'أعلى', low: 'أدنى',
  } : {
    live: 'Live', last: 'Last seen', empty: 'Awaiting feed', chartEmpty: 'No price history available for this range yet.',
    loading: 'Loading price history…', candles: 'bars', high: 'high', low: 'low',
  };
  const dates = new Intl.DateTimeFormat(ar ? 'ar' : 'en', {dateStyle: 'medium', timeStyle: 'short'});
  root.querySelectorAll('[data-local-time]').forEach(node => {
    if (node.dateTime) node.textContent = dates.format(new Date(node.dateTime));
  });

  const search = root.querySelector('[data-instrument-search]');
  if (search) search.addEventListener('input', () => {
    const query = search.value.toLowerCase().replace(/[\s/.-]/g, '');
    let total = 0;
    root.querySelectorAll('[data-instrument-group]').forEach(group => {
      let count = 0;
      group.querySelectorAll('[data-instrument-entry]').forEach(row => {
        row.hidden = !row.dataset.search.toLowerCase().replace(/[\s/.-]/g, '').includes(query);
        if (!row.hidden) count++;
      });
      group.hidden = count === 0;
      total += count;
    });
    root.querySelector('[data-search-empty]').hidden = total > 0;
  });

  const quotes = [...root.querySelectorAll('[data-quote]')];
  let quoteTimer;
  let quoteRequest;
  async function updateQuotes() {
    if (document.hidden || quoteRequest) return;
    const controller = new AbortController();
    quoteRequest = controller;
    const timeout = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(root.dataset.quotesUrl, {signal: controller.signal});
      if (!response.ok) throw new Error('Quote feed unavailable');
      const {quotes: values} = await response.json();
      quotes.forEach(card => {
        const quote = values[card.dataset.quote];
        const status = card.querySelector('[data-quote-status]');
        status.textContent = quote ? (quote.live ? strings.live : strings.last) : strings.empty;
        status.classList.toggle('is-live', Boolean(quote?.live));
        card.querySelector('[data-price]').textContent = quote?.price ?? '—';
        const time = card.querySelector('[data-quote-time]');
        if (time && quote) {
          time.dateTime = quote.time;
          time.textContent = dates.format(new Date(quote.time));
        }
      });
    } catch {
      quotes.forEach(card => {
        const status = card.querySelector('[data-quote-status]');
        if (status.classList.contains('is-live')) status.textContent = strings.last;
        status.classList.remove('is-live');
      });
    } finally {
      clearTimeout(timeout);
      quoteRequest = null;
      if (!document.hidden) quoteTimer = setTimeout(updateQuotes, 5000);
    }
  }
  if (quotes.length) {
    document.addEventListener('visibilitychange', () => {
      clearTimeout(quoteTimer);
      if (document.hidden) quoteRequest?.abort();
      else updateQuotes();
    });
    updateQuotes();
  }

  const chart = root.querySelector('[data-chart-url]');
  if (!chart) return;
  const canvas = chart.querySelector('[data-chart]');
  const context = canvas.getContext('2d');
  const status = chart.querySelector('[data-chart-status]');
  const eventsList = chart.querySelector('[data-chart-events]');
  const precision = Number(chart.dataset.precision);
  const number = new Intl.NumberFormat('en', {minimumFractionDigits: precision, maximumFractionDigits: precision});
  let bars = [];
  let events = [];
  let range = '7d';
  let mode = 'candle';
  let cursor = null;
  let chartRequest;
  let chartSummary = strings.loading;

  function draw() {
    if (!context) return;
    const {width, height} = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const scale = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.setTransform(scale, 0, 0, scale, 0, 0);
    if (!bars.length) return;

    const left = 12, right = width - (width < 400 ? 73 : 88), top = 13, bottom = height - 30;
    const first = bars[0][0], last = bars[bars.length - 1][0];
    const high = Math.max(...bars.map(row => row[2]));
    const low = Math.min(...bars.map(row => row[3]));
    const padding = Math.max((high - low) * 0.07, 10 ** -precision);
    const x = value => left + (value - first) * (right - left) / Math.max(1, last - first);
    const y = value => top + (high + padding - value) * (bottom - top) / (high - low + padding * 2);
    context.font = '11px system-ui';
    context.strokeStyle = '#e2e9f1';
    context.fillStyle = '#52647a';
    for (let index = 0; index <= 4; index++) {
      const value = high + padding - (high - low + padding * 2) * index / 4;
      const pos = y(value);
      context.beginPath();
      context.moveTo(left, pos);
      context.lineTo(right, pos);
      context.stroke();
      context.fillText(number.format(value), right + 8, pos + 4);
    }
    const stamp = new Intl.DateTimeFormat(ar ? 'ar' : 'en', range === '1d' ? {hour: 'numeric'} : {month: 'short', day: 'numeric'});
    const labels = width < 420 ? 2 : 4;
    for (let index = 0; index <= labels; index++) {
      const epoch = first + (last - first) * index / labels;
      const label = stamp.format(new Date(epoch * 1000));
      context.fillText(label, Math.max(left, x(epoch) - context.measureText(label).width / 2), height - 8);
    }

    for (const event of events) {
      if (event.time < first || event.time > last) continue;
      const pos = x(event.time);
      context.strokeStyle = '#9e6b25';
      context.setLineDash([2, 4]);
      context.beginPath();
      context.moveTo(pos, top);
      context.lineTo(pos, bottom);
      context.stroke();
      context.setLineDash([]);
    }

    if (mode === 'line') {
      context.beginPath();
      bars.forEach((bar, index) => index ? context.lineTo(x(bar[0]), y(bar[4])) : context.moveTo(x(bar[0]), y(bar[4])));
      context.lineWidth = 2;
      context.strokeStyle = '#174e9b';
      context.stroke();
      context.lineWidth = 1;
    } else {
      const candleWidth = Math.max(1.1, Math.min(9, (right - left) / bars.length * 0.63));
      for (const [time, open, peak, trough, close] of bars) {
        const pos = x(time);
        context.strokeStyle = context.fillStyle = close >= open ? '#0e795b' : '#b54441';
        context.beginPath();
        context.moveTo(pos, y(peak));
        context.lineTo(pos, y(trough));
        context.stroke();
        context.fillRect(pos - candleWidth / 2, Math.min(y(open), y(close)), candleWidth, Math.max(1, Math.abs(y(open) - y(close))));
      }
    }

    if (cursor === null || cursor < left || cursor > right) {
      status.textContent = chartSummary;
      return;
    }
    const selected = bars.reduce((best, bar) => Math.abs(x(bar[0]) - cursor) < Math.abs(x(best[0]) - cursor) ? bar : best);
    const pos = x(selected[0]);
    context.strokeStyle = '#537395';
    context.setLineDash([3, 3]);
    context.beginPath();
    context.moveTo(pos, top);
    context.lineTo(pos, bottom);
    context.stroke();
    context.setLineDash([]);
    status.textContent = `${dates.format(new Date(selected[0] * 1000))} · ${number.format(selected[4])} · ${strings.high} ${number.format(selected[2])} · ${strings.low} ${number.format(selected[3])}`;
  }

  async function loadChart({silent = false} = {}) {
    chartRequest?.abort();
    const controller = new AbortController();
    chartRequest = controller;
    if (!silent) {
      bars = [];
      events = [];
      eventsList.hidden = true;
      status.textContent = strings.loading;
      draw();
    }
    try {
      const url = new URL(chart.dataset.chartUrl, location.href);
      url.searchParams.set('range', range);
      const response = await fetch(url, {signal: controller.signal});
      if (!response.ok) throw new Error('Chart unavailable');
      const data = await response.json();
      if (controller.signal.aborted) return;
      bars = data.bars;
      events = data.events;
      chartSummary = bars.length ? `${bars.length} ${strings.candles} · ${dates.format(new Date(bars[bars.length - 1][0] * 1000))}` : strings.chartEmpty;
      status.textContent = chartSummary;
      eventsList.replaceChildren(...events.map(event => {
        const link = document.createElement('a');
        link.href = event.source;
        link.textContent = `${event.title} · ${dates.format(new Date(event.time * 1000))}`;
        return link;
      }));
      eventsList.hidden = events.length === 0;
      draw();
    } catch {
      if (!controller.signal.aborted && !silent) status.textContent = strings.chartEmpty;
    }
  }

  function bindOptions(attribute, change) {
    const buttons = [...chart.querySelectorAll(`[data-${attribute}]`)];
    for (const button of buttons) button.addEventListener('click', () => {
      buttons.forEach(item => item.setAttribute('aria-pressed', String(item === button)));
      change(button.dataset[attribute]);
    });
  }
  bindOptions('range', value => { if (range !== value) { range = value; cursor = null; loadChart(); } });
  bindOptions('mode', value => { mode = value; draw(); });
  canvas.addEventListener('pointermove', event => { cursor = event.offsetX; draw(); });
  canvas.addEventListener('pointerleave', () => { cursor = null; draw(); });
  new ResizeObserver(draw).observe(canvas);
  setInterval(() => { if (!document.hidden) loadChart({silent: true}); }, 120000);
  loadChart();
})();
