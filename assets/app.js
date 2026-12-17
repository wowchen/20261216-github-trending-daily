/* 热榜日报 · front-end. Vanilla JS, no dependencies, all dynamic text is escaped. */
(function () {
  'use strict';

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));
  const numberFormat = new Intl.NumberFormat('zh-CN');

  const SOURCE_META = {
    'github-trending-direct': { short: '当日直采', label: 'GitHub Trending 当日直采', cls: 'direct' },
    'awesome-trending-repos': { short: '历史归档', label: 'awesome-trending-repos 历史归档', cls: 'archive' },
  };

  const LANGUAGE_COLORS = {
    TypeScript: '#3178c6', JavaScript: '#e8c547', Python: '#3572a5', Go: '#00add8', Rust: '#dea584',
    Java: '#b07219', 'C++': '#f34b7d', C: '#6f7b7a', 'C#': '#178600', Shell: '#89e051', HTML: '#e34c26',
    CSS: '#563d7c', Ruby: '#e05050', PHP: '#7a86b8', Swift: '#f05138', Kotlin: '#a97bff', Dart: '#00b4ab',
    Scala: '#c22d40', Elixir: '#6e4a7e', Haskell: '#5e5086', Lua: '#51a0cf', Zig: '#ec915c', Vue: '#41b883',
    Svelte: '#ff5c35', Astro: '#ff7a3d', 'Jupyter Notebook': '#da5b0b', MDX: '#1b1f24', Nix: '#7e9ad4',
    Dockerfile: '#2f8dc4', 'Objective-C': '#438eff', Perl: '#3a6ea5', R: '#276dc3', Julia: '#a270ba',
    MATLAB: '#e16737', 'Emacs Lisp': '#c065db', Makefile: '#6d8086', PowerShell: '#5391c8', 'Vim Script': '#199f4b',
    Solidity: '#aa6746', Assembly: '#6e7b7c', 'Jupyter': '#da5b0b',
  };

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatNumber(value) {
    const n = Number(value);
    return Number.isFinite(n) ? numberFormat.format(n) : '—';
  }

  function formatSigned(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '—';
    if (n > 0) return '+' + numberFormat.format(n);
    return numberFormat.format(n);
  }

  function formatCompact(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '—';
    if (n >= 100000000) return (n / 100000000).toFixed(1).replace(/\.0$/, '') + ' 亿';
    if (n >= 10000) return (n / 10000).toFixed(1).replace(/\.0$/, '') + ' 万';
    return numberFormat.format(n);
  }

  function parseDay(value) {
    const parts = String(value || '').split('-').map(Number);
    if (parts.length !== 3 || parts.some((n) => !Number.isFinite(n))) return null;
    return new Date(parts[0], parts[1] - 1, parts[2]);
  }

  function formatDateCN(value, withWeekday) {
    const d = parseDay(value);
    if (!d) return value || '—';
    const base = `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
    if (!withWeekday) return base;
    return base + ' · ' + ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'][d.getDay()];
  }

  function formatShort(value) {
    const d = parseDay(value);
    return d ? `${d.getMonth() + 1}月${d.getDate()}日` : value || '—';
  }

  function formatDateTime(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso || '—';
    const parts = {};
    new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(d).forEach((part) => { parts[part.type] = part.value; });
    return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}`;
  }

  function langColor(name) {
    if (!name) return '#8b968f';
    if (LANGUAGE_COLORS[name]) return LANGUAGE_COLORS[name];
    let hash = 0;
    for (let i = 0; i < name.length; i += 1) hash = (hash * 31 + name.charCodeAt(i)) % 360;
    return `hsl(${hash}, 48%, 52%)`;
  }

  function sourceMeta(source) {
    return SOURCE_META[source] || { short: '未知来源', label: '未知来源', cls: 'archive' };
  }

  function sourceBadge(source) {
    const meta = sourceMeta(source);
    return `<span class="source-badge source-${meta.cls}">${esc(meta.label)}</span>`;
  }

  function langPill(language, small) {
    const name = language || '未标注';
    return `<span class="lang-pill${small ? ' small' : ''}"><i style="--lang-color:${langColor(language)}" aria-hidden="true"></i>${esc(name)}</span>`;
  }

  function repoLink(key, owner, name) {
    return `repo.html?repo=${encodeURIComponent(key || `${owner}/${name}`.toLowerCase())}`;
  }

  function repoNameSpan(owner, name) {
    return `<span class="owner">${esc(owner)}/</span><strong>${esc(name)}</strong>`;
  }

  function setText(selector, text) {
    const el = typeof selector === 'string' ? $(selector) : selector;
    if (el) el.textContent = text;
  }

  function setTextAll(selector, text) {
    $$(selector).forEach((el) => { el.textContent = text; });
  }

  /* ---------------------------------------------------------- introductions */

  function introZh(intros, key) {
    const entry = intros && key ? intros[key] : null;
    if (typeof entry === "string") return entry.trim();
    return entry && typeof entry.zh === "string" ? entry.zh.trim() : "";
  }

  function originalIntro(en) {
    return `<span class="intro-original-label">英文原简介</span>${esc(en)}`;
  }

  function renderTrendIntro(repo, intros) {
    const zh = introZh(intros, repo.key);
    const en = repo.description || "";
    if (zh) {
      return `<p class="trend-desc trend-desc-zh">${esc(zh)}</p>` + (en ? `<p class="trend-desc trend-desc-en" lang="en">${originalIntro(en)}</p>` : "");
    }
    if (en) return `<p class="trend-desc" lang="en">${esc(en)}</p>`;
    return '<p class="trend-desc no-desc">这个项目暂时没有填写简介。</p>';
  }

  async function fetchJSON(path) {
    const response = await fetch(path, { cache: 'no-cache' });
    if (!response.ok) throw new Error(`${path} · HTTP ${response.status}`);
    return response.json();
  }

  function niceStep(raw) {
    if (!(raw > 0)) return 1;
    const exponent = Math.pow(10, Math.floor(Math.log10(raw)));
    const fraction = raw / exponent;
    const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10;
    return nice * exponent;
  }

  function emptyState(title, text, actionLabel, actionAttr) {
    return `<div class="empty-state"><strong>${esc(title)}</strong>${esc(text || '')}${actionLabel ? `<br><button class="btn btn-soft btn-small" type="button" ${actionAttr || ''}>${esc(actionLabel)}</button>` : ''}</div>`;
  }

  /* -------------------------------------------------------------- theme */

  function initTheme() {
    const root = document.documentElement;
    const button = $('.theme-toggle');
    const meta = $('meta[name="theme-color"]');
    const sync = () => {
      const dark = root.dataset.theme === 'dark';
      if (meta) meta.setAttribute('content', dark ? '#0c1410' : '#f5f1e8');
      if (button) {
        const label = dark ? '切换到浅色主题' : '切换到深色主题';
        button.setAttribute('aria-label', label);
        button.setAttribute('title', label);
      }
    };
    sync();
    if (button) {
      button.addEventListener('click', () => {
        root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
        try { localStorage.setItem('trending-daily-theme', root.dataset.theme); } catch (error) { /* private mode */ }
        sync();
      });
    }
  }

  /* ------------------------------------------------------ shared renderers */

  function renderTrendRows(repos, options) {
    const opts = options || {};
    return repos.map((repo) => {
      const rank = (opts.hotRanks && opts.hotRanks.get(repo.key)) || repo.order;
      const rankClass = rank <= 3 ? ` rank-${rank}` : '';
      const isNew = opts.newKeys && opts.newKeys.has(repo.key);
      const desc = renderTrendIntro(repo, opts.intros);
      const growthClass = repo.starsToday > 0 ? '' : ' zero';
      return `<article class="trend-card${rankClass}">
        <div class="trend-rank" aria-label="热度第 ${rank} 位">${String(rank).padStart(2, '0')}</div>
        <div class="trend-main">
          <div class="trend-title-row">
            <a class="repo-link" href="${repoLink(repo.key, repo.owner, repo.name)}">${repoNameSpan(repo.owner, repo.name)}</a>
            ${langPill(repo.language, true)}
            ${isNew ? '<span class="badge badge-new">今日新上榜</span>' : ''}
          </div>
          ${desc}
          <div class="trend-meta">
            <span><svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path d="m12 3 2.6 5.4 5.9.9-4.3 4.2 1 5.9L12 16.6 6.8 19.4l1-5.9L3.5 9.3l5.9-.9L12 3Z" fill="currentColor"/></svg>总 Star <strong>${formatNumber(repo.stars)}</strong></span>
            <span><svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><circle cx="6" cy="5" r="2.2" fill="none" stroke="currentColor" stroke-width="1.9"/><circle cx="18" cy="6" r="2.2" fill="none" stroke="currentColor" stroke-width="1.9"/><circle cx="12" cy="19" r="2.2" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M7.5 6.7 10.6 17M16.7 7.2l-3.8 9.9M8.1 5.2l7.7.6" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>Fork <strong>${formatNumber(repo.forks)}</strong></span>
            <span>榜单来源顺位 <strong>#${formatNumber(repo.order)}</strong></span>
          </div>
        </div>
        <div class="trend-growth${growthClass}">
          <span class="growth-value">${formatSigned(repo.starsToday)}</span>
          <span class="growth-label">今日新增 Star</span>
        </div>
      </article>`;
    }).join('');
  }

  function setupDailyList(config) {
    const repos = config.repos;
    const search = $('#daily-search');
    const langSelect = $('#daily-lang');
    const sortSelect = $('#daily-sort');
    const list = $('#daily-list');
    const count = $('#daily-count');
    if (!list || !search || !langSelect || !sortSelect) return;
    const byToday = repos.slice().sort((a, b) => b.starsToday - a.starsToday || b.stars - a.stars || a.order - b.order || a.key.localeCompare(b.key));
    const hotRanks = new Map(byToday.map((repo, index) => [repo.key, index + 1]));
    const languageCounts = new Map();
    repos.forEach((repo) => {
      const name = repo.language || '未标注';
      languageCounts.set(name, (languageCounts.get(name) || 0) + 1);
    });
    langSelect.innerHTML = '<option value="all">全部语言</option>' + Array.from(languageCounts.entries())
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .map(([name, n]) => `<option value="${esc(name)}">${esc(name)}（${n}）</option>`).join('');
    const state = { query: '', lang: 'all', sort: config.initialSort || 'today' };
    sortSelect.value = state.sort;

    const compare = {
      today: (a, b) => b.starsToday - a.starsToday || b.stars - a.stars,
      stars: (a, b) => b.stars - a.stars || b.starsToday - a.starsToday,
      forks: (a, b) => b.forks - a.forks || b.stars - a.stars,
      order: (a, b) => a.order - b.order,
    };

    function render() {
      const query = state.query.trim().toLowerCase();
      const filtered = repos.filter((repo) => {
        if (state.lang !== 'all' && (repo.language || '未标注') !== state.lang) return false;
        if (!query) return true;
        return `${repo.owner}/${repo.name} ${repo.description || ''} ${introZh(config.intros, repo.key)} ${repo.language || ''}`.toLowerCase().includes(query);
      }).sort((a, b) => (compare[state.sort] || compare.today)(a, b) || a.key.localeCompare(b.key));
      const filteredNow = query || state.lang !== 'all';
      if (count) count.textContent = filteredNow ? `筛选出 ${filtered.length} 个项目 · 当日共 ${repos.length} 个` : `共 ${repos.length} 个上榜项目 · 按热度排序`;
      if (!filtered.length) {
        list.innerHTML = emptyState('没有匹配的项目', '换一个关键词，或放宽语言筛选再看看。', '清除筛选条件', 'data-reset-daily');
        return;
      }
      list.innerHTML = renderTrendRows(filtered, { hotRanks, newKeys: config.newKeys, intros: config.intros });
    }

    search.addEventListener('input', () => { state.query = search.value; render(); });
    langSelect.addEventListener('change', () => { state.lang = langSelect.value; render(); });
    sortSelect.addEventListener('change', () => { state.sort = sortSelect.value; render(); });
    list.addEventListener('click', (event) => {
      if (!event.target.closest('[data-reset-daily]')) return;
      search.value = '';
      langSelect.value = 'all';
      sortSelect.value = config.initialSort || 'today';
      state.query = '';
      state.lang = 'all';
      state.sort = config.initialSort || 'today';
      render();
    });
    render();
  }

  function renderLanguageDonut(wrap, legend, repos) {
    if (!wrap || !legend) return;
    const counts = new Map();
    repos.forEach((repo) => {
      const name = repo.language || '未标注';
      counts.set(name, (counts.get(name) || 0) + 1);
    });
    const sorted = Array.from(counts.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    let slices = sorted;
    if (sorted.length > 8) {
      slices = sorted.slice(0, 7);
      slices.push(['其他', sorted.slice(7).reduce((sum, item) => sum + item[1], 0)]);
    }
    const total = repos.length || 1;
    const radius = 68;
    const circumference = 2 * Math.PI * radius;
    let offset = 0;
    const circles = slices.map(([name, value]) => {
      const fraction = value / total;
      const segment = fraction * circumference;
      const dash = slices.length === 1 ? circumference : Math.max(segment - 2.2, 0.8);
      const color = name === '其他' ? '#9b8b7a' : langColor(name === '未标注' ? null : name);
      const circle = `<circle cx="100" cy="100" r="${radius}" fill="none" stroke="${color}" stroke-width="23" stroke-dasharray="${dash.toFixed(2)} ${(circumference - dash).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 100 100)" stroke-linecap="round"><title>${esc(name)} · ${value} 个（${(fraction * 100).toFixed(1)}%）</title></circle>`;
      offset += segment;
      return circle;
    }).join('');
    wrap.innerHTML = `<svg viewBox="0 0 200 200" role="img" aria-label="${esc(repos.length + ' 个上榜项目的语言分布')}">${circles}</svg><div class="donut-center" aria-hidden="true"><strong>${repos.length}</strong><span>个项目</span></div>`;
    legend.innerHTML = slices.map(([name, value]) => {
      const color = name === '其他' ? '#9b8b7a' : langColor(name === '未标注' ? null : name);
      const pct = Math.round((value / total) * 100);
      return `<div class="legend-item"><span class="legend-dot" style="--legend-color:${color}" aria-hidden="true"></span><span class="legend-name">${esc(name)}</span><span class="legend-count">${value}</span><span class="legend-pct">${pct}%</span></div>`;
    }).join('');
  }

  function renderTrendChart(container, inputDates) {
    if (!container) return;
    const dates = (inputDates || []).slice(-30);
    if (!dates.length) {
      container.innerHTML = '<div class="empty-state">暂无趋势数据</div>';
      return;
    }
    const W = 760, H = 274, padL = 56, padR = 14, padT = 18, padB = 40;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const values = dates.map((day) => day.starsTodayTotal || 0);
    const maxValue = Math.max(1, ...values);
    const top = niceStep(maxValue);
    const tickCount = 4;
    const ticks = Array.from({ length: tickCount + 1 }, (_, index) => (top / tickCount) * index);
    const yFor = (value) => padT + plotH - (value / top) * plotH;
    const slot = plotW / dates.length;
    const barW = Math.max(3, Math.min(28, slot * 0.68));
    const grid = ticks.map((value) => {
      const y = yFor(value);
      return `<line class="svg-grid" x1="${padL}" y1="${y.toFixed(2)}" x2="${W - padR}" y2="${y.toFixed(2)}"/><text class="svg-axis-text" x="${padL - 10}" y="${(y + 3.5).toFixed(2)}" text-anchor="end">${formatCompact(Math.round(value))}</text>`;
    }).join('');
    const bars = dates.map((day, index) => {
      const value = values[index];
      const x = padL + slot * index + (slot - barW) / 2;
      const y = yFor(value);
      const height = Math.max(1.5, padT + plotH - y);
      return `<g class="bar-group"><rect class="bar-rect${index === dates.length - 1 ? ' bar-latest' : ''}" x="${x.toFixed(2)}" y="${y.toFixed(2)}" width="${barW.toFixed(2)}" height="${height.toFixed(2)}" rx="${Math.min(4.5, barW / 2.4).toFixed(2)}"><title>${formatDateCN(day.date)} · 当日新增 Star 合计 ${formatNumber(value)} · ${day.count} 个项目</title></rect></g>`;
    }).join('');
    const labelIndexes = new Set();
    if (dates.length <= 6) {
      dates.forEach((_, index) => labelIndexes.add(index));
    } else {
      [0, 0.25, 0.5, 0.75, 1].forEach((ratio) => labelIndexes.add(Math.round((dates.length - 1) * ratio)));
    }
    const xLabels = Array.from(labelIndexes).sort((a, b) => a - b).map((index) => {
      const d = parseDay(dates[index].date);
      const x = padL + slot * index + slot / 2;
      return `<text class="svg-axis-text" x="${x.toFixed(2)}" y="${H - 14}" text-anchor="middle">${d.getMonth() + 1}/${d.getDate()}</text>`;
    }).join('');
    const total = values.reduce((sum, value) => sum + value, 0);
    const peak = Math.max(...values);
    container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="近 ${dates.length} 天每日新增 Star 合计柱状图，峰值 ${formatNumber(peak)}">
      <defs><linearGradient id="barGradient" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity="0.92"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0.38"/></linearGradient></defs>
      ${grid}${bars}${xLabels}
    </svg>`;
    const note = $('.trend-panel .chart-footnote');
    if (note) note.textContent = `近 ${dates.length} 天（${formatShort(dates[0].date)}—${formatShort(dates[dates.length - 1].date)}）榜单新增合计 ${formatNumber(total)} Star，单日峰值 ${formatNumber(peak)}。柱子只反映当天上榜项目的短期热度，不等同于全部历史工程的 Star 净增量。`;
  }

  /* --------------------------------------------------------------- home */

  function renderChangePreview(container, changes, date) {
    if (!container) return;
    const created = changes.newProjects.slice().sort((a, b) => b.starsToday - a.starsToday || a.key.localeCompare(b.key)).slice(0, 4);
    const updated = changes.updatedProjects.slice().sort((a, b) => b.deltaSincePrevious - a.deltaSincePrevious || b.starsToday - a.starsToday).slice(0, 4);
    const newHtml = created.length ? `<ul class="mini-change-list">${created.map((item) => `<li><a class="mini-repo" href="${repoLink(item.key, item.owner, item.name)}">${esc(item.owner)}/${esc(item.name)}</a><span class="mini-delta">${item.starsToday > 0 ? '+' + formatNumber(item.starsToday) : '新'} <span class="mini-today">今日</span></span></li>`).join('')}</ul>` : '<p class="empty-inline">今天没有首次登榜的全新工程。</p>';
    const updHtml = updated.length ? `<ul class="mini-change-list">${updated.map((item) => `<li><a class="mini-repo" href="${repoLink(item.key, item.owner, item.name)}">${esc(item.owner)}/${esc(item.name)}</a><span class="mini-delta${item.deltaSincePrevious < 0 ? ' negative' : ''}">${formatSigned(item.deltaSincePrevious)}</span></li>`).join('')}</ul>` : '<p class="empty-inline">这一天没有可比较的历史上榜项目。</p>';
    container.innerHTML = `<div class="mini-change-group"><p class="mini-change-title"><span><i></i>首次上榜</span><span>${changes.summary.newProjects} 个</span></p>${newHtml}</div><div class="mini-change-group updated"><p class="mini-change-title"><span><i></i>再次上榜并更新</span><span>${changes.summary.updatedProjects} 个</span></p>${updHtml}</div>`;
    const sub = $('#changes-preview-sub');
    if (sub) sub.textContent = `对比 ${formatShort(changes.comparedWith || '空白起点')}：新增 ${changes.summary.newProjects} 个、更新 ${changes.summary.updatedProjects} 个工程`;
    ['#changes-link', '#latest-changes-link'].forEach((selector) => {
      const link = $(selector);
      if (link) link.setAttribute('href', `day.html?date=${encodeURIComponent(date)}#changes`);
    });
  }

  function setupProjectsTable() {
    const search = $('#projects-search');
    const langSelect = $('#projects-lang');
    const sortSelect = $('#projects-sort');
    const body = $('#projects-body');
    const more = $('#projects-more');
    const count = $('#projects-count');
    const section = $('#all-projects');
    if (!search || !langSelect || !sortSelect || !body || !more || !count) return;
    const PAGE = 24;
    const sorters = {
      starsLatest: function (a, b) { return b.starsLatest - a.starsLatest || b.appearances - a.appearances; },
      appearances: function (a, b) { return b.appearances - a.appearances || b.starsLatest - a.starsLatest; },
      lastSeen: function (a, b) { return (b.lastSeen || '').localeCompare(a.lastSeen || '') || b.starsLatest - a.starsLatest; },
      delta: function (a, b) { return (b.deltaSincePrevious == null ? -Infinity : b.deltaSincePrevious) - (a.deltaSincePrevious == null ? -Infinity : a.deltaSincePrevious) || b.starsLatest - a.starsLatest; },
      bestStarsToday: function (a, b) { return b.bestStarsToday - a.bestStarsToday || b.starsLatest - a.starsLatest; },
      key: function (a, b) { return a.key.localeCompare(b.key); },
    };
    const state = {
      query: '', lang: 'all', sort: 'starsLatest', shown: PAGE,
      total: 0, index: null, text: null, projects: null, pageRows: null,
      ready: false, fullReady: false, basePromise: null, fullPromise: null,
    };

    function toProject(row) {
      if (Array.isArray(row)) {
        return { key: row[0], owner: row[0].split('/')[0], name: row[0].split('/').slice(1).join('/'), language: row[1] || '', starsLatest: row[2], appearances: row[3], firstSeen: row[4], lastSeen: row[5], deltaSincePrevious: row[6], zh: row[7] || '', en: row[8] || '' };
      }
      return {
        key: row.key, owner: row.owner, name: row.name, language: row.language || '',
        starsLatest: row.starsLatest, appearances: row.appearances, firstSeen: row.firstSeen, lastSeen: row.lastSeen,
        deltaSincePrevious: row.deltaSincePrevious, zh: row.zh || '', en: row.en || '',
      };
    }

    function populateLanguages(index) {
      const counts = new Map();
      (index.rows || []).forEach(function (row) {
        const name = row[1] || '未标注';
        counts.set(name, (counts.get(name) || 0) + 1);
      });
      langSelect.innerHTML = '<option value="all">全部语言</option>' + Array.from(counts.entries())
        .sort(function (a, b) { return b[1] - a[1] || a[0].localeCompare(b[0]); })
        .map(function (entry) { return '<option value="' + esc(entry[0]) + '">' + esc(entry[0]) + '（' + entry[1] + '）</option>'; }).join('');
      langSelect.value = state.lang;
    }

    function renderRow(project) {
      const delta = project.deltaSincePrevious;
      const deltaClass = delta == null || delta === 0 ? 'delta-none' : delta > 0 ? 'delta-pos' : 'delta-neg';
      const deltaTitle = delta == null ? '这是该项目的首次观测，没有历史增量' : ('相比 ' + project.lastSeen + ' 的观测');
      const zh = project.zh || '';
      const en = project.en || '';
      const description = en || '暂无简介';
      let descHtml;
      if (zh) {
        descHtml = '<span class="table-desc table-desc-zh" title="' + esc(zh) + '">' + esc(zh) + '</span>' + (en ? '<span class="table-desc table-desc-en" lang="en" title="' + esc(en) + '">' + originalIntro(en) + '</span>' : '');
      } else {
        descHtml = '<span class="table-desc" title="' + esc(description) + '">' + esc(description) + '</span>';
      }
      const owner = project.owner || project.key.split('/')[0];
      const name = project.name || project.key.split('/').slice(1).join('/');
      return [
        '<tr>',
        '<td><a class="table-repo" href="' + repoLink(project.key, owner, name) + '" title="' + esc(owner + '/' + name) + '"><span class="owner">' + esc(owner) + '/</span>' + esc(name) + '</a>' + descHtml + '</td>',
        '<td>' + langPill(project.language, true) + '</td>',
        '<td class="num"><span class="num-strong">' + formatNumber(project.starsLatest) + '</span></td>',
        '<td class="num"><span class="count-pill">' + project.appearances + ' 次</span></td>',
        '<td class="date-cell">' + formatShort(project.firstSeen) + '</td>',
        '<td class="date-cell">' + formatShort(project.lastSeen) + '</td>',
        '<td class="num ' + deltaClass + '" title="' + esc(deltaTitle) + '">' + (delta == null ? '—' : formatSigned(delta)) + '</td>',
        '</tr>',
      ].join('');
    }

    function renderRows(rows, filteredCount, filteredNow) {
      if (!rows.length) {
        body.innerHTML = '<tr><td colspan="7">' + emptyState('没有匹配的工程', '试试更短的关键词，或把语言筛选改回“全部语言”。') + '</td></tr>';
      } else {
        body.innerHTML = rows.map(renderRow).join('');
      }
      if (filteredNow) {
        count.textContent = '筛选出 ' + filteredCount + ' 个工程 · 共 ' + state.total + ' 个，已显示 ' + rows.length + ' 个';
      } else {
        count.textContent = '共 ' + state.total + ' 个独立工程 · 已显示 ' + rows.length + ' 个';
      }
      const remaining = Math.max(0, filteredCount - rows.length);
      if (state.fullReady) {
        if (remaining > 0 && !(filteredNow && rows.length === 0)) {
          more.hidden = false;
          more.textContent = '显示更多工程（还有 ' + remaining + ' 个）';
        } else {
          more.hidden = true;
        }
      } else {
        more.hidden = state.total <= rows.length;
        if (!more.hidden) more.textContent = '加载更多工程（共 ' + state.total + ' 个）';
      }
    }

    function render() {
      if (!state.ready) return;
      if (!state.fullReady) {
        if (state.query.trim() || state.lang !== 'all' || state.sort !== 'starsLatest') {
          ensureFull().then(render, function () {});
          return;
        }
        renderRows(state.pageRows, state.total, false);
        return;
      }
      const query = state.query.trim().toLowerCase();
      const filtered = state.projects.filter(function (project) {
        if (state.lang !== 'all' && (project.language || '未标注') !== state.lang) return false;
        if (!query) return true;
        return (project.key + ' ' + (project.en || '') + ' ' + (project.zh || '') + ' ' + (project.language || '')).toLowerCase().indexOf(query) !== -1;
      }).sort(function (a, b) {
        return (sorters[state.sort] || sorters.starsLatest)(a, b) || a.key.localeCompare(b.key);
      });
      const visible = filtered.slice(0, state.shown);
      const filteredNow = Boolean(query || state.lang !== 'all');
      renderRows(visible, filtered.length, filteredNow);
    }

    function showError(error) {
      body.innerHTML = '<tr><td colspan="7">' + emptyState('工程索引加载失败', '请检查网络后刷新页面。', '重新加载', 'data-retry-projects') + '</td></tr>';
      count.textContent = '工程索引加载失败';
      more.hidden = true;
      if (window.console && console.error) console.error('[热榜日报]', error);
    }

    function ensureBase() {
      if (state.ready) return Promise.resolve();
      if (state.basePromise) return state.basePromise;
      state.basePromise = Promise.all([
        fetchJSON('data/views/projects/page-001.json'),
        fetchJSON('data/views/projects-index.json'),
      ]).then(function (results) {
        state.index = results[1];
        state.total = state.index.total;
        state.pageRows = (results[0].rows || []).map(toProject);
        populateLanguages(state.index);
        state.ready = true;
        render();
        return true;
      }).catch(function (error) {
        state.basePromise = null;
        showError(error);
        throw error;
      });
      return state.basePromise;
    }

    function ensureFull() {
      if (state.fullReady) return Promise.resolve();
      if (state.fullPromise) return state.fullPromise;
      state.fullPromise = ensureBase().then(function () {
        return fetchJSON('data/views/projects-text.json');
      }).then(function (textDoc) {
        state.text = textDoc.projects || {};
        state.projects = (state.index.rows || []).map(function (row) {
          const key = row[0];
          const text = state.text[key] || ['', ''];
          return {
            key: key, owner: key.split('/')[0], name: key.split('/').slice(1).join('/'),
            language: row[1] || '', starsLatest: row[2], appearances: row[3],
            firstSeen: row[4], lastSeen: row[5], deltaSincePrevious: row[6],
            zh: text[0] || '', en: text[1] || '',
          };
        });
        state.fullReady = true;
        return true;
      });
      return state.fullPromise;
    }

    let searchTimer = null;
    search.addEventListener('input', function () {
      state.query = search.value;
      state.shown = PAGE;
      if (state.fullReady) { render(); return; }
      if (!state.query.trim()) { render(); return; }
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () { ensureFull().then(render, showError); }, 120);
    });
    langSelect.addEventListener('change', function () {
      state.lang = langSelect.value; state.shown = PAGE;
      if (state.fullReady) render(); else ensureFull().then(render, showError);
    });
    sortSelect.addEventListener('change', function () {
      state.sort = sortSelect.value; state.shown = PAGE;
      if (state.fullReady) render(); else ensureFull().then(render, showError);
    });
    more.addEventListener('click', function () {
      state.shown += PAGE;
      if (state.fullReady) render(); else ensureFull().then(render, showError);
    });
    body.addEventListener('click', function (event) {
      if (!event.target.closest('[data-retry-projects]')) return;
      state.basePromise = null;
      ensureBase().catch(function () {});
    });

    function activate() { ensureBase().catch(function () {}); }
    if ('IntersectionObserver' in window && section) {
      const observer = new IntersectionObserver(function (entries) {
        if (entries.some(function (entry) { return entry.isIntersecting; })) {
          observer.disconnect();
          activate();
        }
      }, { rootMargin: '300px 0px' });
      observer.observe(section);
    } else {
      activate();
    }
  }

  async function initHome() {
    const view = await fetchJSON('data/views/home.json');
    const meta = view.meta || {};
    const day = view.day;
    const changes = view.changes;
    const intros = view.intros || {};
    const latestDate = day.date || meta.lastDate;
    const repos = day.repos || [];
    const top = repos.slice().sort(function (a, b) { return b.starsToday - a.starsToday || b.stars - a.stars || a.key.localeCompare(b.key); })[0];
    const totalToday = repos.reduce(function (sum, repo) { return sum + repo.starsToday; }, 0);
    const newKeys = new Set((changes.newProjects || []).map(function (item) { return item.key; }));
    const languageCount = new Set(repos.map(function (repo) { return repo.language || '未标注'; })).size;

    setTextAll('[data-hero-date]', formatDateCN(latestDate));
    setTextAll('[data-hero-date-short]', formatShort(latestDate));
    setTextAll('[data-hero-range]', (meta.firstDate || '') + ' 至今 · ' + (meta.totalDays || 0) + ' 天');
    setTextAll('[data-site-last-date]', formatDateCN(latestDate));
    document.title = formatShort(latestDate) + '热榜 · 热榜日报';
    const badgeSlot = $('#today-source-badge');
    if (badgeSlot) badgeSlot.innerHTML = sourceBadge(day.source);

    if (top) {
      const spotlight = $('#spotlight-repo');
      if (spotlight) spotlight.innerHTML = '<span class="spot-owner">' + esc(top.owner) + '/</span><span class="spot-name">' + esc(top.name) + '</span>';
      if (spotlight) spotlight.setAttribute('href', repoLink(top.key, top.owner, top.name));
      const topZh = introZh(intros, top.key);
      const topEn = top.description || '';
      const spotlightEn = $('#spotlight-desc-en');
      setText('#spotlight-desc', topZh || topEn || '这个项目暂时没有填写简介。');
      if (spotlightEn) {
        spotlightEn.hidden = !(topZh && topEn);
        spotlightEn.innerHTML = topZh && topEn ? originalIntro(topEn) : '';
      }
      setText('#spotlight-growth', formatSigned(top.starsToday));
      setText('#spotlight-stars', '总 Star ' + formatNumber(top.stars));
      setText('#spotlight-lang', top.language || '语言未标注');
    }
    setText('#stat-count', formatNumber(repos.length));
    setText('#stat-today-stars', formatNumber(totalToday));
    setText('#stat-new-projects', changes.summary.newProjects + ' 个');
    setText('#stat-total-projects', formatNumber(meta.totalProjects));
    setText('#stat-total-projects-sub', (meta.totalObservations || 0) + ' 条上榜观测 · 覆盖 ' + (meta.totalDays || 0) + ' 天');

    setupDailyList({ repos: repos, newKeys: newKeys, intros: intros });
    renderLanguageDonut($('#language-donut'), $('#language-legend'), repos);
    setText('#insight-updated', changes.summary.updatedProjects + ' 个');
    setText('#insight-langs', languageCount + ' 种');
    setText('#insight-avg', '+' + formatNumber(Math.round(totalToday / Math.max(1, repos.length))));
    setText('#insight-net', formatSigned(changes.summary.updatedNetDelta));
    renderTrendChart($('#trend-chart'), (view.trend || []).map(function (item) {
      return { date: item[0], starsTodayTotal: item[1], count: item[2] };
    }));
    renderChangePreview($('#changes-preview'), changes, latestDate);
    setupProjectsTable();
  }

  /* ---------------------------------------------------------------- day */

  function setupArchiveTabs() {
    const tabs = $$('[data-archive-tab]');
    const panels = $$('[data-archive-panel]');
    function apply(tab, updateHash) {
      const target = tab === 'changes' ? 'changes' : 'list';
      tabs.forEach(function (btn) {
        const active = btn.dataset.archiveTab === target;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      panels.forEach(function (panel) { panel.hidden = panel.dataset.archivePanel !== target; });
      if (updateHash) {
        try {
          const base = location.pathname + location.search;
          history.replaceState(null, '', base + (target === 'changes' ? '#changes' : ''));
        } catch (error) { /* file mode */ }
      }
    }
    tabs.forEach(function (btn) {
      btn.addEventListener('click', function () { apply(btn.dataset.archiveTab, true); });
    });
    window.addEventListener('hashchange', function () { apply(location.hash === '#changes' ? 'changes' : 'list', false); });
    apply(location.hash === '#changes' ? 'changes' : 'list', false);
  }

  function renderChangesPanel(changes, day, date, intros) {
    const summary = changes.summary;
    setText('#changes-lead', changes.comparedWith
      ? '把 ' + formatDateCN(changes.comparedWith) + ' 的整合总表翻到 ' + formatDateCN(date) + ' 这一页：今天 ' + summary.todayOnList + ' 个项目上榜，其中 ' + summary.newProjects + ' 个是历史首次出现，' + summary.updatedProjects + ' 个是再次上榜并更新；其余 ' + summary.unchangedProjects + ' 个既有项目今天没上榜，继续保留各自最近一次观测值。'
      : '这是目前最早的一条整合记录，没有上一版可以比较。当天上榜的 ' + summary.newProjects + ' 个工程全部被记为首次上榜，后续每一天都会和前一天对齐比较。');
    const badges = $('#changes-badges');
    if (badges) badges.innerHTML = sourceBadge(day.source) + '<span class="badge badge-neutral">对比基准：' + (changes.comparedWith ? esc(formatDateCN(changes.comparedWith)) : '空白起点') + '</span><span class="badge badge-neutral">总表工程数 ' + summary.trackedAfter + '</span>';
    setText('#changes-new-count', summary.newProjects + ' 个');
    setText('#changes-updated-count', summary.updatedProjects + ' 个');
    const netEl = $('#changes-net-delta');
    if (netEl) {
      netEl.textContent = formatSigned(summary.updatedNetDelta);
      netEl.className = 'mini-stat-value ' + (summary.updatedNetDelta > 0 ? 'positive' : summary.updatedNetDelta < 0 ? 'negative' : '');
    }
    setText('#changes-unchanged', formatNumber(summary.unchangedProjects));
    setText('#new-count-badge', (changes.newProjects || []).length + ' 个');
    setText('#updated-count-badge', (changes.updatedProjects || []).length + ' 个');
    setText('#new-desc', changes.comparedWith ? '在 ' + formatDateCN(changes.comparedWith) + ' 及更早的历史记录中从未出现过。' : '这是目前最早的收录日期，所以当天所有上榜项目都是新发现。');
    const newList = $('#new-list');
    if (newList) {
      if (!changes.newProjects.length) {
        newList.innerHTML = '<div class="empty-state"><strong>今天没有全新的工程</strong>当天上榜的每一个项目，都曾在更早的榜单里留下过记录。这通常说明热榜更多是老朋友重新回到聚光灯下。</div>';
      } else {
        newList.innerHTML = changes.newProjects.map(function (item) {
          const zh = introZh(intros, item.key);
          const en = item.description || '';
          const zhHtml = zh ? '<p class="change-card-desc change-card-desc-zh">' + esc(zh) + '</p>' : '';
          const enHtml = en ? '<p class="change-card-desc change-card-desc-en' + (zh ? '' : ' no-desc') + '" lang="en">' + (zh ? originalIntro(en) : esc(en)) + '</p>' : '';
          const desc = zhHtml + (enHtml || (zh ? '' : '<p class="change-card-desc no-desc">这个项目暂时没有填写简介。</p>'));
          return [
            '<article class="change-card">',
            '<div class="change-card-top"><a class="repo-link" href="' + repoLink(item.key, item.owner, item.name) + '">' + repoNameSpan(item.owner, item.name) + '</a>' + langPill(item.language, true) + '</div>',
            desc,
            '<div class="change-card-stats">',
            '<div><span>最近观测 Star</span><strong>' + formatNumber(item.starsLatest) + '</strong></div>',
            '<div><span>当日新增 Star</span><strong class="gain">' + (item.starsToday > 0 ? '+' + formatNumber(item.starsToday) : '0') + '</strong></div>',
            '<div><span>来源顺位</span><strong>#' + item.order + '</strong></div>',
            '<div><span>首次上榜</span><strong>' + formatShort(date) + '</strong></div>',
            '</div></article>',
          ].join('');
        }).join('');
      }
    }
    const updatedList = $('#updated-list');
    if (updatedList) {
      if (!changes.updatedProjects.length) {
        updatedList.innerHTML = '<div class="empty-state"><strong>暂无“再次上榜”的项目</strong>' + (changes.comparedWith ? '这一天的上榜项目都是首次出现，没有可以和历史比较的旧项目。' : '这是第一份观测记录，下一次更新后这里就会出现老项目相对上次观测的 Star 变化。') + '</div>';
      } else {
        updatedList.innerHTML = changes.updatedProjects.map(function (item) {
          const zh = introZh(intros, item.key);
          const en = item.description || '';
          const zhHtml = zh ? '<p class="updated-desc updated-desc-zh">' + esc(zh) + '</p>' : '';
          const enHtml = en ? '<p class="updated-desc updated-desc-en' + (zh ? '' : ' no-desc') + '" lang="en">' + (zh ? originalIntro(en) : esc(en)) + '</p>' : '';
          const desc = zhHtml + (enHtml || (zh ? '' : '<p class="updated-desc no-desc">这个项目暂时没有填写简介。</p>'));
          return [
            '<article class="updated-card"><div class="updated-main">',
            '<div class="updated-title-row"><a class="repo-link" href="' + repoLink(item.key, item.owner, item.name) + '">' + repoNameSpan(item.owner, item.name) + '</a>' + langPill(item.language, true) + '<span class="today-chip">今日新增 ' + formatSigned(item.starsToday) + '</span></div>',
            desc,
            '</div>',
            '<div class="updated-path">',
            '<div class="path-node"><span>上次观测 · ' + formatShort(item.starsPreviousDate) + '</span><strong>' + formatNumber(item.starsAtPrevious) + ' Star</strong></div>',
            '<span class="path-arrow" aria-hidden="true">→</span>',
            '<div class="path-node latest"><span>本次观测 · ' + formatShort(date) + '</span><strong>' + formatNumber(item.starsLatest) + ' Star</strong></div>',
            '</div>',
            '<div class="updated-delta"><strong class="' + (item.deltaSincePrevious < 0 ? 'negative' : '') + '">' + formatSigned(item.deltaSincePrevious) + '</strong><small>' + (item.elapsedDays > 1 ? '相隔 ' + item.elapsedDays + ' 天，跨期变化' : '相对上次观测') + ' · 第 ' + item.appearances + ' 次上榜</small></div>',
            '</article>',
          ].join('');
        }).join('');
      }
    }
  }

  async function initDay() {
    const params = new URLSearchParams(location.search);
    const requested = params.get('date');
    let view;
    try {
      view = await fetchJSON(requested ? 'data/views/day/' + encodeURIComponent(requested) + '.json' : 'data/views/day/latest.json');
    } catch (error) {
      if (requested && error && /HTTP 404/.test(error.message || '')) {
        throw new Error('没有找到 ' + requested + ' 的收录记录。可能链接里的日期有误，或这一天尚未采集。');
      }
      throw error;
    }
    const date = view.date;
    const dates = view.dates || [];
    const day = view.day;
    const changes = view.changes;
    const intros = view.intros || {};
    $('#page-loading').hidden = true;
    $('#day-content').hidden = false;
    const showingChanges = location.hash === '#changes';
    if (!requested) {
      try { history.replaceState(null, '', '?date=' + encodeURIComponent(date) + (showingChanges ? '#changes' : '')); } catch (error) { /* file mode */ }
    }
    const repos = day.repos;
    const meta = sourceMeta(day.source);
    const languages = new Set(repos.map(function (repo) { return repo.language || '未标注'; }));
    const totalToday = repos.reduce(function (sum, repo) { return sum + repo.starsToday; }, 0);
    const totalStars = repos.reduce(function (sum, repo) { return sum + repo.stars; }, 0);
    const index = dates.indexOf(date);
    const hashSuffix = showingChanges ? '#changes' : '';
    setText('#crumb-date', formatDateCN(date));
    setText('#day-title', formatDateCN(date, true));
    document.title = formatDateCN(date) + '热榜与增量 · 热榜日报';
    setText('#day-lead', day.source === 'github-trending-direct'
      ? '这是采集当天从 GitHub Trending 实时页面直接保存的榜单快照，共 ' + repos.length + ' 个上榜项目。日文件一经写入即冻结，后续运行不会覆盖。'
      : '这是从 awesome-trending-repos 归档补齐的历史榜单快照，共 ' + repos.length + ' 个上榜项目。它按日期保存为不可变事实，供长期统计使用。');
    $('#day-badges').innerHTML = sourceBadge(day.source) + '<span class="badge badge-neutral">' + repos.length + ' 个上榜项目</span><span class="badge badge-neutral">' + languages.size + ' 种语言</span>';
    const prev = index > 0 ? dates[index - 1] : null;
    const next = index < dates.length - 1 ? dates[index + 1] : null;
    const prevLink = $('#day-prev');
    const nextLink = $('#day-next');
    if (prevLink) {
      prevLink.href = prev ? 'day.html?date=' + prev + hashSuffix : '#';
      prevLink.setAttribute('aria-disabled', prev ? 'false' : 'true');
    }
    if (nextLink) {
      nextLink.href = next ? 'day.html?date=' + next + hashSuffix : '#';
      nextLink.setAttribute('aria-disabled', next ? 'false' : 'true');
    }
    const select = $('#day-select');
    if (select) {
      select.innerHTML = dates.slice().reverse().map(function (d) { return '<option value="' + d + '"' + (d === date ? ' selected' : '') + '>' + formatDateCN(d) + '</option>'; }).join('');
      select.addEventListener('change', function () {
        location.href = 'day.html?date=' + encodeURIComponent(select.value) + (location.hash === '#changes' ? '#changes' : '');
      });
    }
    setText('#day-position', '第 ' + (index + 1) + ' 天 / 共 ' + dates.length + ' 天');
    setText('#day-stat-count', formatNumber(repos.length));
    setText('#day-stat-today', formatNumber(totalToday));
    setText('#day-stat-stars', formatNumber(totalStars));
    setText('#day-stat-langs', languages.size + ' 种');
    setText('#day-change-summary', changes.comparedWith
      ? '相对 ' + formatDateCN(changes.comparedWith) + '：新发现 ' + changes.summary.newProjects + ' 个工程，' + changes.summary.updatedProjects + ' 个再次上榜并更新，' + changes.summary.unchangedProjects + ' 个未上榜项目保持原观测值。'
      : '这是目前最早的一份观测：' + changes.summary.newProjects + ' 个工程均为首次记录。');
    const changesLink = $('#day-changes-link');
    if (changesLink) changesLink.setAttribute('href', '#changes');
    setupDailyList({ repos: repos, newKeys: new Set(changes.newProjects.map(function (item) { return item.key; })), intros: intros });
    renderLanguageDonut($('#language-donut'), $('#language-legend'), repos);
    const archiveLink = day.provenance && day.provenance.archiveCommit
      ? '<a href="https://github.com/furkankoykiran/awesome-trending-repos/commit/' + esc(day.provenance.archiveCommit) + '" target="_blank" rel="noopener noreferrer">' + esc(day.provenance.archiveCommit.slice(0, 10)) + ' ↗</a>'
      : '—';
    const provenance = $('#day-provenance');
    if (provenance) provenance.innerHTML = [
      '<div><dt>数据来源</dt><dd>' + esc(meta.label) + '</dd></div>',
      '<div><dt>快照抓取时间</dt><dd>' + esc(formatDateTime(day.fetchedAt)) + '</dd></div>',
      '<div><dt>归档写入时间</dt><dd>' + esc(formatDateTime(day.archivedAt)) + '</dd></div>',
      '<div><dt>采集设备标识</dt><dd>' + esc(day.collectedBy) + '</dd></div>',
      '<div><dt>' + (day.source === 'github-trending-direct' ? '直采页面' : '归档来源') + '</dt><dd>' + (day.source === 'github-trending-direct' ? '<a href="' + esc(day.selection.url || 'https://github.com/trending?since=daily') + '" target="_blank" rel="noopener noreferrer">github.com/trending ↗</a>' : archiveLink) + '</dd></div>',
      '<div><dt>内容校验值</dt><dd title="' + esc(day.contentHash) + '">' + esc(day.contentHash.slice(0, 12)) + '…</dd></div>',
    ].join('');
    renderChangesPanel(changes, day, date, intros);
    setupArchiveTabs();
    return day;
  }

  /* --------------------------------------------------------------- repo */

  function renderRepoChart(project, observations) {
    const wrap = $('#repo-chart');
    const note = $('#repo-chart-note');
    if (!wrap) return;
    const W = 760, H = 322, padL = 68, padR = 26, padT = 26, padB = 46;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const N = observations.length;
    const times = observations.map((obs) => parseDay(obs.date).getTime());
    const tMin = times[0], tMax = times[N - 1];
    const stars = observations.map((obs) => obs.stars);
    const minStar = Math.min(...stars), maxStar = Math.max(...stars);
    const rawRange = maxStar - minStar || Math.max(1, maxStar * 0.04);
    const step = niceStep(rawRange / 4);
    let lower = Math.max(0, Math.floor((minStar - rawRange * 0.14) / step) * step);
    let upper = Math.ceil((maxStar + rawRange * 0.14) / step) * step;
    if (upper <= lower) upper = lower + step;
    const yFor = (value) => padT + plotH - ((value - lower) / (upper - lower)) * plotH;
    const xFor = (index) => N === 1 ? padL + plotW / 2 : padL + ((times[index] - tMin) / Math.max(1, tMax - tMin)) * plotW;
    const points = observations.map((obs, index) => ({ x: xFor(index), y: yFor(obs.stars), obs }));
    const ticks = [];
    for (let value = lower; value <= upper + step * 0.001; value += step) ticks.push(value);
    const grid = ticks.map((value) => {
      const y = yFor(value);
      return `<line class="svg-grid" x1="${padL}" y1="${y.toFixed(2)}" x2="${W - padR}" y2="${y.toFixed(2)}"/><text class="svg-axis-text" x="${padL - 11}" y="${(y + 3.5).toFixed(2)}" text-anchor="end">${formatCompact(Math.round(value))}</text>`;
    }).join('');
    const bottom = padT + plotH;
    const linePath = points.map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(2)} ${point.y.toFixed(2)}`).join(' ');
    const areaPath = N > 1 ? `M${points[0].x.toFixed(2)} ${bottom} ` + points.map((point) => `L${point.x.toFixed(2)} ${point.y.toFixed(2)}`).join(' ') + ` L${points[N - 1].x.toFixed(2)} ${bottom} Z` : '';
    // Pick labels by elapsed time, not observation index: frequently observed projects
    // bunch many points near the end, which made index-based year/month labels overlap.
    let labelIndexes;
    if (N <= 5) {
      labelIndexes = observations.map((_, index) => index);
    } else {
      const lastIndex = N - 1;
      const candidates = [0.25, 0.5, 0.75].map((ratio) => {
        const target = tMin + (tMax - tMin) * ratio;
        let best = 0, bestDistance = Infinity;
        times.forEach((time, index) => {
          const distance = Math.abs(time - target);
          if (distance < bestDistance) { bestDistance = distance; best = index; }
        });
        return best;
      });
      labelIndexes = [0];
      const lastX = xFor(lastIndex);
      candidates.forEach((index) => {
        if (index <= 0 || index >= lastIndex) return;
        const x = xFor(index);
        if (x - xFor(labelIndexes[labelIndexes.length - 1]) < 78) return;
        if (lastX - x < 78) return;
        labelIndexes.push(index);
      });
      labelIndexes.push(lastIndex);
    }
    const xLabels = labelIndexes.map((index) => {
      const d = parseDay(observations[index].date);
      const anchor = N === 1 ? 'middle' : index === 0 ? 'start' : index === N - 1 ? 'end' : 'middle';
      return `<text class="svg-axis-text" x="${xFor(index).toFixed(2)}" y="${H - 15}" text-anchor="${anchor}">${d.getMonth() + 1}/${d.getDate()}</text>`;
    }).join('');
    const dots = points.map((point, index) => `<circle class="line-chart-dot${index === N - 1 ? ' latest' : ''}" cx="${point.x.toFixed(2)}" cy="${point.y.toFixed(2)}" r="${index === N - 1 ? 5.6 : N > 80 ? 2.5 : N > 40 ? 3.3 : 4.2}"/>`).join('');
    wrap.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(project.owner + '/' + project.name + ' 的 Star 观测轨迹，共 ' + N + ' 次上榜观测')}">
      <defs><linearGradient id="lineGradient" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity="0.32"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0.015"/></linearGradient></defs>
      ${grid}
      ${N > 1 ? `<path class="line-chart-area" d="${areaPath}"/><path class="line-chart-path" d="${linePath}"/>` : ''}
      <line id="repo-chart-guide" class="line-chart-guide" x1="0" x2="0" y1="${padT}" y2="${bottom}"/>
      ${dots}
      <circle id="repo-chart-active" class="line-chart-dot latest" cx="0" cy="0" r="6.6" style="display:none"/>
      ${xLabels}
      <rect x="${padL - 6}" y="${padT}" width="${plotW + 12}" height="${plotH}" fill="transparent" class="repo-chart-overlay"/>
    </svg><div class="chart-tooltip" role="status"></div>`;
    const svg = $('svg', wrap), tooltip = $('.chart-tooltip', wrap), active = $('#repo-chart-active', wrap), guide = $('#repo-chart-guide', wrap), overlay = $('.repo-chart-overlay', wrap);
    let activeIndex = -1;
    function show(index) {
      if (index === activeIndex) return;
      activeIndex = index;
      const point = points[index];
      active.setAttribute('cx', point.x.toFixed(2));
      active.setAttribute('cy', point.y.toFixed(2));
      active.style.display = '';
      guide.setAttribute('x1', point.x.toFixed(2));
      guide.setAttribute('x2', point.x.toFixed(2));
      guide.style.opacity = '1';
      tooltip.innerHTML = `<strong>${formatDateCN(point.obs.date)}</strong>观测 Star ${formatNumber(point.obs.stars)} · 当日新增 ${formatSigned(point.obs.starsToday)}`;
      tooltip.style.left = `${(point.x / W) * 100}%`;
      tooltip.style.top = `${(point.y / H) * 100}%`;
      tooltip.classList.add('visible');
    }
    function hide() {
      activeIndex = -1;
      active.style.display = 'none';
      guide.style.opacity = '0';
      tooltip.classList.remove('visible');
    }
    overlay.addEventListener('pointermove', (event) => {
      const rect = svg.getBoundingClientRect();
      const px = ((event.clientX - rect.left) / rect.width) * W;
      let best = 0, bestDistance = Infinity;
      points.forEach((point, index) => {
        const distance = Math.abs(point.x - px);
        if (distance < bestDistance) { bestDistance = distance; best = index; }
      });
      show(best);
    });
    overlay.addEventListener('pointerleave', hide);
    if (note) {
      if (N === 1) note.textContent = '目前只有一次上榜观测，因此图上只有一个观测点；下一次上榜后会形成轨迹线。';
      else note.textContent = `共 ${N} 次上榜观测，覆盖 ${formatShort(project.firstSeen)} 至 ${formatShort(project.lastSeen)}（${project.lastSeen === project.firstSeen ? '同一天' : ((parseDay(project.lastSeen) - parseDay(project.firstSeen)) / 86400000) + ' 天'}）。折线只连接真实上榜观测点，不代表两次上榜之间的实时 Star。把鼠标移到图上或点按图表，可查看任意一次观测。`;
    }
  }

  function renderRepoCompare(project, observations) {
    const box = $('#repo-compare');
    if (!box) return;
    const rows = [];
    rows.push({ label: `首次上榜 · ${formatShort(project.firstSeen)}`, value: project.starsAtFirst, cls: 'first' });
    if (project.appearances > 2 && project.starsAtPrevious != null) {
      rows.push({ label: `上次上榜 · ${formatShort(project.starsPreviousDate)}`, value: project.starsAtPrevious, cls: 'prev' });
    }
    rows.push({ label: `最近上榜 · ${formatShort(project.lastSeen)}`, value: project.starsLatest, cls: 'latest' });
    const maxValue = Math.max(...rows.map((row) => row.value), 1);
    box.innerHTML = rows.map((row) => `<div class="compare-row"><div class="compare-row-head"><span class="compare-label">${esc(row.label)}</span><span class="compare-val">${formatNumber(row.value)} <small>Star</small></span></div><div class="compare-track"><div class="compare-fill ${row.cls}" style="width:${Math.max(4, (row.value / maxValue) * 100).toFixed(2)}%"></div></div></div>`).join('');
    setText('#repo-best-rank', `#${project.bestRank}`);
    setText('#repo-boost-days', `${project.boostDays} 天`);
    let note = '目前只有一次观测，暂无可比较的历史增量。';
    if (project.appearances === 2) note = `第二次上榜相对首次观测 ${formatSigned(project.deltaSinceFirst)} Star，相隔 ${project.elapsedDays} 天。`;
    else if (project.appearances > 2) note = `本次相对上次观测 ${formatSigned(project.deltaSincePrevious)} Star，相隔 ${project.elapsedDays} 天，日均 ${project.avgDailyDelta == null ? '—' : formatSigned(project.avgDailyDelta)} Star；相对首次观测 ${formatSigned(project.deltaSinceFirst)} Star。`;
    setText('#repo-compare-note', note);
  }

  function renderRepoHistory(project, observations) {
    const body = $('#repo-history-body');
    if (!body) return;
    const firstStars = observations[0].stars;
    body.innerHTML = observations.map((obs, index) => {
      const previous = index > 0 ? observations[index - 1].stars : null;
      const deltaPrev = previous == null ? null : obs.stars - previous;
      const deltaFirst = obs.stars - firstStars;
      const meta = sourceMeta(obs.source);
      const cls = (value) => value == null ? 'delta-none' : value > 0 ? 'delta-pos' : value < 0 ? 'delta-neg' : 'delta-none';
      return `<tr${index === observations.length - 1 ? ' class="history-latest"' : ''}>
        <td class="history-date"><a href="day.html?date=${obs.date}">${formatDateCN(obs.date)}</a></td>
        <td><span class="history-source ${meta.cls}"><i aria-hidden="true"></i>${esc(meta.short)}</span></td>
        <td class="num">#${formatNumber(obs.order)}</td>
        <td class="num num-strong">${formatNumber(obs.stars)}</td>
        <td class="num ${obs.starsToday > 0 ? 'delta-pos' : 'delta-none'}">${obs.starsToday > 0 ? '+' + formatNumber(obs.starsToday) : '0'}</td>
        <td class="num ${cls(deltaPrev)}"${index === 0 ? ' title="首次观测，没有上一期"' : ''}>${deltaPrev == null ? '—' : formatSigned(deltaPrev)}</td>
        <td class="num ${cls(deltaFirst)}">${index === 0 ? '—' : formatSigned(deltaFirst)}</td>
      </tr>`;
    }).join('');
    setText('#history-count', `共 ${observations.length} 次观测`);
  }

  async function initRepo() {
    const params = new URLSearchParams(location.search);
    const raw = (params.get('repo') || '').trim();
    if (!raw) throw new Error('链接里没有指定项目。可以从首页的今日热榜或工程图谱中点击任意项目进入。');
    const key = raw.toLowerCase();
    let view;
    try {
      view = await fetchJSON('data/views/repo/' + key.replace(/\//g, '__') + '.json');
    } catch (error) {
      if (error && /HTTP 404/.test(error.message || '')) {
        throw new Error('在已收录的工程中，没有找到「' + raw + '」。请检查 owner/name 是否完整。');
      }
      throw error;
    }
    const project = view.project;
    const observations = view.series || [];
    const intro = view.intro || {};
    const zh = (intro.zh || '').trim();
    $('#page-loading').hidden = true;
    $('#repo-content').hidden = false;
    setText('#crumb-repo', project.owner + '/' + project.name);
    setText('#repo-owner', project.owner);
    setText('#repo-name', project.name);
    document.title = project.owner + '/' + project.name + ' · 项目档案 · 热榜日报';
    const descEl = $('#repo-desc');
    const zhEl = $('#repo-desc-zh');
    if (zhEl) {
      zhEl.hidden = !zh;
      zhEl.textContent = zh;
    }
    if (project.description) {
      descEl.hidden = false;
      descEl.innerHTML = originalIntro(project.description);
      descEl.classList.remove('no-desc');
    } else if (zh) {
      descEl.hidden = true;
    } else {
      descEl.hidden = false;
      descEl.textContent = '这个项目暂时没有填写简介。';
      descEl.classList.add('no-desc');
    }
    $('#repo-lang').innerHTML = '<i style="--lang-color:' + langColor(project.language) + '" aria-hidden="true"></i>' + esc(project.language || '未标注');
    const sourceBadgeEl = $('#repo-source-badge');
    sourceBadgeEl.className = 'badge badge-neutral';
    sourceBadgeEl.textContent = '最近来源：' + sourceMeta(project.latestSource).label;
    const external = $('#repo-external');
    external.href = project.url;
    setText('#repo-stars-latest', formatNumber(project.starsLatest));
    setText('#repo-stars-date', formatDateCN(project.starsLatestDate));
    setText('#repo-first', formatShort(project.firstSeen));
    setText('#repo-last', formatShort(project.lastSeen));
    setText('#repo-last-sub', formatDateCN(project.lastSeen, true));
    setText('#repo-appearances', project.appearances + ' 次');
    const firstDeltaEl = $('#repo-delta-first');
    firstDeltaEl.textContent = formatSigned(project.deltaSinceFirst);
    firstDeltaEl.className = 'metric-value ' + (project.deltaSinceFirst > 0 ? 'positive' : project.deltaSinceFirst < 0 ? 'negative' : '');
    setText('#repo-delta-first-sub', '从 ' + formatNumber(project.starsAtFirst) + ' 到 ' + formatNumber(project.starsLatest) + ' · 相隔 ' + (project.elapsedDays == null && project.appearances === 1 ? 0 : Math.round((parseDay(project.lastSeen) - parseDay(project.firstSeen)) / 86400000)) + ' 天');
    const prevEl = $('#repo-delta-prev');
    if (project.deltaSincePrevious == null) {
      prevEl.textContent = '—';
      prevEl.className = 'metric-value';
      setText('#repo-delta-prev-sub', '仅一次观测，暂无上次可比较');
    } else {
      prevEl.textContent = formatSigned(project.deltaSincePrevious);
      prevEl.className = 'metric-value ' + (project.deltaSincePrevious > 0 ? 'positive' : project.deltaSincePrevious < 0 ? 'negative' : '');
      setText('#repo-delta-prev-sub', '上次观测 ' + formatShort(project.starsPreviousDate) + ' · 相隔 ' + project.elapsedDays + ' 天 · 日均 ' + formatSigned(project.avgDailyDelta));
    }
    setText('#repo-best-today', '+' + formatNumber(project.bestStarsToday));
    setText('#repo-best-today-sub', '发生在 ' + formatDateCN(project.bestStarsTodayDate) + ' 的上榜');
    renderRepoCompare(project, observations);
    renderRepoChart(project, observations);
    renderRepoHistory(project, observations);
    return project;
  }

  /* --------------------------------------------------------------- routing */

  async function main() {
    initTheme();
    const page = document.body.dataset.page || '';
    try {
      if (page === 'home') await initHome();
      else if (page === 'day') await initDay();
      else if (page === 'repo') await initRepo();
      if (page === 'home' && location.hash) {
        // Static pages render data asynchronously; re-apply cross-page fragment links after layout exists.
        requestAnimationFrame(() => {
          const target = document.getElementById(decodeURIComponent(location.hash.slice(1)));
          if (target) target.scrollIntoView({ block: 'start', behavior: 'instant' });
        });
      }
    } catch (error) {
      const loading = $('#page-loading');
      const content = $('#day-content, #repo-content');
      const panel = $('#page-error');
      if (loading) loading.hidden = true;
      if (content) content.hidden = true;
      if (panel) {
        panel.hidden = false;
        setText('#page-error-text', error && error.message ? error.message : '读取数据时出现了问题，请稍后再试。');
      } else {
        const main = $('#main');
        if (main && !$('.error-panel', main)) {
          const wrap = document.createElement('div');
          wrap.className = 'container';
          wrap.innerHTML = '<div class="error-panel"><span class="error-icon" aria-hidden="true">!</span><h1>数据暂时没有加载出来</h1><p></p><a class="btn btn-primary" href="index.html">重新加载首页</a></div>';
          $('p', wrap).textContent = (error && error.message ? error.message : '未知错误') + '。请确认正在通过 HTTP 访问静态站（而不是直接双击本地 HTML）。';
          main.prepend(wrap);
        }
      }
      if (window.console && console.error) console.error('[热榜日报]', error);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', main);
  else void main();
})();
