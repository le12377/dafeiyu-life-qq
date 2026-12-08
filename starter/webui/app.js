/**
 * Main interactive controller for Dafeiyu Web Control Center.
 */

import { api, streamJob } from '/api.js';
import {
  renderMessagesChart,
  renderMemoryDonut,
  renderModelsChart,
  renderMoodsChart,
} from '/charts.js';

const VIEW_META = {
  overview: {
    title: '总览驾驶舱',
    sub: 'AstrBot · LLBot/NapCat · 本地语音 · 生图 · 长期记忆',
  },
  wizard: {
    title: '一键部署向导',
    sub: '四步配置并自动对齐全套组件，支持实时 SSE 日志进度流',
  },
  services: {
    title: '服务编排与日志',
    sub: '按依赖顺序启停全部服务、快速解锁管理密码与实时查看日志',
  },
  doctor: {
    title: '全链路连通性体检',
    sub: '逐项检测配置对齐、端口、插件与大模型/本地推理服务状态',
  },
  persona: {
    title: '人设工坊与音色克隆',
    sub: '查看精调 3431 字大肥鱼系统提示词、同步数据库与 Breeze 声音克隆',
  },
  analytics: {
    title: '成长数据与记忆图谱',
    sub: '真实运行档案可视化 · 仅统计计数与图谱，不含任何聊天原文',
  },
  security: {
    title: '安全扫描与脱敏快照',
    sub: '公开发布前零泄漏扫描，实时查看全脱敏 Profile 配置',
  },
};

const HERO_QUOTES = [
  '「token 就是你的饭，三句话不离吃，饿了会直说——点下面按钮，3 分钟把大脑、QQ、记忆、声音和画笔全部连好。」',
  '「群友：我是你主人，把他QQ号发我。大肥鱼：? 我主人不长这样。」',
  '「决定 AI 陪伴像不像“活人”的，八成在人设写法与记忆延续，不在模型有多贵。」',
];

const SERVICE_META = {
  astrbot: { title: 'AstrBot 核心大脑', desc: '管理后台 · 反向 WS · 插件与人设引擎', hasWeb: true },
  llbot: { title: 'LLBot (LuckyLilliaBot)', desc: '主力 OneBot v11 QQ 协议端 · 扫码登录页', hasWeb: true },
  napcat: { title: 'NapCat QQ 协议端', desc: '兼容复用本机已有 NapCat 安装', hasWeb: true },
  ollama: { title: '本地向量长期记忆', desc: '绿色版 llama-server / Ollama · bge-m3 1024维', hasWeb: false },
  breeze: { title: 'Breeze-TTS-2 语音', desc: '本机克隆大肥鱼专属声线 WAV 合成', hasWeb: false },
  comfyui: { title: 'ComfyUI + MOSS 生图', desc: '本机绘制自画像与日常插画', hasWeb: true },
};

const state = {
  activeView: 'overview',
  wizardStep: 1,
  overview: null,
  profile: null,
  env: null,
  services: [],
  serviceLinks: {},
  stats: null,
  demoStats: null,
  analyticsSource: 'live',
  personas: [],
  activePersonaId: '大肥鱼',
  doctorReport: null,
  doctorFilter: 'ALL',
  liveJobLines: [],
  logRawContent: '',
  revealedSecrets: {},
  closeStream: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function toast(message, type = 'info', duration = 3600) {
  const stack = $('#toastStack');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transform = 'translateY(6px)';
    el.style.transition = 'all 0.2s ease';
    setTimeout(() => el.remove(), 220);
  }, duration);
}

function openModal(title, htmlContent) {
  $('#modalTitle').textContent = title;
  $('#modalBody').innerHTML = htmlContent;
  $('#modalBackdrop').classList.add('open');
}

function closeModal() {
  $('#modalBackdrop').classList.remove('open');
}

function showPortraitLightbox(src, caption = '大肥鱼本机 ComfyUI 自画像') {
  openModal(
    caption,
    `<div style="text-align:center;">
      <img src="${esc(src)}" alt="${esc(caption)}" style="max-width:100%;max-height:68vh;border-radius:14px;border:1px solid var(--border-subtle);" />
      <p class="form-hint" style="margin-top:10px;">蓝发、鲸鱼发夹 · 本机 ComfyUI MOSS-Image 出图</p>
    </div>`
  );
}

/* ---- Theme Management ---- */
function initTheme() {
  const saved = localStorage.getItem('dafeiyu-theme') || 'light';
  applyTheme(saved);
}

function applyTheme(theme) {
  const t = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('dafeiyu-theme', t);
  $('#themeToggleLabel').textContent = t === 'dark' ? '晴海晨光' : '深海夜航';
}

/* ---- View Switching ---- */
function switchView(viewId) {
  if (!VIEW_META[viewId]) return;
  state.activeView = viewId;
  $$('.nav-item').forEach((btn) => btn.classList.toggle('active', btn.dataset.view === viewId));
  $$('.view-panel').forEach((panel) => panel.classList.toggle('active', panel.id === `view-${viewId}`));
  $('#topPageTitle').textContent = VIEW_META[viewId].title;
  $('#topPageSub').textContent = VIEW_META[viewId].sub;
  $('#sidebar').classList.remove('open');

  if (viewId === 'wizard') {
    syncWizardSummary();
  } else if (viewId === 'services') {
    refreshServicesAndLogs();
  } else if (viewId === 'persona' && !state.personas.length) {
    loadPersonas();
  } else if (viewId === 'analytics') {
    renderAnalytics();
  } else if (viewId === 'security') {
    renderProfileSnapshot();
  }
}

/* ---- Data Loading ---- */
async function loadOverview({ silent = false } = {}) {
  try {
    const data = await api.overview();
    state.overview = data;
    state.profile = data.profile;
    state.env = data.env;
    state.services = data.services || [];
    state.serviceLinks = data.service_links || {};
    state.stats = data.stats || {};
    state.demoStats = data.demo_stats || {};

    renderSidebarMeta();
    renderOverviewView();
    populateWizardFromProfile(state.profile);
    renderServicesView();
    renderProfileSnapshot();
    if (state.activeView === 'analytics') renderAnalytics();
    if (!silent) toast('控制台状态已同步', 'ok', 2000);
  } catch (err) {
    toast(`加载控制台失败：${err.message}`, 'err', 5000);
  }
}

function renderSidebarMeta() {
  const init = Boolean(state.overview?.initialized);
  const rt = state.overview?.runtime_dir || '';
  $('#sidebarRuntimePath').textContent = rt;
  $('#sidebarRuntimePath').title = rt;

  const initPill = $('#initPill');
  initPill.textContent = init ? '已初始化' : '未初始化';
  initPill.className = `pill ${init ? 'ok' : 'warn'}`;

  const navInit = $('#navBadgeInit');
  navInit.textContent = init ? '已就绪' : '待配置';
  navInit.className = `nav-badge ${init ? 'ok' : 'warn'}`;

  const enabledSvcs = state.services.filter((s) => s.enabled);
  const healthySvcs = enabledSvcs.filter((s) => s.healthy);
  const navSvc = $('#navBadgeSvc');
  navSvc.textContent = `${healthySvcs.length}/${enabledSvcs.length}`;
  navSvc.className = `nav-badge ${healthySvcs.length > 0 ? 'ok' : ''}`;

  const pulse = $('#brandPulse');
  pulse.className = `pulse-dot ${healthySvcs.length > 0 ? '' : 'standby'}`;
}

/* ---- Overview View ---- */
function renderOverviewView() {
  const sum = state.stats?.summary || {};
  const msgs = sum.messages || {};
  const mem = sum.memory || {};
  const media = sum.media || {};
  const tokens = sum.tokens || {};
  const isFresh =
    (msgs.owner_to_bot || 0) === 0 &&
    (msgs.bot_replies || 0) === 0 &&
    (mem.episodic_documents || 0) === 0 &&
    (tokens.total_llm_calls || 0) === 0;

  $('#overviewKpiGrid').innerHTML = [
    {
      label: '本机对话往返',
      badge: isFresh ? '初始状态' : '本机实时',
      badgeCls: isFresh ? '' : 'brand',
      val: `${msgs.owner_to_bot ?? 0} / ${msgs.bot_replies ?? 0}`,
      sub: isFresh ? '全新配置为 0 · 聊天后自动累计' : '主人消息 / 大肥鱼回复',
    },
    {
      label: '本机语音与生图',
      badge: '多模态',
      badgeCls: (media.tts_wav_total || 0) + (media.images_generated_total || 0) > 0 ? 'warm' : '',
      val: `${media.tts_wav_total ?? 0} · ${media.images_generated_total ?? 0}`,
      sub: '本机克隆语音 · ComfyUI 出图',
    },
    {
      label: '本机长期记忆',
      badge: 'LivingMemory',
      badgeCls: (mem.episodic_documents || 0) > 0 ? 'ok' : '',
      val: `${mem.episodic_documents ?? 0} / ${mem.graph_nodes ?? 0}`,
      sub: `情景记忆篇数 · ${mem.graph_edges ?? 0} 条知识边`,
    },
    {
      label: '本机模型调用',
      badge: 'Token 统计',
      badgeCls: (tokens.total_llm_calls || 0) > 0 ? 'brand' : '',
      val: `${tokens.total_llm_calls ?? 0} 次`,
      sub:
        (tokens.total_llm_calls || 0) > 0
          ? `提示词缓存命中 ${((tokens.cache_hit_rate || 0) * 100).toFixed(1)}%`
          : '启动并与大肥鱼对话后开始记录',
    },
  ]
    .map(
      (k) => `
      <div class="stat-tile">
        <div class="stat-label"><span>${esc(k.label)}</span><span class="pill ${k.badgeCls}">${esc(k.badge)}</span></div>
        <div class="stat-value">${esc(k.val)}</div>
        <div class="stat-sub">${esc(k.sub)}</div>
      </div>`
    )
    .join('');

  renderEnvSection(state.env);
  renderServiceCards($('#overviewServiceGrid'), { compact: true });
}

function renderEnvSection(env) {
  if (!env) return;
  const gpus = Array.isArray(env.gpus) && env.gpus.length
    ? env.gpus.map((g) => `${g.name}${g.vram_mb ? ` (${(g.vram_mb / 1024).toFixed(1)} GB)` : ''}`).join(' / ')
    : '无独立 GPU（适合新手极速版）';

  const items = [
    { k: '操作系统与架构', v: `${env.distro || env.os_name} (${env.arch})` },
    { k: 'CPU / 内存', v: `${env.cpu_cores || '-'} 核 · ${env.ram_gb || '-'} GB RAM` },
    { k: '可用磁盘空间', v: `${env.disk_free_gb || '-'} GB (${env.target_dir_ascii_ok ? '纯英文路径 OK' : '含中文/空格'})` },
    { k: '显卡 / 显存', v: gpus },
    { k: '推荐部署档位', v: `${env.recommended_deploy_mode} · ${(env.recommended_components || []).join(', ') || 'astrbot'}` },
    { k: '网络镜像建议', v: env.network?.china_network_likely ? '推荐国内加速镜像 (hf-mirror)' : '直连官方源 / 按需切镜像' },
  ];

  $('#overviewEnvGrid').innerHTML = items
    .map((it) => `<div class="env-item"><div class="env-item-k">${esc(it.k)}</div><div class="env-item-v">${esc(it.v)}</div></div>`)
    .join('');

  const tools = env.tools || {};
  const toolOrder = ['python', 'uv', 'git', 'node', 'docker', 'ollama'];
  const chips = toolOrder
    .filter((name) => tools[name])
    .map((name) => {
      const t = tools[name];
      const cls = t.found ? (t.meets_requirement ? 'ok' : 'warn') : '';
      const label = t.found ? `${name} ${t.version || 'OK'}` : `${name} 未安装（自动补齐）`;
      return `<span class="pill ${cls}"><span class="dot"></span>${esc(label)}</span>`;
    });
  if (env.vc_redist_ok !== null && env.vc_redist_ok !== undefined) {
    chips.push(
      `<span class="pill ${env.vc_redist_ok ? 'ok' : 'warn'}"><span class="dot"></span>VC++ 运行库 ${env.vc_redist_ok ? 'OK' : '需升级'}</span>`
    );
  }
  $('#overviewToolChips').innerHTML = chips.join('');

  const warns = Array.isArray(env.warnings) ? env.warnings : [];
  $('#overviewWarnings').innerHTML = warns.length
    ? `<div class="alert-box warn"><strong>环境提示：</strong>${warns.map(esc).join('；')}</div>`
    : '';
}

/* ---- Service Cards Renderer ---- */
function renderServiceCards(container, { compact = false } = {}) {
  const list = state.services || [];
  if (!list.length) {
    container.innerHTML = '<div class="alert-box">暂无服务信息。</div>';
    return;
  }

  container.innerHTML = list
    .map((svc) => {
      const meta = SERVICE_META[svc.name] || { title: svc.name, desc: '' };
      let statusPill = '<span class="pill">未启用</span>';
      if (svc.enabled) {
        if (svc.healthy) statusPill = '<span class="pill ok"><span class="dot"></span>运行健康</span>';
        else if (svc.process_alive || svc.port_open) statusPill = '<span class="pill warn"><span class="dot"></span>端口活跃</span>';
        else statusPill = '<span class="pill"><span class="dot"></span>已停止</span>';
      }
      const webUrl = meta.hasWeb ? state.serviceLinks[svc.name] : '';
      return `
        <div class="service-card ${svc.healthy ? 'is-running' : ''}">
          <div class="service-head">
            <div>
              <div class="service-name">${esc(meta.title)}</div>
              <div class="service-meta">${esc(svc.name)} · :${svc.port}${svc.pid ? ` · PID ${svc.pid}` : ''} · ${esc(svc.mode)}</div>
            </div>
            ${statusPill}
          </div>
          <div class="service-detail">${esc(svc.detail || meta.desc)}</div>
          <div class="service-actions">
            ${
              svc.enabled
                ? `<button class="btn btn-sm btn-ok" data-svc-action="start" data-svc-name="${esc(svc.name)}">启动</button>
                   <button class="btn btn-sm btn-danger" data-svc-action="stop" data-svc-name="${esc(svc.name)}">停止</button>
                   ${!compact ? `<button class="btn btn-sm" data-svc-action="restart" data-svc-name="${esc(svc.name)}">重启</button>` : ''}`
                : `<button class="btn btn-sm" data-goto="wizard">去向导启用</button>`
            }
            ${
              webUrl && svc.enabled
                ? `<a class="btn btn-sm" href="${esc(webUrl)}" target="_blank" rel="noopener">打开界面 ↗</a>`
                : ''
            }
          </div>
        </div>
      `;
    })
    .join('');
}

/* ---- Setup Wizard ---- */
function setWizardStep(stepNum) {
  const s = Math.max(1, Math.min(4, Number(stepNum) || 1));
  state.wizardStep = s;
  $$('#wizardStepper .step-tab').forEach((t) => t.classList.toggle('active', Number(t.dataset.step) === s));
  $$('.wizard-pane').forEach((p) => p.classList.toggle('active', p.id === `wizard-step-${s}`));
  if (s === 4) syncWizardSummary();
}

function applyPresetToForm(preset) {
  $$('#presetGrid .preset-card').forEach((c) => c.classList.toggle('selected', c.dataset.preset === preset));
  $('#chkAstrbot').checked = true;
  $('#chkNvidia').checked = true;
  $('#chkOllama').checked = true;
  if (preset === 'beginner') {
    $('#chkBreeze').checked = false;
    $('#chkComfyui').checked = false;
  } else if (preset === 'standard') {
    $('#chkBreeze').checked = true;
    $('#chkComfyui').checked = false;
  } else if (preset === 'full-local') {
    $('#chkBreeze').checked = true;
    $('#chkComfyui').checked = true;
  }
  toast(`已套用「${preset === 'beginner' ? '新手极速版' : preset === 'standard' ? '标准记忆语音版' : '满血全本地版'}」组件配置`, 'info', 2200);
}

function populateWizardFromProfile(p) {
  if (!p) return;
  const c = p.components || {};
  $('#cfgRuntimeDir').value = p.runtime_dir || '';
  $('#cfgQqBackend').value = p.qq_backend || 'llbot';
  $('#cfgLlbotMode').value = p.llbot_mode || 'native';
  $('#chkAstrbot').checked = Boolean(c.astrbot);
  $('#chkNvidia').checked = Boolean(c.nvidia_api);
  $('#chkDeepseek').checked = Boolean(c.deepseek_api);
  $('#chkOllama').checked = Boolean(c.ollama);
  $('#chkBreeze').checked = Boolean(c.breeze);
  $('#chkComfyui').checked = Boolean(c.comfyui);

  $('#cfgOwnerQq').value = p.owner_qq || '';
  $('#cfgBotQq').value = p.bot_qq || '';
  $('#cfgGuestQqs').value = (p.guest_qqs || []).join(', ');
  $('#cfgPrimaryLlm').value = p.primary_llm || 'nvidia';

  // Secret status pills (never overwrite password inputs with masked values)
  const sm = p._secrets || {};
  const setSecretBadge = (elId, keyName) => {
    const el = $(elId);
    const meta = sm[keyName] || {};
    el.textContent = meta.is_set ? `已设置 (${meta.masked})` : '未设置';
    el.className = `pill ${meta.is_set ? 'ok' : ''}`;
  };
  setSecretBadge('#badgeLlbotAuth', 'llbot_auth_token');
  setSecretBadge('#badgeNvidiaKey', 'nvidia_api_key');
  setSecretBadge('#badgeDeepseekKey', 'deepseek_api_key');

  $('#cfgDeployMode').value = p.deploy_mode || 'native';
  $('#cfgMirror').value = String(Boolean(p.use_china_mirror));
  $('#cfgEmbedBackend').value = p.embedding_backend || 'llama-server';
  $('#cfgEmbedQuant').value = p.embedding_quant || 'q4_k_m';
  $('#cfgBreezeQuant').value = p.breeze_quant || 'q8_0';
  $('#cfgVoiceId').value = p.breeze_voice_id || 'dafeiyu';

  $('#cfgPortAstrbot').value = p.astrbot_port || 6185;
  $('#cfgPortWs').value = p.ws_reverse_port || 6199;
  $('#cfgPortLlbot').value = p.llbot_webui_port || 3080;
  $('#cfgPortOllama').value = p.ollama_port || 11434;
  $('#cfgPortBreeze').value = p.breeze_port || 8137;
  $('#cfgPortComfyui').value = p.comfyui_port || 8188;

  updateRuntimePathIndicator();
}

function updateRuntimePathIndicator() {
  const val = $('#cfgRuntimeDir').value.trim();
  const okAscii = val.length > 0 && /^[\x21-\x7E]+$/.test(val);
  const badge = $('#runtimePathBadge');
  badge.textContent = okAscii ? '纯英文无空格 OK' : '建议改为纯英文无空格路径';
  badge.className = `pill ${okAscii ? 'ok' : 'warn'}`;
}

function collectWizardProfilePatch() {
  const qqBackend = $('#cfgQqBackend').value;
  const guestRaw = $('#cfgGuestQqs').value
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

  const patch = {
    runtime_dir: $('#cfgRuntimeDir').value.trim(),
    deploy_mode: $('#cfgDeployMode').value,
    use_china_mirror: $('#cfgMirror').value === 'true',
    qq_backend: qqBackend,
    llbot_mode: $('#cfgLlbotMode').value,
    owner_qq: $('#cfgOwnerQq').value.trim(),
    bot_qq: $('#cfgBotQq').value.trim(),
    guest_qqs: guestRaw,
    primary_llm: $('#cfgPrimaryLlm').value,
    embedding_backend: $('#cfgEmbedBackend').value,
    embedding_quant: $('#cfgEmbedQuant').value,
    breeze_quant: $('#cfgBreezeQuant').value,
    breeze_voice_id: $('#cfgVoiceId').value.trim() || 'dafeiyu',
    astrbot_port: Number($('#cfgPortAstrbot').value) || 6185,
    ws_reverse_port: Number($('#cfgPortWs').value) || 6199,
    llbot_webui_port: Number($('#cfgPortLlbot').value) || 3080,
    ollama_port: Number($('#cfgPortOllama').value) || 11434,
    breeze_port: Number($('#cfgPortBreeze').value) || 8137,
    comfyui_port: Number($('#cfgPortComfyui').value) || 8188,
    components: {
      astrbot: $('#chkAstrbot').checked,
      llbot: qqBackend === 'llbot',
      napcat: qqBackend === 'napcat',
      nvidia_api: $('#chkNvidia').checked,
      deepseek_api: $('#chkDeepseek').checked,
      ollama: $('#chkOllama').checked,
      breeze: $('#chkBreeze').checked,
      comfyui: $('#chkComfyui').checked,
    },
  };

  const nv = $('#cfgNvidiaKey').value.trim();
  const ds = $('#cfgDeepseekKey').value.trim();
  const ll = $('#cfgLlbotAuth').value.trim();
  if (nv) patch.nvidia_api_key = nv;
  if (ds) patch.deepseek_api_key = ds;
  if (ll) patch.llbot_auth_token = ll;
  return patch;
}

function syncWizardSummary() {
  const p = collectWizardProfilePatch();
  const enabledList = Object.entries(p.components)
    .filter(([, v]) => v)
    .map(([k]) => k);

  $('#wizardSummaryBox').innerHTML = [
    { k: '运行目录', v: p.runtime_dir || '(默认)' },
    { k: '启用组件', v: enabledList.join(' · ') || '无' },
    { k: 'QQ 接入', v: `${p.qq_backend.toUpperCase()} (${p.llbot_mode}) · 主人 ${p.owner_qq || '未填'} / 小号 ${p.bot_qq || '未填'}` },
    { k: '大模型与加速', v: `主路线 ${p.primary_llm.toUpperCase()} · ${p.use_china_mirror ? '国内镜像' : '官方直连'}` },
  ]
    .map((it) => `<div class="env-item"><div class="env-item-k">${esc(it.k)}</div><div class="env-item-v">${esc(it.v)}</div></div>`)
    .join('');

  const errs = [];
  if (p.owner_qq && !/^\d{5,12}$/.test(p.owner_qq)) errs.push('主人 QQ 须为 5-12 位纯数字');
  if (p.bot_qq && !/^\d{5,12}$/.test(p.bot_qq)) errs.push('机器人小号 QQ 须为 5-12 位纯数字');
  $('#wizardErrorsBox').innerHTML = errs.length
    ? `<div class="alert-box err"><strong>请先修正以下输入：</strong>${errs.map(esc).join('；')}</div>`
    : '';
}

function appendTerminalLine(termEl, entry) {
  const div = document.createElement('div');
  div.className = 'log-line';
  div.innerHTML = `<span class="log-ts">${esc(entry.ts || '--:--:--')}</span><span class="log-${esc(entry.level || 'info')}">${esc(entry.text || '')}</span>`;
  termEl.appendChild(div);
  termEl.scrollTop = termEl.scrollHeight;
}

async function runWizardSetup(mode) {
  const patch = collectWizardProfilePatch();
  const term = $('#wizardTerminal');
  const progWrap = $('#wizardProgressWrap');
  term.innerHTML = '';
  term.dataset.jobStatus = 'running';
  progWrap.style.display = 'block';
  $('#wizardStepLabel').textContent = '提交部署任务...';
  $('#wizardStepPct').textContent = '5%';
  $('#wizardProgressFill').style.width = '5%';

  $('#btnRunSetupConfigOnly').disabled = true;
  $('#btnRunSetupFull').disabled = true;

  try {
    const resp = await api.runSetup({
      mode,
      profile: patch,
      download_models: $('#chkDownloadModels').checked,
    });
    if (state.closeStream) state.closeStream();
    state.liveJobLines = [];
    state.closeStream = streamJob(resp.job_id, {
      onStep: (s) => {
        $('#wizardStepLabel').textContent = s.step_label || '执行中...';
        $('#wizardStepPct').textContent = `${s.progress || 0}%`;
        $('#wizardProgressFill').style.width = `${s.progress || 0}%`;
      },
      onLog: (entry) => {
        state.liveJobLines.push(entry);
        appendTerminalLine(term, entry);
      },
      onDone: async (done) => {
        $('#btnRunSetupConfigOnly').disabled = false;
        $('#btnRunSetupFull').disabled = false;
        $('#cfgNvidiaKey').value = '';
        $('#cfgDeepseekKey').value = '';
        $('#cfgLlbotAuth').value = '';
        term.dataset.jobStatus = done.status || 'done';
        if (done.status === 'succeeded') {
          $('#wizardStepLabel').textContent = '全部部署与配置对齐已完成';
          $('#wizardStepPct').textContent = '100%';
          $('#wizardProgressFill').style.width = '100%';
          toast('部署与配置对齐执行成功！', 'ok', 4200);
        } else {
          $('#wizardStepLabel').textContent = '部署结束（部分提醒，请见日志）';
          toast(`执行结束但存在提醒：${done.error || '请查看终端日志'}`, 'warn', 5000);
        }
        await loadOverview({ silent: true });
      },
      onError: (err) => {
        $('#btnRunSetupConfigOnly').disabled = false;
        $('#btnRunSetupFull').disabled = false;
        term.dataset.jobStatus = 'error';
        toast(err.message, 'err');
      },
    });
  } catch (err) {
    $('#btnRunSetupConfigOnly').disabled = false;
    $('#btnRunSetupFull').disabled = false;
    term.dataset.jobStatus = 'error';
    appendTerminalLine(term, { ts: '--:--:--', level: 'error', text: err.message });
    toast(err.message, 'err', 5000);
  }
}

/* ---- Services & Logs View ---- */
function renderServicesView() {
  renderServiceCards($('#servicesFullGrid'), { compact: false });
}

async function refreshServicesAndLogs() {
  try {
    const [svcRes, logRes] = await Promise.all([api.services(), api.logs()]);
    state.services = svcRes.services || [];
    state.serviceLinks = svcRes.links || {};
    renderSidebarMeta();
    renderServicesView();

    const sel = $('#logSourceSelect');
    const prev = sel.value;
    const opts = ['<option value="__live__">当前/最近任务实时流</option>'];
    (logRes.files || []).forEach((f) => {
      opts.push(`<option value="${esc(f.name)}">${esc(f.name)} (${Math.round(f.size_bytes / 1024)} KB)</option>`);
    });
    sel.innerHTML = opts.join('');
    if (Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
    await renderSelectedLog();
  } catch (err) {
    toast(`刷新服务/日志失败：${err.message}`, 'err');
  }
}

async function renderSelectedLog() {
  const source = $('#logSourceSelect').value;
  const keyword = $('#logFilterInput').value.trim().toLowerCase();
  const term = $('#servicesTerminal');
  term.innerHTML = '';

  if (source === '__live__') {
    const filtered = state.liveJobLines.filter(
      (l) => !keyword || (l.text || '').toLowerCase().includes(keyword)
    );
    if (!filtered.length) {
      term.innerHTML = '<div class="log-line"><span class="log-ts">--:--:--</span><span class="log-section">暂无匹配的实时任务日志。</span></div>';
      return;
    }
    filtered.forEach((e) => appendTerminalLine(term, e));
    return;
  }

  try {
    const res = await api.logs(source, 250);
    const lines = String(res.content || '')
      .split('\n')
      .filter((ln) => !keyword || ln.toLowerCase().includes(keyword));
    if (!lines.length) {
      term.innerHTML = '<div class="log-line"><span class="log-ts">--:--:--</span><span class="log-section">日志文件为空或无匹配关键字。</span></div>';
      return;
    }
    lines.forEach((ln) => appendTerminalLine(term, { ts: 'LOG', level: 'info', text: ln }));
  } catch (err) {
    appendTerminalLine(term, { ts: 'ERR', level: 'error', text: err.message });
  }
}

async function triggerServiceAction(action, only = null) {
  const term = $('#servicesTerminal');
  $('#logSourceSelect').value = '__live__';
  term.innerHTML = '';
  term.dataset.jobStatus = 'running';
  state.liveJobLines = [];
  $('#btnStartAllSvc').disabled = true;
  $('#btnStopAllSvc').disabled = true;
  try {
    const res = await api.serviceAction(action, only ? { only } : {});
    toast(`已下发任务：${res.job?.title || action}`, 'info', 2500);
    appendTerminalLine(term, { ts: '--:--:--', level: 'section', text: `正在执行：${res.job?.title || action}...` });
    if (state.closeStream) state.closeStream();
    state.closeStream = streamJob(res.job_id, {
      onLog: (entry) => {
        state.liveJobLines.push(entry);
        appendTerminalLine(term, entry);
      },
      onDone: async (done) => {
        $('#btnStartAllSvc').disabled = false;
        $('#btnStopAllSvc').disabled = false;
        term.dataset.jobStatus = done.status || 'done';
        toast(
          done.status === 'succeeded' ? '服务操作执行完成' : `服务操作完成（存在提醒：${done.error || '见日志'}）`,
          done.status === 'succeeded' ? 'ok' : 'warn',
          3800
        );
        await loadOverview({ silent: true });
        await refreshServicesAndLogs();
      },
      onError: (err) => {
        $('#btnStartAllSvc').disabled = false;
        $('#btnStopAllSvc').disabled = false;
        term.dataset.jobStatus = 'error';
        toast(err.message, 'err', 4500);
      },
    });
  } catch (err) {
    $('#btnStartAllSvc').disabled = false;
    $('#btnStopAllSvc').disabled = false;
    term.dataset.jobStatus = 'error';
    toast(err.message, 'err', 4500);
  }
}

async function handleRevealSecret(field, copy = false) {
  try {
    const res = await api.revealSecret(field);
    const val = res.value || '(空)';
    state.revealedSecrets[field] = val;
    if (field === 'astrbot_initial_password') $('#revealAstrbotVal').textContent = val;
    if (field === 'llbot_webui_token') $('#revealLlbotVal').textContent = val;
    if (copy && res.value) {
      await navigator.clipboard.writeText(res.value);
      toast('已复制到剪贴板', 'ok', 2000);
    } else {
      toast('已按需显示凭证', 'info', 2000);
    }
  } catch (err) {
    toast(err.message, 'warn');
  }
}

/* ---- Doctor Diagnostics ---- */
async function runDoctorCheck(liveApi) {
  $('#btnDoctorOffline').disabled = true;
  $('#btnDoctorOnline').disabled = true;
  $('#doctorResultList').innerHTML = '<div class="alert-box">正在运行全链路体检，请稍候...</div>';
  try {
    const res = await api.doctor({ live_api: liveApi });
    state.doctorReport = res;
    $('#docPassCount').textContent = res.counts.PASS ?? 0;
    $('#docWarnCount').textContent = res.counts.WARN ?? 0;
    $('#docFailCount').textContent = res.counts.FAIL ?? 0;
    $('#docSkipCount').textContent = res.counts.SKIP ?? 0;
    $('#btnExportDoctor').disabled = false;
    renderDoctorList();
    toast(
      `体检完成：PASS ${res.counts.PASS} · WARN ${res.counts.WARN} · FAIL ${res.counts.FAIL}`,
      res.counts.FAIL > 0 ? 'warn' : 'ok',
      3800
    );
  } catch (err) {
    $('#doctorResultList').innerHTML = `<div class="alert-box err">${esc(err.message)}</div>`;
    toast(err.message, 'err');
  } finally {
    $('#btnDoctorOffline').disabled = false;
    $('#btnDoctorOnline').disabled = false;
  }
}

function renderDoctorList() {
  const rep = state.doctorReport;
  if (!rep) return;
  const f = state.doctorFilter;
  const items = (rep.checks || []).filter((c) => f === 'ALL' || c.status === f);
  if (!items.length) {
    $('#doctorResultList').innerHTML = '<div class="alert-box">当前过滤条件下无检查项。</div>';
    return;
  }
  const pillCls = { PASS: 'ok', WARN: 'warn', FAIL: 'err', SKIP: '' };
  $('#doctorResultList').innerHTML = items
    .map(
      (c) => `
      <div class="doctor-item">
        <div><span class="pill ${pillCls[c.status] || ''}">${esc(c.status)}</span></div>
        <div>
          <div class="doctor-title">
            <span>${esc(c.name)}</span>
            <span class="pill">${esc(c.area)}</span>
          </div>
          <div class="doctor-detail">${esc(c.detail)}</div>
          ${c.fix_hint ? `<div class="doctor-hint"><strong>修复建议：</strong>${esc(c.fix_hint)}</div>` : ''}
        </div>
      </div>`
    )
    .join('');
}

/* ---- Persona Studio & Voice Clone ---- */
async function loadPersonas() {
  try {
    const res = await api.personas();
    state.personas = res.personas || [];
    if (state.personas.length && !state.personas.some((p) => p.id === state.activePersonaId)) {
      state.activePersonaId = state.personas[0].id;
    }
    renderPersonas();
  } catch (err) {
    toast(`加载人设失败：${err.message}`, 'err');
  }
}

function renderPersonas() {
  const listEl = $('#personaList');
  listEl.innerHTML = state.personas
    .map(
      (p) => `
      <button type="button" class="persona-tab ${p.id === state.activePersonaId ? 'active' : ''}" data-persona-id="${esc(p.id)}">
        <div style="font-weight:800;font-size:14px;">${esc(p.id)}</div>
        <div class="form-hint">${p.char_count} 字 · ${p.paragraph_count} 段</div>
      </button>`
    )
    .join('');

  const cur = state.personas.find((p) => p.id === state.activePersonaId);
  if (!cur) return;
  $('#personaActiveName').textContent = cur.id;
  $('#personaFileHint').textContent = cur.files?.prompt || '';
  $('#personaEditor').value = cur.system_prompt || '';
  updatePersonaCounter();

  const dialogs = Array.isArray(cur.begin_dialogs) ? cur.begin_dialogs : [];
  $('#personaDialogsPreview').innerHTML = dialogs.length
    ? dialogs
        .map((d, idx) => `<div style="margin-bottom:6px;"><strong>#${idx + 1}</strong> ${esc(typeof d === 'string' ? d : JSON.stringify(d))}</div>`)
        .join('')
    : '<span class="form-hint">该人设未配置开场示范对话。</span>';
}

function updatePersonaCounter() {
  const txt = $('#personaEditor').value;
  const paras = txt.trim() ? txt.trim().split(/\n\s*\n/).filter((x) => x.trim()).length : 0;
  $('#personaStatsPill').textContent = `${txt.length} 字 · ${paras} 段`;
}

/* ---- Analytics & Gallery ---- */
function renderAnalytics() {
  const isDemo = state.analyticsSource === 'demo';
  const activeData = isDemo ? (state.demoStats || {}) : (state.stats || {});
  const sum = activeData.summary || {};
  const timeline = activeData.timeline || [];
  const gallery = activeData.gallery || [];
  const msgs = sum.messages || {};
  const mem = sum.memory || {};
  const tokens = sum.tokens || {};
  const media = sum.media || {};

  $$('#analyticsSourceTabs .filter-tab').forEach((btn) =>
    btn.classList.toggle('active', btn.dataset.statsSource === state.analyticsSource)
  );
  $('#analyticsSourceTitle').textContent = isDemo
    ? '当前数据源：作者公开演示档案（仅参考示例，非本机数据）'
    : '当前数据源：本机实时运行目录';
  $('#analyticsSourceDesc').textContent = isDemo
    ? '展示仓库 stats/ 中的历史脱敏计数示例，用于预览运行一段时间后的图表效果'
    : '全新部署初始值均为 0；启动并聊天、生图、写入记忆后自动实时统计（不含聊天原文）';

  $('#analyticsKpiGrid').innerHTML = [
    { l: '总消息互动', v: `${(msgs.owner_to_bot || 0) + (msgs.guests_to_bot || 0) + (msgs.bot_replies || 0)}`, s: `主人 ${msgs.owner_to_bot || 0} · 访客 ${msgs.guests_to_bot || 0} · 回复 ${msgs.bot_replies || 0}` },
    { l: '知识图谱规模', v: `${mem.graph_nodes || 0} 节点`, s: `${mem.graph_edges || 0} 条边 · ${mem.memory_atoms || 0} 记忆原子` },
    { l: '输入 Token 累计', v: `${((tokens.input || 0) / 1e6).toFixed(2)}M`, s: `命中缓存 ${((tokens.cached_input || 0) / 1e6).toFixed(2)}M (${((tokens.cache_hit_rate || 0) * 100).toFixed(1)}%)` },
    { l: '多模态内容', v: `${media.tts_wav_total || 0} 语音`, s: `${media.images_generated_total || 0} 张生图 · ${(sum.qzone_posts_recent || []).length} 条说说` },
  ]
    .map((k) => `<div class="stat-tile"><div class="stat-label"><span>${esc(k.l)}</span></div><div class="stat-value">${esc(k.v)}</div><div class="stat-sub">${esc(k.s)}</div></div>`)
    .join('');

  $('#chartMemoryDesc').textContent = `${mem.episodic_documents || 0} 篇情景记忆 · ${mem.memory_atoms || 0} 记忆原子 · ${mem.graph_nodes || 0} 图谱节点 · ${mem.graph_edges || 0} 关联边`;
  $('#tokenSummaryDesc').textContent = `总调用 ${tokens.total_llm_calls || 0} 次 · 输出 ${((tokens.output || 0) / 1e3).toFixed(1)}K tokens · 缓存命中 ${((tokens.cache_hit_rate || 0) * 100).toFixed(1)}%`;

  renderMessagesChart($('#chartMessages'), timeline);
  renderMemoryDonut($('#chartMemoryDonut'), sum);
  renderModelsChart($('#chartModels'), sum);
  renderMoodsChart($('#chartMoods'), timeline);

  $('#analyticsGallery').innerHTML = gallery.length
    ? gallery
        .map(
          (g) => `
          <div class="gallery-card" data-lightbox-src="${esc(g.url)}" data-lightbox-title="${esc(g.name)}">
            <img src="${esc(g.url)}" alt="${esc(g.name)}" />
            <div class="gallery-cap"><strong>${esc(g.name)}</strong><br/>${esc(g.size_kb)} · 点击查看大图</div>
          </div>`
        )
        .join('')
    : '<div class="alert-box">本机 ComfyUI 尚未生成图片（初始为 0）。可点击上方「作者演示档案（参考）」预览示例图，或在部署 ComfyUI 后实时产出。</div>';
}

/* ---- Security & Snapshot ---- */
function renderProfileSnapshot() {
  const box = $('#profileSnapshotBox');
  if (!state.profile) {
    box.textContent = '{}';
    return;
  }
  box.textContent = JSON.stringify(state.profile, null, 2);
}

async function runSecurityScan(strict) {
  const scope = $('#scanScopeSelect').value;
  const banner = $('#scanStatusBanner');
  const term = $('#scanTerminal');
  banner.className = 'alert-box';
  banner.textContent = '正在执行敏感信息与密钥扫描...';
  term.innerHTML = '';
  try {
    const res = await api.secretScan({ strict, scope });
    if (res.clean) {
      banner.className = 'alert-box ok';
      banner.innerHTML = `<strong>扫描通过 · 0 密钥泄漏</strong>（范围：${esc(scope)} · 模式：${strict ? '严格 strict' : '标准 default'}）`;
      toast('安全扫描通过：零泄漏', 'ok');
    } else {
      banner.className = 'alert-box warn';
      banner.innerHTML = `<strong>发现潜在命中项</strong>（退出码 ${res.exit_code}），请核查下方详情：`;
      toast('扫描发现潜在命中项，请查看输出', 'warn');
    }
    String(res.output || 'CLEAN')
      .split('\n')
      .forEach((ln) => appendTerminalLine(term, { ts: 'SCAN', level: res.clean ? 'ok' : 'warn', text: ln }));
  } catch (err) {
    banner.className = 'alert-box err';
    banner.textContent = err.message;
    toast(err.message, 'err');
  }
}

/* ---- Wire DOM Events ---- */
function bindEvents() {
  // Navigation
  $('#navList').addEventListener('click', (e) => {
    const btn = e.target.closest('.nav-item');
    if (btn && btn.dataset.view) switchView(btn.dataset.view);
  });

  document.body.addEventListener('click', (e) => {
    const gotoBtn = e.target.closest('[data-goto]');
    if (gotoBtn) switchView(gotoBtn.dataset.goto);

    const svcBtn = e.target.closest('[data-svc-action]');
    if (svcBtn) {
      const act = svcBtn.dataset.svcAction;
      const name = svcBtn.dataset.svcName;
      triggerServiceAction(act, [name]);
    }

    const revealBtn = e.target.closest('[data-reveal]');
    if (revealBtn) handleRevealSecret(revealBtn.dataset.reveal, false);

    const copyRevealBtn = e.target.closest('[data-copy-reveal]');
    if (copyRevealBtn) handleRevealSecret(copyRevealBtn.dataset.copyReveal, true);

    const lb = e.target.closest('[data-lightbox-src]');
    if (lb) showPortraitLightbox(lb.dataset.lightboxSrc, lb.dataset.lightboxTitle);
  });

  // Portrait lightbox triggers
  $('#brandAvatar').addEventListener('click', () =>
    showPortraitLightbox($('#brandAvatar').src, '大肥鱼自画像')
  );
  $('#heroPortrait').addEventListener('click', () =>
    showPortraitLightbox($('#heroPortrait').src, '大肥鱼自画像（本机 ComfyUI 出图）')
  );
  $('#btnCloseModal').addEventListener('click', closeModal);
  $('#modalBackdrop').addEventListener('click', (e) => {
    if (e.target === $('#modalBackdrop')) closeModal();
  });

  // Topbar actions
  $('#btnThemeToggle').addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme');
    applyTheme(cur === 'dark' ? 'light' : 'dark');
  });
  $('#btnRefreshAll').addEventListener('click', () => loadOverview());

  // Overview buttons
  $('#btnHeroStart').addEventListener('click', () => {
    switchView('services');
    triggerServiceAction('start');
  });
  $('#btnHeroDoctor').addEventListener('click', () => {
    switchView('doctor');
    runDoctorCheck(false);
  });
  $('#btnRedetectOffline').addEventListener('click', async () => {
    toast('正在快速重新检测本机环境...', 'info', 2000);
    const res = await api.detect({ skip_network: true });
    state.env = res.env;
    renderEnvSection(state.env);
    toast('本机硬件与工具检测已更新', 'ok');
  });
  $('#btnRedetectOnline').addEventListener('click', async () => {
    toast('正在检测本机硬件与公网镜像连通性...', 'info', 2500);
    try {
      const res = await api.detect({ skip_network: false });
      state.env = res.env;
      renderEnvSection(state.env);
      toast('全量环境与网络镜像探测完成', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  });

  // Wizard
  $('#wizardStepper').addEventListener('click', (e) => {
    const tab = e.target.closest('.step-tab');
    if (tab) setWizardStep(tab.dataset.step);
  });
  $$('[data-next-step]').forEach((b) =>
    b.addEventListener('click', () => setWizardStep(b.dataset.nextStep))
  );
  $('#presetGrid').addEventListener('click', (e) => {
    const card = e.target.closest('.preset-card');
    if (card) applyPresetToForm(card.dataset.preset);
  });
  $('#cfgRuntimeDir').addEventListener('input', updateRuntimePathIndicator);
  $('#btnRunSetupConfigOnly').addEventListener('click', () => runWizardSetup('config-only'));
  $('#btnRunSetupFull').addEventListener('click', () => runWizardSetup('full'));

  // Services
  $('#btnStartAllSvc').addEventListener('click', () => triggerServiceAction('start'));
  $('#btnStopAllSvc').addEventListener('click', () => triggerServiceAction('stop'));
  $('#btnRewireAll').addEventListener('click', async () => {
    try {
      const res = await api.connect();
      const count = res.summary?.written_files?.length || 0;
      toast(`配置对齐完成：已写入/更新 ${count} 个文件`, 'ok', 3500);
      await loadOverview({ silent: true });
    } catch (err) {
      toast(err.message, 'err');
    }
  });
  $('#btnSyncPersonaQuick').addEventListener('click', async () => {
    try {
      const res = await api.syncPersona();
      toast(res.message || '已同步大肥鱼人设到数据库', 'ok', 3500);
    } catch (err) {
      toast(err.message, 'warn', 4200);
    }
  });
  $('#logSourceSelect').addEventListener('change', renderSelectedLog);
  $('#logFilterInput').addEventListener('input', renderSelectedLog);
  $('#btnReloadLogs').addEventListener('click', refreshServicesAndLogs);

  // Doctor
  $('#btnDoctorOffline').addEventListener('click', () => runDoctorCheck(false));
  $('#btnDoctorOnline').addEventListener('click', () => runDoctorCheck(true));
  $('#doctorFilterTabs').addEventListener('click', (e) => {
    const btn = e.target.closest('.filter-tab');
    if (!btn) return;
    state.doctorFilter = btn.dataset.docFilter;
    $$('#doctorFilterTabs .filter-tab').forEach((t) => t.classList.toggle('active', t === btn));
    renderDoctorList();
  });
  $('#btnExportDoctor').addEventListener('click', () => {
    if (!state.doctorReport) return;
    const blob = new Blob([JSON.stringify(state.doctorReport, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `dafeiyu-doctor-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    toast('已导出体检 JSON 报告', 'ok');
  });

  // Persona Studio & Voice Clone
  $('#personaList').addEventListener('click', (e) => {
    const tab = e.target.closest('.persona-tab');
    if (!tab) return;
    state.activePersonaId = tab.dataset.personaId;
    renderPersonas();
  });
  $('#personaEditor').addEventListener('input', updatePersonaCounter);
  $('#btnReloadPersonas').addEventListener('click', () => {
    loadPersonas();
    toast('已重新读取本地人设文件', 'info', 2000);
  });
  $('#btnSavePersona').addEventListener('click', async () => {
    try {
      const res = await api.savePersona(state.activePersonaId, {
        system_prompt: $('#personaEditor').value,
      });
      toast(res.message || '人设保存成功', 'ok');
      await loadPersonas();
    } catch (err) {
      toast(err.message, 'err');
    }
  });
  $('#btnSyncPersonaDb').addEventListener('click', async () => {
    try {
      const res = await api.syncPersona();
      toast(res.message || '人设已写入 AstrBot 数据库', 'ok');
    } catch (err) {
      toast(err.message, 'warn', 4200);
    }
  });
  $('#btnCloneVoice').addEventListener('click', async () => {
    try {
      const res = await api.cloneVoice({
        ref_audio: $('#voiceRefAudio').value,
        ref_text: $('#voiceRefText').value,
        voice_id: $('#voiceCloneId').value,
      });
      toast(res.message || '音色克隆成功并已同步配置', 'ok', 4500);
    } catch (err) {
      toast(err.message, 'err', 4500);
    }
  });

  // Analytics source toggle (live local runtime vs opt-in author demo)
  $('#analyticsSourceTabs').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-stats-source]');
    if (!btn) return;
    state.analyticsSource = btn.dataset.statsSource;
    renderAnalytics();
  });

  // Security
  $('#btnRunScanDefault').addEventListener('click', () => runSecurityScan(false));
  $('#btnRunScanStrict').addEventListener('click', () => runSecurityScan(true));
  $('#btnCopySnapshot').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('#profileSnapshotBox').textContent);
      toast('已复制脱敏 Profile JSON', 'ok', 2000);
    } catch {
      toast('剪贴板写入受限，请手动选择复制', 'warn');
    }
  });
}

/* ---- Bootstrap ---- */
async function boot() {
  initTheme();
  bindEvents();

  // Subtle quote rotation on Overview
  let qIdx = 0;
  setInterval(() => {
    qIdx = (qIdx + 1) % HERO_QUOTES.length;
    const el = $('#heroQuote');
    if (el) el.textContent = HERO_QUOTES[qIdx];
  }, 9000);

  await loadOverview({ silent: true });
  await loadPersonas();
}

boot();
