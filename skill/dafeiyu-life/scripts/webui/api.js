/**
 * Lightweight Fetch + CSRF + SSE client for Dafeiyu Local Web Control Center.
 */

function getCsrfToken() {
  const meta = document.querySelector('meta[name="dafeiyu-csrf"]');
  return meta ? meta.getAttribute('content') || '' : '';
}

export async function apiRequest(path, { method = 'GET', body = null } = {}) {
  const headers = { Accept: 'application/json' };
  if (method !== 'GET' && method !== 'HEAD') {
    headers['Content-Type'] = 'application/json';
    headers['X-Dafeiyu-Token'] = getCsrfToken();
  }
  const resp = await fetch(path, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
    credentials: 'same-origin',
  });
  let data = null;
  try {
    data = await resp.json();
  } catch {
    data = { ok: false, error: `HTTP ${resp.status}` };
  }
  if (!resp.ok) {
    const errMsg =
      (Array.isArray(data?.errors) && data.errors.join('；')) ||
      data?.error ||
      `请求失败 (HTTP ${resp.status})`;
    const err = new Error(errMsg);
    err.status = resp.status;
    err.payload = data;
    throw err;
  }
  return data;
}

export const api = {
  overview: () => apiRequest('/api/overview'),
  detect: (opts = {}) => apiRequest('/api/detect', { method: 'POST', body: opts }),
  getProfile: (runtimeDir) =>
    apiRequest('/api/profile' + (runtimeDir ? `?runtime_dir=${encodeURIComponent(runtimeDir)}` : '')),
  saveProfile: (patch) => apiRequest('/api/profile', { method: 'POST', body: patch }),
  runSetup: (payload) => apiRequest('/api/setup', { method: 'POST', body: payload }),
  connect: (opts = {}) => apiRequest('/api/connect', { method: 'POST', body: opts }),
  services: () => apiRequest('/api/services'),
  serviceAction: (action, opts = {}) =>
    apiRequest(`/api/services/${action}`, { method: 'POST', body: opts }),
  doctor: (opts = {}) => apiRequest('/api/doctor', { method: 'POST', body: opts }),
  logs: (file, tail = 220) =>
    apiRequest('/api/logs' + (file ? `?file=${encodeURIComponent(file)}&tail=${tail}` : '')),
  job: (jobId) => apiRequest(`/api/jobs/${encodeURIComponent(jobId)}`),
  personas: () => apiRequest('/api/personas'),
  savePersona: (name, payload) =>
    apiRequest(`/api/personas/${encodeURIComponent(name)}`, { method: 'PUT', body: payload }),
  syncPersona: () => apiRequest('/api/personas/sync', { method: 'POST', body: {} }),
  cloneVoice: (payload) => apiRequest('/api/voice/clone', { method: 'POST', body: payload }),
  stats: () => apiRequest('/api/stats'),
  secretScan: (opts = {}) => apiRequest('/api/security/scan', { method: 'POST', body: opts }),
  revealSecret: (field) => apiRequest('/api/secrets/reveal', { method: 'POST', body: { field } }),
};

/**
 * Subscribe to a background job's SSE stream.
 */
export function streamJob(jobId, { onLog, onStep, onDone, onError } = {}) {
  const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/stream`);
  let finished = false;
  let seenCount = 0;
  let pollTimer = null;

  const stopAll = () => {
    finished = true;
    es.close();
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  };

  const startFallbackPoll = () => {
    if (finished || pollTimer) return;
    pollTimer = setInterval(async () => {
      if (finished) return;
      try {
        const res = await api.job(jobId);
        const j = res?.job;
        if (!j) return;
        if (onStep) onStep({ step_label: j.step_label, progress: j.progress });
        const lines = Array.isArray(j.lines) ? j.lines : [];
        if (lines.length > seenCount) {
          lines.slice(seenCount).forEach((entry) => onLog && onLog(entry));
          seenCount = lines.length;
        }
        if (j.status !== 'running') {
          stopAll();
          if (onDone) onDone(j);
        }
      } catch (err) {
        stopAll();
        if (onError) onError(err);
      }
    }, 1500);
  };

  es.addEventListener('log', (ev) => {
    try {
      const entry = JSON.parse(ev.data);
      seenCount += 1;
      if (onLog) onLog(entry);
    } catch {
      // ignore malformed chunk
    }
  });

  es.addEventListener('step', (ev) => {
    try {
      const data = JSON.parse(ev.data);
      if (onStep) onStep(data);
    } catch {
      // ignore
    }
  });

  es.addEventListener('done', (ev) => {
    stopAll();
    try {
      const data = JSON.parse(ev.data);
      if (onDone) onDone(data);
    } catch {
      if (onDone) onDone({});
    }
  });

  es.onerror = () => {
    if (!finished) {
      es.close();
      startFallbackPoll();
    }
  };

  return stopAll;
}
