/* NSE Momentum Radar — static dashboard controller (no dependencies). */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const state = {
    latest: null,
    tracker: null,
    backtest: null,
    history: null,
    screenId: null,
    universe: 'ALL',
    view: 'matches',
    search: '',
    trackerSearch: '',
    sort: { key: 'monthly_rsi', dir: 'desc' },
    tradeFilter: 'all',
    showAllTrades: false,
  };

  const UNIVERSE_SHORT = {
    ALL: 'All indices',
    NIFTY_50: 'Nifty 50',
    NIFTY_NEXT_50: 'Next 50',
    NIFTY_MIDCAP_150: 'Midcap 150',
    NIFTY_SMALLCAP_250: 'Smallcap 250',
    NIFTY_MICROCAP_250: 'Microcap 250',
    NIFTY_500: 'Nifty 500',
  };

  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  // ------------------------------ formatting ------------------------------
  const isNum = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  const num = (v) => (isNum(v) ? Number(v) : null);
  const trimNum = (v) => (isNum(v) ? String(Number(Number(v).toFixed(2))) : '—');

  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function fmtNum(v, digits = 2) {
    const n = num(v);
    if (n === null) return '—';
    return n.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function fmtInt(v) {
    const n = num(v);
    if (n === null) return '—';
    return Math.round(n).toLocaleString('en-IN');
  }

  function fmtSigned(v, digits = 2, suffix = '%') {
    const n = num(v);
    if (n === null) return '—';
    const sign = n > 0 ? '+' : n < 0 ? '−' : '';
    return `${sign}${Math.abs(n).toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })}${suffix}`;
  }

  function fmtSignPlain(v, digits = 2) {
    const n = num(v);
    if (n === null) return '—';
    return `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n).toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
  }

  function fmtInr(v, digits = 2) {
    const n = num(v);
    if (n === null) return '—';
    const sign = n < 0 ? '−' : '';
    return `${sign}₹${Math.abs(n).toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
  }

  function fmtSignedInr(v, digits = 0) {
    const n = num(v);
    if (n === null) return '—';
    const sign = n > 0 ? '+' : n < 0 ? '−' : '';
    return `${sign}₹${Math.abs(n).toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
  }

  function fmtCr(v, digits = 2) {
    const n = num(v);
    if (n === null) return '—';
    return `₹${(n / 1e7).toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })} Cr`;
  }

  function chgClass(v) {
    const n = num(v);
    if (n === null || Math.abs(n) < 0.005) return 'flat';
    return n > 0 ? 'up' : 'down';
  }

  function shortDate(iso) {
    if (!iso) return '—';
    const d = new Date(`${String(iso).slice(0, 10)}T00:00:00Z`);
    if (Number.isNaN(d.getTime())) return esc(iso);
    return `${String(d.getUTCDate()).padStart(2, '0')} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
  }

  function longDate(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return esc(iso);
    try {
      return `${new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', year: 'numeric',
        hour: '2-digit', minute: '2-digit', hour12: false,
      }).format(d)} IST`;
    } catch (_) {
      return esc(iso);
    }
  }

  function monthTick(iso) {
    const d = new Date(`${String(iso).slice(0, 10)}T00:00:00Z`);
    if (Number.isNaN(d.getTime())) return '';
    return `${MONTHS[d.getUTCMonth()]} '${String(d.getUTCFullYear()).slice(2)}`;
  }

  function shortUniverse(key) {
    return UNIVERSE_SHORT[key] || (state.latest?.universes?.[key]?.label || key);
  }

  function screenMeta(id) {
    return (state.latest?.screens || []).find((s) => s.id === id);
  }

  function failLabel(label) {
    return ({ 'Relative strength': 'RS filter', History: 'History < 15 months' }[label] || label);
  }

  function badge(text, cls = 'neutral', title = '') {
    return `<span class="badge ${cls}"${title ? ` title="${esc(title)}"` : ''}>${esc(text)}</span>`;
  }

  function rsiPill(value, pass, eligible = true) {
    const cls = !eligible ? 'neutral' : pass ? 'pass' : 'fail';
    const title = !eligible ? 'Not enough history for a reliable reading' : pass ? 'Rule passed' : 'Rule not met';
    return `<span class="rsi-pill ${cls}" title="${title}">${fmtNum(value, 2)}</span>`;
  }

  function showToast(message) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = message;
    el.hidden = false;
    requestAnimationFrame(() => el.classList.add('show'));
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => {
      el.classList.remove('show');
      setTimeout(() => { el.hidden = true; }, 220);
    }, 2600);
  }

  // ------------------------------- boot -----------------------------------
  async function fetchJSON(path, optional = false) {
    try {
      const res = await fetch(path, { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status} for ${path}`);
      return await res.json();
    } catch (err) {
      if (optional) {
        console.warn('[radar] optional data not available:', path, err);
        return null;
      }
      throw err;
    }
  }

  async function init() {
    bindStaticEvents();
    try {
      const [latest, tracker, backtest, history] = await Promise.all([
        fetchJSON('data/latest.json'),
        fetchJSON('data/tracker.json', true),
        fetchJSON('data/backtest.json', true),
        fetchJSON('data/history/index.json', true),
      ]);
      state.latest = latest;
      state.tracker = tracker;
      state.backtest = backtest;
      state.history = history;
      const screens = latest.screens || [];
      state.screenId = screens.some((s) => s.id === 'gfs') ? 'gfs' : screens[0]?.id;
      const order = latest.universe_order || Object.keys(latest.universes || {});
      state.universe = order.includes('ALL') ? 'ALL' : order[0];
      renderAll();
    } catch (err) {
      console.error(err);
      const box = $('#loadError');
      box.hidden = false;
      box.innerHTML = `<strong>Could not load the dashboard data.</strong> ${esc(err.message)}. If you are opening <code>index.html</code> directly from disk, serve the folder over HTTP instead (for example <code>python -m http.server -d docs 8000</code>) or use the GitHub Pages URL.`;
    }
  }

  function bindStaticEvents() {
    // Screen tabs
    $('#screenTabs').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-screen]');
      if (!btn) return;
      state.screenId = btn.dataset.screen;
      state.search = '';
      $('#searchInput').value = '';
      renderScreenTabs();
      renderUniverseTabs();
      renderViewCounts();
      renderScreener();
    });
    // Universe tabs
    $('#universeTabs').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-universe]');
      if (!btn) return;
      state.universe = btn.dataset.universe;
      state.search = '';
      $('#searchInput').value = '';
      renderScreenTabs();
      renderUniverseTabs();
      renderViewCounts();
      renderScreener();
    });
    // View chips
    $('#viewChips').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-view]');
      if (!btn) return;
      state.view = btn.dataset.view;
      $$('#viewChips .chip').forEach((b) => b.classList.toggle('is-active', b.dataset.view === state.view));
      if (state.view === 'matches') state.sort = { key: 'monthly_rsi', dir: 'desc' };
      if (state.view === 'near') state.sort = { key: 'criteria_passed', dir: 'desc' };
      if (state.view === 'all') state.sort = { key: 'matched', dir: 'desc' };
      renderScreener();
    });
    // Search
    $('#searchInput').addEventListener('input', (e) => {
      state.search = e.target.value.trim().toLowerCase();
      renderScreener();
    });
    // Sortable table headings
    $('#resultsHead').addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-sort]');
      if (!btn) return;
      const key = btn.dataset.sort;
      if (state.sort.key === key) {
        state.sort.dir = state.sort.dir === 'desc' ? 'asc' : 'desc';
      } else {
        state.sort = { key, dir: key === 'symbol' ? 'asc' : 'desc' };
      }
      renderScreener();
    });
    // Tracker search
    $('#trackerSearch').addEventListener('input', (e) => {
      state.trackerSearch = e.target.value.trim().toLowerCase();
      renderTracker();
    });
  }

  // ------------------------------ global ----------------------------------
  function renderAll() {
    const { latest } = state;
    $('#asOf').textContent = shortDate(latest.as_of);
    $('#generatedAt').textContent = `Updated ${longDate(latest.generated_at)}`;
    $('#footerMeta').innerHTML = `Latest NSE session <strong>${esc(shortDate(latest.as_of))}</strong> · Data generated ${esc(longDate(latest.generated_at))}`;
    renderHeroStats();
    renderTicker();
    renderScreenCards();
    renderScreenTabs();
    renderUniverseTabs();
    renderViewCounts();
    renderScreener();
    renderTracker();
    renderBacktest();
    renderHistory();
  }

  function renderHeroStats() {
    const { latest, tracker } = state;
    const all = latest.universes.ALL?.screens || {};
    const screens = latest.screens || [];
    const gfs = screens.find((s) => s.id === 'gfs');
    const mom = screens.find((s) => s.id === 'momentum');
    const gfsCount = all.gfs?.matched_count ?? 0;
    const momCount = all.momentum?.matched_count ?? 0;
    const momRule = mom ? `Monthly > ${trimNum(mom.monthly_min)} · Weekly > ${trimNum(mom.weekly_min)}${mom.rs_min !== null && mom.rs_min !== undefined ? ' · RS > 0' : ''}` : 'Momentum screen';
    const gfsRule = gfs ? `Monthly > ${trimNum(gfs.monthly_min)} · Weekly > ${trimNum(gfs.weekly_min)} · Daily ${trimNum(gfs.daily_min)}–${trimNum(gfs.daily_max)}` : 'GFS RSI screen';
    const trackerRows = state.tracker?.rows?.length ?? 0;
    const trackerSince = trackerRows ? (state.tracker.rows.reduce((min, r) => (r.date < min ? r.date : min), state.tracker.rows[0].date)) : null;
    const scanned = all.gfs?.available ?? latest.universes.ALL?.available ?? 0;
    const universeCount = (latest.universe_order || []).filter((k) => k !== 'ALL').length;
    $('#heroStats').innerHTML = `
      <div class="stat">
        <div class="stat-label">GFS matches</div>
        <div class="stat-value teal">${fmtInt(gfsCount)}</div>
        <div class="stat-sub">${esc(gfsRule)}</div>
      </div>
      <div class="stat">
        <div class="stat-label">Momentum matches</div>
        <div class="stat-value amber">${fmtInt(momCount)}</div>
        <div class="stat-sub">${esc(momRule)}</div>
      </div>
      <div class="stat">
        <div class="stat-label">Stocks scanned</div>
        <div class="stat-value">${fmtInt(scanned)}</div>
        <div class="stat-sub">Across ${universeCount} indices · current constituents</div>
      </div>
      <div class="stat">
        <div class="stat-label">Tracker rows</div>
        <div class="stat-value">${fmtInt(trackerRows)}</div>
        <div class="stat-sub">${trackerSince ? `Cumulative GFS matches since ${esc(shortDate(trackerSince))}` : 'Cumulative GFS matches'}</div>
      </div>`;
  }

  function renderTicker() {
    const indices = state.latest.indices || {};
    const keys = Object.keys(indices);
    const strip = $('#indexStrip');
    if (!keys.length) {
      strip.innerHTML = '<div class="index-item"><span class="index-name">Index snapshot unavailable</span></div>';
      return;
    }
    strip.innerHTML = keys.map((name) => {
      const it = indices[name];
      const cls = chgClass(it.change_1d_pct);
      const arrow = cls === 'up' ? '▲' : cls === 'down' ? '▼' : '■';
      return `
        <div class="index-item">
          <span class="index-name">${esc(name)}</span>
          <div class="index-values">
            <span class="index-close">${fmtNum(it.close, 2)}</span>
            <span class="chg ${cls}">${arrow} ${fmtSigned(it.change_1d_pct, 2)}</span>
          </div>
        </div>`;
    }).join('');
  }

  function renderScreenCards() {
    const { latest } = state;
    const universeLabels = latest.universes || {};
    $('#screenCards').innerHTML = (latest.screens || []).map((s, idx) => {
      const allCount = universeLabels.ALL?.screens?.[s.id]?.matched_count ?? 0;
      const rules = s.rules?.ALL || [];
      const overrides = Object.entries(s.rs_min_overrides || {});
      let overrideHtml = '';
      if (overrides.length) {
        overrideHtml = `<div class="screen-override"><strong>Universe override:</strong> ${overrides.map(([key, val]) => `${esc(universeLabels[key]?.label || key)} — ${val === null ? 'RS filter not applied' : `RS &gt; ${esc(val)}%`}`).join('; ')}. Midcap stocks are evaluated on the three RSI rules without the relative-strength gate.</div>`;
      }
      return `
        <article class="screen-card ${s.id === 'momentum' ? 'momentum' : ''}">
          <div class="screen-card-top">
            <div>
              <div class="screen-kicker">Screen ${String(idx + 1).padStart(2, '0')} · ${esc(s.id.toUpperCase())}</div>
              <h3>${esc(s.label)}</h3>
            </div>
            <div class="screen-count">
              <strong>${fmtInt(allCount)}</strong>
              <span>matches today</span>
            </div>
          </div>
          <p class="screen-desc">${esc(s.description)}</p>
          <ul class="screen-rules">
            ${rules.map((r) => `<li>${esc(r)}</li>`).join('')}
          </ul>
          ${overrideHtml}
        </article>`;
    }).join('') || '<p class="muted">No screens configured.</p>';
  }

  // ----------------------------- screener ---------------------------------
  function activeScreen() {
    return screenMeta(state.screenId) || state.latest.screens[0];
  }

  function activeUniverse() {
    return state.latest.universes[state.universe];
  }

  function activeData() {
    return activeUniverse()?.screens?.[state.screenId] || { rows: [], matched_count: 0, near_miss_count: 0, rules: [], rs_min: null };
  }

  function countsFor(screenId, universeKey) {
    const rows = state.latest.universes?.[universeKey]?.screens?.[screenId]?.rows || [];
    return {
      matches: rows.filter((r) => r.matched).length,
      near: rows.filter((r) => r.near_miss).length,
      all: rows.length,
    };
  }

  function renderScreenTabs() {
    const html = (state.latest.screens || []).map((s) => {
      const active = s.id === state.screenId;
      const count = state.latest.universes?.[state.universe]?.screens?.[s.id]?.matched_count ?? 0;
      return `<button type="button" role="tab" aria-selected="${active}" class="${active ? 'is-active' : ''}" data-screen="${esc(s.id)}">${esc(s.short_label || s.label)} <span class="tab-count">${fmtInt(count)}</span></button>`;
    }).join('');
    $('#screenTabs').innerHTML = html;
  }

  function renderUniverseTabs() {
    const order = state.latest.universe_order || [];
    $('#universeTabs').innerHTML = order.map((key) => {
      const active = key === state.universe;
      const count = state.latest.universes?.[key]?.screens?.[state.screenId]?.matched_count ?? 0;
      return `<button type="button" role="tab" aria-selected="${active}" class="${active ? 'is-active' : ''}" data-universe="${esc(key)}">${esc(shortUniverse(key))} <span class="tab-count">${fmtInt(count)}</span></button>`;
    }).join('');
  }

  function renderViewCounts() {
    const c = countsFor(state.screenId, state.universe);
    $('#cntMatches').textContent = fmtInt(c.matches);
    $('#cntNear').textContent = fmtInt(c.near);
    $('#cntAll').textContent = fmtInt(c.all);
    $$('#viewChips .chip').forEach((b) => b.classList.toggle('is-active', b.dataset.view === state.view));
  }

  function sortValue(row, key) {
    if (key === 'symbol' || key === 'name' || key === 'industry') return String(row[key] || '').toLowerCase();
    const v = num(row[key]);
    return v === null ? null : v;
  }

  function sortRows(rows) {
    const { key, dir } = state.sort;
    const mult = dir === 'asc' ? 1 : -1;
    return rows.slice().sort((a, b) => {
      const va = sortValue(a, key);
      const vb = sortValue(b, key);
      if (va === null && vb === null) return String(a.symbol).localeCompare(String(b.symbol));
      if (va === null) return 1;
      if (vb === null) return -1;
      let cmp;
      if (typeof va === 'string') cmp = va.localeCompare(vb);
      else cmp = va - vb;
      if (cmp === 0) cmp = String(a.symbol).localeCompare(String(b.symbol));
      return cmp * mult;
    });
  }

  function passFlags(row, screen, rsMin, minBars) {
    const eligible = Boolean(row.eligible);
    const monthly = isNum(row.monthly_rsi) && Number(row.monthly_rsi) > Number(screen.monthly_min);
    const weekly = isNum(row.weekly_rsi) && Number(row.weekly_rsi) > Number(screen.weekly_min);
    const daily = isNum(row.daily_rsi) && Number(row.daily_rsi) >= Number(screen.daily_min) && Number(row.daily_rsi) <= Number(screen.daily_max);
    const rs = rsMin === null || rsMin === undefined ? null : (isNum(row.rs_3m_pct) && Number(row.rs_3m_pct) > Number(rsMin));
    const bars = num(row.monthly_closes) !== null && Number(row.monthly_closes) >= Number(minBars);
    return { eligible, monthly, weekly, daily, rs, bars };
  }

  function statusCell(row, screen, rsMin, minBars) {
    const flags = passFlags(row, screen, rsMin, minBars);
    if (row.matched) {
      const scope = rsMin === null || rsMin === undefined ? 'RS filter not applied' : 'RS > 0';
      return `<div class="badge-stack">${badge('Matched', 'matched', 'All screen rules passed')}${badge(scope, 'neutral', 'Relative-strength rule in this universe')}</div>`;
    }
    if (row.near_miss) {
      const missing = (row.failed_criteria || []).map((f) => badge(`Missed: ${failLabel(f)}`, 'near', 'This rule kept the stock out of the matches list')).join('');
      return `<div class="badge-stack">${badge('Near miss', 'near')}${missing}</div>`;
    }
    const fails = (row.failed_criteria || []).map((f) => badge(failLabel(f), f === 'History' ? 'neutral' : 'fail')).join('');
    const fallback = !fails ? badge('Not matched', 'neutral') : '';
    return `<div class="badge-stack">${fails || fallback}</div>`;
  }

  const COLUMNS = [
    { key: 'symbol', label: 'Stock', align: 'left' },
    { key: 'close', label: 'Close', align: 'num' },
    { key: 'momentum_1m_pct', label: '1M mom', align: 'num' },
    { key: 'rs_3m_pct', label: '3M RS', align: 'num' },
    { key: 'daily_rsi', label: 'Daily RSI', align: 'num' },
    { key: 'weekly_rsi', label: 'Weekly RSI', align: 'num' },
    { key: 'monthly_rsi', label: 'Monthly RSI', align: 'num' },
    { key: 'monthly_closes', label: 'Monthly bars', align: 'num' },
    { key: 'criteria_passed', label: 'Status', align: 'left' },
  ];

  function renderScreener() {
    if (!state.latest) return;
    const screen = activeScreen();
    const universe = activeUniverse();
    const sData = activeData();
    const minBars = state.latest.methodology?.min_monthly_bars ?? 15;
    const rsMin = sData.rs_min;
    const base = sData.rows || [];
    const viewRows = base.filter((r) => (state.view === 'matches' ? r.matched : state.view === 'near' ? r.near_miss : true));
    const searched = state.search
      ? viewRows.filter((r) => `${r.symbol} ${r.name} ${r.industry}`.toLowerCase().includes(state.search))
      : viewRows;
    const rows = sortRows(searched);

    // Header text and download link
    $('#screenerTitle').textContent = `${screen.short_label || screen.label} screener`;
    const subParts = [
      `<strong>${fmtInt(sData.matched_count ?? 0)}</strong> ${screen.id === 'gfs' ? 'GFS' : esc((screen.short_label || screen.label).toLowerCase())} match${(sData.matched_count ?? 0) === 1 ? '' : 'es'} in ${esc(universe.label)}`,
      `<strong>${fmtInt(sData.near_miss_count ?? 0)}</strong> near miss${(sData.near_miss_count ?? 0) === 1 ? '' : 'es'}`,
      `${fmtInt(sData.available ?? 0)} scanned`,
      `as of <strong>${esc(shortDate(state.latest.as_of))}</strong>`,
    ];
    $('#screenerSub').innerHTML = subParts.join(' · ');
    const dl = $('#dlCurrentCsv');
    dl.href = screen.id === 'gfs' ? 'data/downloads/latest_gfs_matches.csv' : 'data/downloads/latest_momentum_matches.csv';
    dl.setAttribute('download', screen.id === 'gfs' ? 'latest_gfs_matches.csv' : 'latest_momentum_matches.csv');

    // Rules strip
    const rules = sData.rules || screen.rules?.[state.universe] || [];
    let ruleHtml = `<span class="rule-pill scope">${esc(shortUniverse(state.universe))} · ${screen.id.toUpperCase()}</span>`;
    ruleHtml += rules.map((r) => `<span class="rule-pill${/relative strength/i.test(r) ? ' rs' : ''}">${esc(r)}</span>`).join('');
    if (screen.rs_min !== null && screen.rs_min !== undefined && (rsMin === null || rsMin === undefined)) {
      ruleHtml += '<span class="rule-pill rs">RS filter not applied in this universe</span>';
    }
    $('#rulesStrip').innerHTML = ruleHtml;

    // Table head
    const headCells = COLUMNS.map((c) => {
      const sorted = state.sort.key === c.key;
      const ind = sorted ? (state.sort.dir === 'asc' ? '▲' : '▼') : '↕';
      const aria = sorted ? (state.sort.dir === 'asc' ? 'ascending' : 'descending') : 'none';
      return `<th class="${c.align === 'num' ? 'num ' : ''}${sorted ? 'is-sorted' : ''}" aria-sort="${aria}"><button type="button" class="sort-btn" data-sort="${c.key}">${esc(c.label)}<span class="sort-ind">${ind}</span></button></th>`;
    }).join('');
    $('#resultsHead').innerHTML = `<tr>${headCells}</tr>`;

    const table = $('#resultsTable');
    const empty = $('#resultsEmpty');
    if (!rows.length) {
      table.hidden = true;
      empty.hidden = false;
      let title = 'No matches on this trading day';
      let text = 'That is normal — these are selective pullback screens. Try Near misses or All scanned, another universe, or the cumulative tracker below.';
      if (state.search) {
        title = 'No stocks match your search';
        text = `Nothing in the current view (${state.view === 'matches' ? 'matches' : state.view === 'near' ? 'near misses' : 'scanned stocks'}) contains “${esc(state.search)}”. Clear the search or switch view.`;
      } else if (state.view === 'matches') {
        title = `No ${screen.short_label || screen.label} matches in ${universe.label}`;
      } else if (state.view === 'near') {
        title = 'No near misses in this universe';
        text = 'Every scanned stock either passed all rules or missed more than one.';
      }
      empty.innerHTML = `<strong>${title}</strong>${text}`;
    } else {
      table.hidden = false;
      empty.hidden = true;
      $('#resultsBody').innerHTML = rows.map((row) => {
        const flags = passFlags(row, screen, rsMin, minBars);
        const closeCls = chgClass(row.change_1d_pct);
        return `<tr class="${row.matched ? 'row-matched' : ''}">
          <td>
            <div class="stock-cell">
              <span class="stock-symbol">${esc(row.symbol)}</span>
              <span class="stock-name" title="${esc(row.name)}">${esc(row.name)}</span>
              ${row.industry ? `<span class="stock-industry" title="${esc(row.industry)}">${esc(row.industry)}</span>` : ''}
            </div>
          </td>
          <td class="num">
            <span class="big-num">${fmtNum(row.close, 2)}</span>
            <span class="sub-num ${closeCls}">${fmtSigned(row.change_1d_pct, 2)} 1D</span>
          </td>
          <td class="num"><span class="mono ${chgClass(row.momentum_1m_pct)}">${fmtSigned(row.momentum_1m_pct, 2)}</span></td>
          <td class="num"><span class="mono ${chgClass(row.rs_3m_pct)}">${fmtSigned(row.rs_3m_pct, 2)}</span></td>
          <td class="num">${rsiPill(row.daily_rsi, flags.daily, flags.eligible)}</td>
          <td class="num">${rsiPill(row.weekly_rsi, flags.weekly, flags.eligible)}</td>
          <td class="num">${rsiPill(row.monthly_rsi, flags.monthly, flags.eligible)}</td>
          <td class="num"><span class="mono ${flags.bars ? '' : 'down'}">${fmtInt(row.monthly_closes)}</span><span class="sub-num muted">≥ ${fmtInt(minBars)}</span></td>
          <td>${statusCell(row, screen, rsMin, minBars)}</td>
        </tr>`;
      }).join('');
    }

    const viewLabel = state.view === 'matches' ? 'match' : state.view === 'near' ? 'near miss' : 'scanned stock';
    const shownLabel = `${fmtInt(rows.length)} of ${fmtInt(viewRows.length)} ${viewLabel}${viewRows.length === 1 ? '' : state.view === 'all' ? 's' : 'es'}`;
    $('#resultsMeta').innerHTML = `Showing <strong>${shownLabel}</strong> in ${esc(universe.label)}${state.search ? ` · filtered by “${esc(state.search)}”` : ''}`;
  }

  // ------------------------------ tracker ---------------------------------
  function stockCell(row) {
    return `<div class="stock-cell">
      <span class="stock-symbol">${esc(row.symbol)}</span>
      <span class="stock-name" title="${esc(row.name)}">${esc(row.name)}</span>
      ${row.industry ? `<span class="stock-industry" title="${esc(row.industry)}">${esc(row.industry)}</span>` : ''}
    </div>`;
  }

  function renderTracker() {
    const data = state.tracker;
    const body = $('#trackerBody');
    const table = $('#trackerTable');
    const empty = $('#trackerEmpty');
    if (!data || !(data.rows || []).length) {
      table.hidden = true;
      empty.hidden = false;
      empty.innerHTML = '<strong>No GFS matches recorded yet</strong>The cumulative tracker will fill as trading days pass. Check back after the next close.';
      $('#trackerMeta').textContent = '0 cumulative rows';
      return;
    }
    const q = state.trackerSearch;
    const all = data.rows.slice().sort((a, b) => String(b.date).localeCompare(String(a.date)) || (Number(b.monthly_rsi) || 0) - (Number(a.monthly_rsi) || 0) || String(a.symbol).localeCompare(String(b.symbol)));
    const filtered = q ? all.filter((r) => `${r.date} ${r.symbol} ${r.name} ${r.industry} ${r.matched_in} ${r.criteria}`.toLowerCase().includes(q)) : all;
    const limit = 250;
    const rows = filtered.slice(0, limit);
    if (!rows.length) {
      table.hidden = true;
      empty.hidden = false;
      empty.innerHTML = `<strong>No tracker rows match “${esc(q)}”</strong>Try a symbol, company name, industry or a date such as 2026-12-24.`;
      $('#trackerMeta').innerHTML = `0 of ${fmtInt(all.length)} tracker rows matched the filter`;
      return;
    }
    table.hidden = false;
    empty.hidden = true;
    body.innerHTML = rows.map((r) => `
      <tr>
        <td><span class="tracker-date" title="${esc(r.source)}">${esc(shortDate(r.date))}</span></td>
        <td>${stockCell(r)}</td>
        <td class="num"><span class="mono">${fmtNum(r.close, 2)}</span></td>
        <td class="num"><span class="rsi-pill neutral">${fmtNum(r.daily_rsi, 2)}</span></td>
        <td class="num"><span class="rsi-pill neutral">${fmtNum(r.weekly_rsi, 2)}</span></td>
        <td class="num"><span class="rsi-pill pass">${fmtNum(r.monthly_rsi, 2)}</span></td>
        <td class="num"><span class="mono ${chgClass(r.momentum_1m_pct)}">${fmtSigned(r.momentum_1m_pct, 2)}</span></td>
        <td><span class="criteria-text">${esc(r.criteria)}</span></td>
        <td><span class="u-tag">${esc(r.matched_in || '—')}</span></td>
      </tr>`).join('');
    const shown = rows.length < filtered.length ? `Showing latest ${fmtInt(rows.length)} of ${fmtInt(filtered.length)}${q ? ' filtered' : ''} rows` : `${fmtInt(rows.length)}${q ? ` of ${fmtInt(all.length)}` : ''} cumulative row${rows.length === 1 ? '' : 's'}`;
    $('#trackerMeta').innerHTML = `<strong>${shown}</strong> · unique by trading date + symbol · reconstructed from real NSE closes`;
  }

  // ------------------------------ backtest --------------------------------
  function metricCard(label, value, cls, sub) {
    return `<div class="metric">
      <div class="metric-label">${esc(label)}</div>
      <div class="metric-value ${cls || ''}">${value}</div>
      <div class="metric-sub">${sub || ''}</div>
    </div>`;
  }

  function exitBadge(reason) {
    const map = {
      time_exit: ['Time exit', 'info'],
      stop_loss: ['Stop loss', 'fail'],
      stop_gap: ['Gap stop', 'fail'],
    };
    const [label, cls] = map[reason] || [String(reason || 'Exit').replace(/_/g, ' '), 'neutral'];
    return badge(label, cls);
  }

  function renderBacktest() {
    const bt = state.backtest;
    const paramsBox = $('#backtestParams');
    const body = $('#backtestBody');
    if (!bt || !bt.available) {
      paramsBox.innerHTML = '';
      body.innerHTML = `<div class="loading-card"><strong>Backtest not available yet.</strong><br>${esc(bt?.reason || 'Run the pipeline with the backtest enabled to populate this section.')}</div>`;
      return;
    }
    const p = bt.params || {};
    const m = bt.metrics || {};
    const bm = bt.benchmark_metrics || {};
    const ts = bt.trade_stats || {};
    const curve = bt.equity_curve || [];
    const trades = bt.trades || [];
    const openPositions = bt.open_positions || [];

    paramsBox.innerHTML = [
      `${p.hold_days}-session hold`,
      p.use_stop_loss ? `${p.stop_lookback_days}-day swing-low stop` : 'No stop loss',
      `Max ${p.max_positions} positions`,
      `${p.cost_bps} bps / side`,
    ].map((t) => `<span class="rule-pill">${esc(t)}</span>`).join('');

    const totalCls = (num(m.total_return_pct) ?? 0) >= 0 ? 'positive' : 'negative';
    const benchCls = (num(bm.total_return_pct) ?? 0) >= 0 ? 'positive' : 'negative';
    const metricsHtml = [
      metricCard('Total return', fmtSigned(m.total_return_pct, 2), totalCls, `Nifty 50: <strong class="${benchCls}">${fmtSigned(bm.total_return_pct, 2)}</strong> over the same window`),
      metricCard('CAGR', fmtSigned(m.cagr_pct, 2), (num(m.cagr_pct) ?? 0) >= 0 ? 'positive' : 'negative', `${esc(shortDate(m.start_date))} → ${esc(shortDate(m.end_date))} · ${fmtInt(m.trading_days)} sessions`),
      metricCard('Max drawdown', fmtSigned(m.max_drawdown_pct, 2), 'negative', `Nifty 50: <strong>${fmtSigned(bm.max_drawdown_pct, 2)}</strong> · peak-to-trough`),
      metricCard('Sharpe ratio', fmtNum(m.sharpe, 2), 'teal', `Volatility ${fmtNum(m.volatility_pct, 2)}% · Sortino ${fmtNum(m.sortino, 2)}`),
      metricCard('Win rate', fmtNum(ts.win_rate_pct, 2) + '%', '', `${fmtInt(ts.closed_trades)} closed trades · open: ${fmtInt(ts.open_positions)}`),
      metricCard('Profit factor', fmtNum(ts.profit_factor, 2), '', `Avg win <strong class="up">${fmtSigned(ts.avg_win_pct, 2)}</strong> · avg loss <strong class="down">${fmtSigned(ts.avg_loss_pct, 2)}</strong>`),
      metricCard('Avg holding', fmtNum(ts.avg_holding_days, 1) + ' d', '', `Avg positions ${fmtNum(ts.average_positions, 2)} · exposure ${fmtNum(ts.average_exposure_pct, 1)}%`),
      metricCard('Final equity', fmtCr(m.end_equity, 2), 'teal', `From ${fmtCr(p.initial_capital, 2)} · benchmark ${fmtCr(bm.end_equity, 2)}`),
    ].join('');

    const maxAbs = Math.max(Math.abs(num(m.total_return_pct) || 0), Math.abs(num(bm.total_return_pct) || 0), 1);
    const bar = (value) => Math.max(4, Math.min(100, (Math.abs(num(value) || 0) / maxAbs) * 100));
    const compareHtml = `
      <div class="compare-strip">
        <div class="compare-card">
          <div class="compare-head"><span>${esc(p.screen_label || 'Strategy')} · ${esc(shortUniverse(p.universe))}</span><strong class="${totalCls}">${fmtSigned(m.total_return_pct, 2)}</strong></div>
          <div class="compare-bar"><span class="${(num(m.total_return_pct) ?? 0) < 0 ? 'negative' : ''}" style="width:${bar(m.total_return_pct).toFixed(1)}%"></span></div>
        </div>
        <div class="compare-card bench">
          <div class="compare-head"><span>Nifty 50 benchmark</span><strong class="${benchCls}">${fmtSigned(bm.total_return_pct, 2)}</strong></div>
          <div class="compare-bar"><span style="width:${bar(bm.total_return_pct).toFixed(1)}%"></span></div>
        </div>
      </div>`;

    // Trades table shell + controls, rendered by renderTrades()
    const tradesPanel = `
      <div class="panel">
        <div class="panel-head">
          <div><h3>Closed trades</h3><small id="tradesMeta"></small></div>
          <div class="chips" id="tradeChips" role="group" aria-label="Filter trades">
            <button type="button" class="chip is-active" data-trade-filter="all">All</button>
            <button type="button" class="chip" data-trade-filter="win">Wins</button>
            <button type="button" class="chip" data-trade-filter="loss">Losses</button>
            <button type="button" class="chip" data-trade-filter="stop">Stops</button>
            <button type="button" class="chip" data-trade-filter="time">Time exits</button>
          </div>
        </div>
        <div class="table-scroll">
          <table class="data-table compact" id="tradesTable">
            <thead>
              <tr>
                <th>Entry date</th>
                <th>Stock</th>
                <th class="num">Signal → entry</th>
                <th class="num">Exit</th>
                <th class="num">Return</th>
                <th class="num">P&amp;L</th>
                <th class="num">Days</th>
                <th>Exit reason</th>
              </tr>
            </thead>
            <tbody id="tradesBody"></tbody>
          </table>
        </div>
        <div class="empty-state" id="tradesEmpty" hidden></div>
        <div class="trades-foot">
          <span class="muted">Equal-fraction sizing at entry · costs charged on entry and exit · sorted by latest entry.</span>
          <button type="button" class="btn small ghost" id="toggleTrades" hidden></button>
        </div>
      </div>`;

    const paramRows = [
      ['Screen', p.screen_label || p.screen],
      ['Universe', shortUniverse(p.universe)],
      ['Backtest window', `${shortDate(p.start_date)} → ${shortDate(p.end_date)}`],
      ['Entry', 'Next session open after signal close'],
      ['Exit', p.use_stop_loss ? `Close after ${p.hold_days} sessions, or stop at prior ${p.stop_lookback_days}-session low` : `Close after ${p.hold_days} sessions`],
      ['Sizing', `Equity / ${p.max_positions} per position`],
      ['Ranking', String(p.rank_by || '').replace(/_/g, ' ')],
      ['Costs', `${p.cost_bps} bps per side`],
      ['Initial capital', fmtCr(p.initial_capital, 2)],
    ].map(([k, v]) => `<div class="param-row"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join('');

    const setupPanel = `
      <div class="panel notes-card">
        <h3>Simulation setup</h3>
        ${paramRows}
        <h3 style="margin-top:16px">Read the caveats</h3>
        <ul class="notes-list">${(bt.notes || []).map((n) => `<li>${esc(n)}</li>`).join('')}</ul>
      </div>`;

    const openHtml = openPositions.length ? `
      <div class="panel open-pos">
        <div class="panel-head"><div><h3>Open positions marked to market</h3><small>Held at the end of the backtest window — not counted as closed trades</small></div></div>
        <div class="table-scroll">
          <table class="data-table compact">
            <thead><tr><th>Entry date</th><th>Stock</th><th class="num">Entry</th><th class="num">Last close</th><th class="num">Unrealized return</th><th class="num">Stop</th></tr></thead>
            <tbody>${openPositions.map((o) => `<tr>
              <td><span class="tracker-date">${esc(shortDate(o.entry_date))}</span></td>
              <td>${stockCell(o)}</td>
              <td class="num mono">${fmtNum(o.entry_price, 2)}</td>
              <td class="num mono">${fmtNum(o.last_price, 2)}</td>
              <td class="num mono ${chgClass(o.unrealized_return_pct)}">${fmtSigned(o.unrealized_return_pct, 2)}</td>
              <td class="num mono">${fmtNum(o.stop_price, 2)}</td>
            </tr>`).join('')}</tbody>
          </table>
        </div>
      </div>` : '';

    body.innerHTML = `
      ${metricsHtml}
      ${compareHtml}
      <div class="chart-card">
        <div class="chart-head">
          <div>
            <div class="chart-title">Growth of ${fmtCr(p.initial_capital, 2)} — strategy vs Nifty 50</div>
            <div class="chart-sub">Daily close-to-close equity · hover or drag across the chart to inspect any session</div>
          </div>
          <div class="chart-legend">
            <span class="legend-item"><span class="legend-swatch"></span>${esc(p.screen_label || 'Strategy')}</span>
            <span class="legend-item"><span class="legend-swatch bench"></span>Nifty 50</span>
          </div>
        </div>
        <div class="chart-wrap" id="equityChart">${buildEquityChart(curve, m, p)}</div>
        <div class="dd-wrap">
          <div class="dd-title"><span>Strategy drawdown from peak</span><span>Max drawdown ${fmtSigned(m.max_drawdown_pct, 2)}</span></div>
          <div class="chart-wrap" id="drawdownChart">${buildDrawdownChart(curve, m)}</div>
        </div>
      </div>
      <div class="bt-grid">
        ${tradesPanel}
        ${setupPanel}
      </div>
      ${openHtml}`;

    // Store chart geometry for hover and bind events.
    state.chartGeom = buildChartGeometry(curve);
    bindChartHover();
    bindBacktestEvents();
    renderTrades();
  }

  function niceRange(values) {
    let lo = Math.min(...values);
    let hi = Math.max(...values);
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) { lo = 0; hi = 1; }
    if (lo === hi) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.06;
    return [lo - pad, hi + pad];
  }

  function buildChartGeometry(curve) {
    if (!curve.length) return null;
    const W = 920, H = 300, left = 68, right = 16, top = 16, bottom = 34;
    const plotW = W - left - right, plotH = H - top - bottom;
    const vals = [];
    curve.forEach((d) => { if (isNum(d.strategy)) vals.push(Number(d.strategy)); if (isNum(d.benchmark)) vals.push(Number(d.benchmark)); });
    const [yMin, yMax] = niceRange(vals.length ? vals : [0, 1]);
    const n = curve.length;
    const x = (i) => left + (n <= 1 ? plotW / 2 : (i / (n - 1)) * plotW);
    const y = (v) => top + (1 - (Number(v) - yMin) / (yMax - yMin)) * plotH;
    return { W, H, left, right, top, bottom, plotW, plotH, yMin, yMax, n, x, y };
  }

  function linePath(curve, geom, key) {
    let started = false;
    let d = '';
    curve.forEach((pt, i) => {
      if (!isNum(pt[key])) return;
      d += `${started ? 'L' : 'M'}${geom.x(i).toFixed(2)} ${geom.y(pt[key]).toFixed(2)} `;
      started = true;
    });
    return d.trim();
  }

  function buildEquityChart(curve, m, p) {
    if (!curve.length) return '<div class="empty-state">No equity curve available.</div>';
    const g = buildChartGeometry(curve);
    const id = 'eqGrad';
    const ticks = 4;
    let grid = '';
    for (let t = 0; t <= ticks; t += 1) {
      const val = g.yMin + ((g.yMax - g.yMin) * t) / ticks;
      const yy = g.y(val);
      grid += `<line x1="${g.left}" y1="${yy.toFixed(2)}" x2="${g.W - g.right}" y2="${yy.toFixed(2)}" stroke="rgba(148,197,184,0.12)" stroke-width="1"/>`;
      grid += `<text x="${g.left - 10}" y="${(yy + 4).toFixed(2)}" text-anchor="end" fill="#7f9a91" font-size="11" font-family="ui-monospace,Menlo,Consolas,monospace">${fmtCr(val, 2)}</text>`;
    }
    // X labels: 6 evenly spaced ticks
    const xTickIdx = [];
    const labelCount = Math.min(6, curve.length);
    for (let k = 0; k < labelCount; k += 1) {
      const idx = labelCount === 1 ? 0 : Math.round((k * (curve.length - 1)) / (labelCount - 1));
      if (!xTickIdx.includes(idx)) xTickIdx.push(idx);
    }
    const xLabels = xTickIdx.map((idx) => `<text x="${g.x(idx).toFixed(2)}" y="${g.H - 10}" text-anchor="${idx === 0 ? 'start' : idx === curve.length - 1 ? 'end' : 'middle'}" fill="#7f9a91" font-size="11">${esc(monthTick(curve[idx].date))}</text>`).join('');
    const stratPath = linePath(curve, g, 'strategy');
    const benchPath = linePath(curve, g, 'benchmark');
    const baseY = (g.top + g.plotH).toFixed(2);
    const areaPath = `${stratPath} L${g.x(curve.length - 1).toFixed(2)} ${baseY} L${g.x(0).toFixed(2)} ${baseY} Z`;
    const last = curve[curve.length - 1];
    const lastDot = isNum(last.strategy) ? `<circle cx="${g.x(curve.length - 1).toFixed(2)}" cy="${g.y(last.strategy).toFixed(2)}" r="4" fill="#5eead4" stroke="#07110f" stroke-width="2"/>` : '';
    return `<svg viewBox="0 0 ${g.W} ${g.H}" role="img" aria-label="Equity curve of the GFS strategy versus the Nifty 50 benchmark">
      <defs>
        <linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#2dd4bf" stop-opacity="0.26"/>
          <stop offset="100%" stop-color="#2dd4bf" stop-opacity="0"/>
        </linearGradient>
      </defs>
      ${grid}
      <path d="${areaPath}" fill="url(#${id})"/>
      <path d="${benchPath}" fill="none" stroke="#94a3b8" stroke-width="1.8" stroke-dasharray="5 4" stroke-linejoin="round" opacity="0.92"/>
      <path d="${stratPath}" fill="none" stroke="#2dd4bf" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round"/>
      ${lastDot}
      ${xLabels}
      <line id="chartCross" x1="0" y1="${g.top}" x2="0" y2="${g.top + g.plotH}" stroke="rgba(232,243,239,0.35)" stroke-width="1" stroke-dasharray="3 3" visibility="hidden"/>
      <circle id="chartDotBench" r="4" fill="#94a3b8" stroke="#07110f" stroke-width="2" visibility="hidden"/>
      <circle id="chartDotStrat" r="4.5" fill="#5eead4" stroke="#07110f" stroke-width="2" visibility="hidden"/>
      <rect id="chartHover" x="${g.left}" y="${g.top}" width="${g.plotW}" height="${g.plotH}" fill="transparent" style="cursor:crosshair"/>
    </svg>`;
  }

  function buildDrawdownChart(curve, m) {
    if (!curve.length) return '';
    const W = 920, H = 92, left = 68, right = 16, top = 8, bottom = 18;
    const plotW = W - left - right, plotH = H - top - bottom;
    let peak = -Infinity;
    const dd = curve.map((pt) => {
      const v = Number(pt.strategy);
      if (!Number.isFinite(v)) return 0;
      peak = Math.max(peak, v);
      return peak > 0 ? (v / peak - 1) * 100 : 0;
    });
    let ddMin = Math.min(...dd, 0);
    if (ddMin === 0) ddMin = -1;
    ddMin *= 1.08;
    const n = curve.length;
    const x = (i) => left + (n <= 1 ? plotW / 2 : (i / (n - 1)) * plotW);
    const y = (v) => top + (v / ddMin) * plotH;
    let d = '';
    dd.forEach((v, i) => { d += `${i === 0 ? 'M' : 'L'}${x(i).toFixed(2)} ${y(v).toFixed(2)} `; });
    const area = `${d} L${x(n - 1).toFixed(2)} ${top} L${x(0).toFixed(2)} ${top} Z`;
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Strategy drawdown from peak, maximum ${fmtSigned(m.max_drawdown_pct, 2)}">
      <line x1="${left}" y1="${top}" x2="${W - right}" y2="${top}" stroke="rgba(148,197,184,0.16)" stroke-width="1"/>
      <line x1="${left}" y1="${y(ddMin).toFixed(2)}" x2="${W - right}" y2="${y(ddMin).toFixed(2)}" stroke="rgba(148,197,184,0.08)" stroke-width="1"/>
      <text x="${left - 10}" y="${top + 4}" text-anchor="end" fill="#7f9a91" font-size="10.5" font-family="ui-monospace,Menlo,Consolas,monospace">0%</text>
      <text x="${left - 10}" y="${(y(ddMin) + 4).toFixed(2)}" text-anchor="end" fill="#7f9a91" font-size="10.5" font-family="ui-monospace,Menlo,Consolas,monospace">${fmtSigned(ddMin, 1)}</text>
      <path d="${area.trim()}" fill="rgba(251,113,133,0.16)"/>
      <path d="${d.trim()}" fill="none" stroke="rgba(251,113,133,0.85)" stroke-width="1.5" stroke-linejoin="round"/>
    </svg>`;
  }

  function bindChartHover() {
    const g = state.chartGeom;
    const wrap = $('#equityChart');
    if (!g || !wrap) return;
    const svg = wrap.querySelector('svg');
    const tooltip = $('#chartTooltip');
    if (!svg) return;
    const cross = svg.querySelector('#chartCross');
    const dotS = svg.querySelector('#chartDotStrat');
    const dotB = svg.querySelector('#chartDotBench');
    const curve = (state.backtest?.equity_curve || []);

    const move = (evt) => {
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return;
      const clientX = evt.touches ? evt.touches[0].clientX : evt.clientX;
      const clientY = evt.touches ? evt.touches[0].clientY : evt.clientY;
      const px = ((clientX - rect.left) / rect.width) * g.W;
      const clamped = Math.max(g.left, Math.min(g.W - g.right, px));
      const idx = Math.max(0, Math.min(g.n - 1, Math.round(((clamped - g.left) / g.plotW) * (g.n - 1))));
      const pt = curve[idx];
      if (!pt) return;
      const xx = g.x(idx);
      cross.setAttribute('x1', xx.toFixed(2));
      cross.setAttribute('x2', xx.toFixed(2));
      cross.setAttribute('visibility', 'visible');
      if (isNum(pt.strategy)) {
        dotS.setAttribute('cx', xx.toFixed(2));
        dotS.setAttribute('cy', g.y(pt.strategy).toFixed(2));
        dotS.setAttribute('visibility', 'visible');
      } else dotS.setAttribute('visibility', 'hidden');
      if (isNum(pt.benchmark)) {
        dotB.setAttribute('cx', xx.toFixed(2));
        dotB.setAttribute('cy', g.y(pt.benchmark).toFixed(2));
        dotB.setAttribute('visibility', 'visible');
      } else dotB.setAttribute('visibility', 'hidden');
      tooltip.hidden = false;
      tooltip.innerHTML = `<strong>${esc(shortDate(pt.date))}</strong>
        <div class="tt-row"><span>Strategy</span><span class="tt-val">${fmtCr(pt.strategy, 3)}</span></div>
        <div class="tt-row"><span>Nifty 50</span><span class="tt-val">${fmtCr(pt.benchmark, 3)}</span></div>`;
      const tipW = tooltip.offsetWidth || 190;
      const tipH = tooltip.offsetHeight || 86;
      let left = clientX + 16;
      let topY = clientY - tipH - 12;
      if (left + tipW > window.innerWidth - 8) left = clientX - tipW - 16;
      if (topY < 8) topY = clientY + 16;
      tooltip.style.left = `${Math.max(8, left)}px`;
      tooltip.style.top = `${Math.max(8, topY)}px`;
    };
    const leave = () => {
      tooltip.hidden = true;
      cross.setAttribute('visibility', 'hidden');
      dotS.setAttribute('visibility', 'hidden');
      dotB.setAttribute('visibility', 'hidden');
    };
    svg.addEventListener('pointermove', move);
    svg.addEventListener('pointerdown', move);
    svg.addEventListener('pointerleave', leave);
    svg.addEventListener('pointercancel', leave);
  }

  function filterTrades(trades) {
    const f = state.tradeFilter;
    return trades.filter((t) => {
      const ret = num(t.return_pct) ?? 0;
      if (f === 'win') return ret > 0;
      if (f === 'loss') return ret < 0;
      if (f === 'stop') return String(t.exit_reason || '').startsWith('stop');
      if (f === 'time') return t.exit_reason === 'time_exit';
      return true;
    }).sort((a, b) => String(b.entry_date).localeCompare(String(a.entry_date)) || String(a.symbol).localeCompare(String(b.symbol)));
  }

  function bindBacktestEvents() {
    const chips = $('#tradeChips');
    if (chips) {
      chips.addEventListener('click', (e) => {
        const btn = e.target.closest('button[data-trade-filter]');
        if (!btn) return;
        state.tradeFilter = btn.dataset.tradeFilter;
        state.showAllTrades = false;
        $$('#tradeChips .chip').forEach((b) => b.classList.toggle('is-active', b.dataset.tradeFilter === state.tradeFilter));
        renderTrades();
      });
    }
    const toggle = $('#toggleTrades');
    if (toggle) {
      toggle.addEventListener('click', () => {
        state.showAllTrades = !state.showAllTrades;
        renderTrades();
      });
    }
  }

  function renderTrades() {
    const bt = state.backtest;
    if (!bt) return;
    const allTrades = bt.trades || [];
    const filtered = filterTrades(allTrades);
    const limit = 25;
    const rows = state.showAllTrades ? filtered : filtered.slice(0, limit);
    const body = $('#tradesBody');
    const table = $('#tradesTable');
    const empty = $('#tradesEmpty');
    const toggle = $('#toggleTrades');
    if (!body) return;
    if (!rows.length) {
      table.hidden = true;
      empty.hidden = false;
      empty.innerHTML = `<strong>No trades in this filter</strong>${allTrades.length ? 'Try another filter or All.' : 'The screen produced no entries in this backtest window.'}`;
      $('#tradesMeta').textContent = `0 of ${fmtInt(filtered.length)} trades`;
      if (toggle) toggle.hidden = true;
      return;
    }
    table.hidden = false;
    empty.hidden = true;
    body.innerHTML = rows.map((t) => {
      const retCls = chgClass(t.return_pct);
      const pnlCls = chgClass(t.pnl);
      return `<tr>
        <td><span class="tracker-date">${esc(shortDate(t.entry_date))}</span></td>
        <td>${stockCell(t)}</td>
        <td class="num">
          <span class="big-num">${fmtNum(t.entry_price, 2)}</span>
          <span class="sub-num muted">signal ${esc(shortDate(t.signal_date))}</span>
        </td>
        <td class="num">
          <span class="big-num">${fmtNum(t.exit_price, 2)}</span>
          <span class="sub-num muted">${esc(shortDate(t.exit_date))}</span>
        </td>
        <td class="num"><span class="mono ${retCls}">${fmtSigned(t.return_pct, 2)}</span></td>
        <td class="num"><span class="mono ${pnlCls}">${fmtSignedInr(t.pnl, 0)}</span></td>
        <td class="num mono">${fmtInt(t.holding_days)}</td>
        <td>${exitBadge(t.exit_reason)}</td>
      </tr>`;
    }).join('');
    $('#tradesMeta').textContent = `${fmtInt(rows.length)} of ${fmtInt(filtered.length)}${filtered.length !== allTrades.length ? ` (filtered from ${fmtInt(allTrades.length)} total)` : ''} trades · latest entry first`;
    if (toggle) {
      toggle.hidden = filtered.length <= limit;
      toggle.textContent = state.showAllTrades ? `Show latest ${limit}` : `Show all ${fmtInt(filtered.length)}`;
    }
  }

  // ------------------------------- history --------------------------------
  function renderHistory() {
    const dates = state.history?.dates || [];
    const body = $('#historyBody');
    const table = $('#historyTable');
    const empty = $('#historyEmpty');
    if (!dates.length) {
      table.hidden = true;
      empty.hidden = false;
      return;
    }
    table.hidden = false;
    empty.hidden = true;
    body.innerHTML = dates.map((d) => {
      const gfs = (d.gfs_symbols || []).map((s) => `<span class="sym-chip">${esc(s)}</span>`).join('');
      const more = d.gfs_count > (d.gfs_symbols || []).length ? `<span class="sym-chip">+${fmtInt(d.gfs_count - (d.gfs_symbols || []).length)} more</span>` : '';
      const files = d.files || {};
      const links = [
        files.json ? `<a class="file-link" href="data/${esc(files.json)}" target="_blank" rel="noopener">JSON</a>` : '',
        files.gfs_csv ? `<a class="file-link" href="data/${esc(files.gfs_csv)}" download>GFS CSV</a>` : '',
        files.momentum_csv ? `<a class="file-link" href="data/${esc(files.momentum_csv)}" download>Momentum CSV</a>` : '',
      ].join('');
      return `<tr>
        <td><span class="tracker-date">${esc(shortDate(d.date))}</span></td>
        <td class="num"><span class="rsi-pill ${d.gfs_count ? 'pass' : 'neutral'}">${fmtInt(d.gfs_count)}</span></td>
        <td class="num"><span class="rsi-pill ${d.momentum_count ? 'pass' : 'neutral'}">${fmtInt(d.momentum_count)}</span></td>
        <td><div class="sym-chips">${gfs || '<span class="muted">None</span>'}${more}</div></td>
        <td><div class="file-links">${links}</div></td>
      </tr>`;
    }).join('');
  }

  document.addEventListener('DOMContentLoaded', init);
})();
