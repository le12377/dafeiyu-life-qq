/**
 * Zero-dependency handcrafted SVG charts for Dafeiyu Life Analytics.
 */

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function fmtNum(n) {
  const num = Number(n) || 0;
  if (num >= 1e6) return `${(num / 1e6).toFixed(1)}M`;
  if (num >= 1e3) return `${(num / 1e3).toFixed(1)}K`;
  return String(num);
}

/**
 * Multi-series smooth SVG area/line chart for daily messages, replies, and TTS voices.
 */
export function renderMessagesChart(container, timeline) {
  if (!Array.isArray(timeline) || timeline.length === 0) {
    container.innerHTML = '<div class="alert-box">暂无每日时间线统计数据。</div>';
    return;
  }
  const W = 560;
  const H = 225;
  const pad = { top: 18, right: 16, bottom: 34, left: 38 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const maxVal = Math.max(
    20,
    ...timeline.map((d) => Math.max(d.owner_msgs || 0, d.bot_msgs || 0, d.tts_voices || 0))
  );
  const niceMax = Math.ceil(maxVal / 50) * 50;

  const xAt = (i) =>
    timeline.length === 1
      ? pad.left + plotW / 2
      : pad.left + (i / (timeline.length - 1)) * plotW;
  const yAt = (v) => pad.top + plotH - ((Number(v) || 0) / niceMax) * plotH;

  const makePath = (key) =>
    timeline
      .map((d, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(d[key]).toFixed(1)}`)
      .join(' ');

  const makeArea = (key) => {
    const line = makePath(key);
    const lastX = xAt(timeline.length - 1).toFixed(1);
    const firstX = xAt(0).toFixed(1);
    const baseY = (pad.top + plotH).toFixed(1);
    return `${line} L${lastX},${baseY} L${firstX},${baseY} Z`;
  };

  const gridLines = [0, 0.25, 0.5, 0.75, 1]
    .map((ratio) => {
      const val = Math.round(niceMax * ratio);
      const y = yAt(val).toFixed(1);
      return `
        <line x1="${pad.left}" y1="${y}" x2="${W - pad.right}" y2="${y}" stroke="var(--border-subtle)" stroke-dasharray="3 3" />
        <text x="${pad.left - 8}" y="${Number(y) + 4}" text-anchor="end" fill="var(--text-muted)" font-size="10.5" font-family="var(--font-mono)">${val}</text>
      `;
    })
    .join('');

  const xLabels = timeline
    .map((d, i) => {
      if (timeline.length > 8 && i % 2 === 1 && i !== timeline.length - 1) return '';
      const shortDate = String(d.date || '').slice(5);
      return `<text x="${xAt(i).toFixed(1)}" y="${H - 10}" text-anchor="middle" fill="var(--text-muted)" font-size="10.5" font-family="var(--font-mono)">${esc(shortDate)}</text>`;
    })
    .join('');

  const dots = timeline
    .map((d, i) => {
      const x = xAt(i).toFixed(1);
      const tip = `${d.date} · 主人 ${d.owner_msgs} 句 · 大肥鱼 ${d.bot_msgs} 句 · 语音 ${d.tts_voices} 条 · 生图 ${d.images_generated} 张`;
      return `
        <g>
          <title>${esc(tip)}</title>
          <circle cx="${x}" cy="${yAt(d.owner_msgs).toFixed(1)}" r="3.6" fill="#0284c7" stroke="var(--bg-card)" stroke-width="1.6"/>
          <circle cx="${x}" cy="${yAt(d.bot_msgs).toFixed(1)}" r="3.6" fill="#f97316" stroke="var(--bg-card)" stroke-width="1.6"/>
          <circle cx="${x}" cy="${yAt(d.tts_voices).toFixed(1)}" r="3.2" fill="#10b981" stroke="var(--bg-card)" stroke-width="1.4"/>
        </g>
      `;
    })
    .join('');

  container.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="每日互动消息趋势图">
      <defs>
        <linearGradient id="gradOwner" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#0284c7" stop-opacity="0.24"/>
          <stop offset="100%" stop-color="#0284c7" stop-opacity="0.01"/>
        </linearGradient>
        <linearGradient id="gradBot" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#f97316" stop-opacity="0.20"/>
          <stop offset="100%" stop-color="#f97316" stop-opacity="0.01"/>
        </linearGradient>
      </defs>
      ${gridLines}
      <path d="${makeArea('owner_msgs')}" fill="url(#gradOwner)"/>
      <path d="${makeArea('bot_msgs')}" fill="url(#gradBot)"/>
      <path d="${makePath('tts_voices')}" fill="none" stroke="#10b981" stroke-width="2" stroke-dasharray="4 3" stroke-linecap="round"/>
      <path d="${makePath('owner_msgs')}" fill="none" stroke="#0284c7" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="${makePath('bot_msgs')}" fill="none" stroke="#f97316" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
      ${dots}
      ${xLabels}
    </svg>
  `;
}

/**
 * Donut chart + legend for LivingMemory Knowledge Graph node types.
 */
export function renderMemoryDonut(container, summary) {
  const mem = summary?.memory || {};
  const nt = mem.node_types || {};
  const segments = [
    { label: '事实节点 (fact)', value: nt.fact || 0, color: '#0284c7' },
    { label: '主题节点 (topic)', value: nt.topic || 0, color: '#38bdf8' },
    { label: '人物节点 (person)', value: nt.person || 0, color: '#f97316' },
  ];
  const total = segments.reduce((a, s) => a + s.value, 0) || 1;
  const R = 64;
  const C = 2 * Math.PI * R;
  let offset = 0;

  const arcs = segments
    .map((seg) => {
      const frac = seg.value / total;
      const dash = frac * C;
      const el = `<circle cx="90" cy="90" r="${R}" fill="none" stroke="${seg.color}" stroke-width="20"
        stroke-dasharray="${dash.toFixed(2)} ${(C - dash).toFixed(2)}"
        stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 90 90)">
        <title>${esc(seg.label)}: ${seg.value} (${(frac * 100).toFixed(1)}%)</title>
      </circle>`;
      offset += dash;
      return el;
    })
    .join('');

  const rows = segments
    .map(
      (s) => `
      <div style="display:flex;align-items:center;justify-content:space-between;padding:7px 10px;border-radius:10px;background:var(--bg-card-subtle);border:1px solid var(--border-subtle);">
        <span style="display:flex;align-items:center;gap:8px;font-size:12.5px;font-weight:600;">
          <span class="legend-swatch" style="background:${s.color}"></span>${esc(s.label)}
        </span>
        <span class="mono" style="font-weight:800;font-size:13px;">${s.value}</span>
      </div>`
    )
    .join('');

  container.innerHTML = `
    <div style="display:grid;grid-template-columns:190px 1fr;gap:18px;align-items:center;">
      <svg viewBox="0 0 180 180" style="max-width:185px;margin:0 auto;">
        <circle cx="90" cy="90" r="${R}" fill="none" stroke="var(--border-subtle)" stroke-width="20"/>
        ${arcs}
        <text x="90" y="86" text-anchor="middle" fill="var(--text-primary)" font-size="22" font-weight="800" font-family="var(--font-mono)">${mem.graph_nodes || total}</text>
        <text x="90" y="105" text-anchor="middle" fill="var(--text-muted)" font-size="11">图谱节点</text>
      </svg>
      <div class="stack" style="gap:8px;">
        ${rows}
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px;">
          <span class="pill brand">情景记忆 ${mem.episodic_documents || 0} 篇</span>
          <span class="pill ok">关联边 ${mem.graph_edges || 0}</span>
          <span class="pill warm">表达习惯 ${summary?.learning?.expression_patterns || 0}</span>
        </div>
      </div>
    </div>
  `;
}

/**
 * Horizontal bars for LLM models call count & token consumption.
 */
export function renderModelsChart(container, summary) {
  const list = Array.isArray(summary?.by_model) ? summary.by_model.slice(0, 6) : [];
  if (!list.length) {
    container.innerHTML = '<div class="alert-box">暂无模型调用数据。</div>';
    return;
  }
  const maxCalls = Math.max(1, ...list.map((m) => m.calls || 0));
  const palette = ['#0284c7', '#0ea5e9', '#f97316', '#10b981', '#6366f1', '#14b8a6'];

  container.innerHTML = `<div class="stack" style="gap:11px;">${list
    .map((m, idx) => {
      const pct = Math.max(4, Math.round(((m.calls || 0) / maxCalls) * 100));
      const color = palette[idx % palette.length];
      return `
        <div>
          <div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:4px;gap:8px;">
            <span class="mono" style="font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(m.provider_model)}</span>
            <span class="mono" style="color:var(--text-secondary);flex-shrink:0;">${m.calls} 次 · 入 ${fmtNum(m.input)} / 缓存 ${fmtNum(m.cached)}</span>
          </div>
          <div class="progress-track" style="height:8px;">
            <div style="height:100%;width:${pct}%;background:${color};border-radius:999px;"></div>
          </div>
        </div>
      `;
    })
    .join('')}</div>`;
}

/**
 * Stacked mood spectrum bars per day.
 */
export function renderMoodsChart(container, timeline) {
  const moodColors = {
    happy: { label: '开心', color: '#10b981' },
    excited: { label: '兴奋', color: '#0ea5e9' },
    playful: { label: '俏皮', color: '#38bdf8' },
    curious: { label: '好奇', color: '#6366f1' },
    nostalgic: { label: '怀旧', color: '#a855f7' },
    serious: { label: '认真', color: '#64748b' },
    anxious: { label: '焦虑', color: '#f59e0b' },
    sad: { label: '难过', color: '#fb7185' },
    angry: { label: '生气', color: '#ef4444' },
  };
  const days = (timeline || []).filter((d) => d.moods && Object.keys(d.moods).length > 0);
  if (!days.length) {
    container.innerHTML = '<div class="alert-box">暂无情绪记录。</div>';
    return;
  }

  const usedMoods = new Set();
  const rows = days
    .map((d) => {
      const entries = Object.entries(d.moods || {});
      const total = entries.reduce((a, [, v]) => a + (Number(v) || 0), 0) || 1;
      const segs = entries
        .map(([k, v]) => {
          usedMoods.add(k);
          const meta = moodColors[k] || { label: k, color: '#94a3b8' };
          const pct = ((Number(v) || 0) / total) * 100;
          return `<div title="${esc(`${d.date} · ${meta.label}: ${v}`)}" style="width:${pct.toFixed(1)}%;background:${meta.color};height:100%;"></div>`;
        })
        .join('');
      return `
        <div style="display:grid;grid-template-columns:46px 1fr 32px;align-items:center;gap:8px;font-size:11.5px;">
          <span class="mono" style="color:var(--text-muted);">${esc(String(d.date).slice(5))}</span>
          <div style="display:flex;height:11px;border-radius:6px;overflow:hidden;background:var(--bg-card-subtle);">${segs}</div>
          <span class="mono" style="text-align:right;color:var(--text-secondary);">${total}</span>
        </div>
      `;
    })
    .join('');

  const legend = Array.from(usedMoods)
    .map((k) => {
      const m = moodColors[k] || { label: k, color: '#94a3b8' };
      return `<span class="legend-item"><span class="legend-swatch" style="background:${m.color}"></span>${esc(m.label)}</span>`;
    })
    .join('');

  container.innerHTML = `<div class="stack" style="gap:6px;">${rows}</div><div class="chart-legend">${legend}</div>`;
}
