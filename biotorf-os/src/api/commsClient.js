import { reactive } from 'vue';

// Клиент бэкенда коммуникаций (backend/, FastAPI + SQLite, порт 8787).
//
// Фронтенд работает в двух режимах:
//   • бэкенд поднят  — лента «Коммуникации» синхронизируется с сервером
//     (общая база для всех сотрудников, вебхуки от Telegram/WhatsApp/телефонии);
//   • бэкенда нет    — всё остаётся локально в localStorage (демо-режим v0.9).
//
// URL бэкенда: VITE_COMMS_API из окружения сборки; если пусто — определяем по
// текущему хосту (в Docker-стеке фронт и API живут на одном origin, nginx
// проксирует /api, /webhooks, /health на backend). При npm run dev без
// явной переменной остаёмся на http://127.0.0.1:8787.
//
// Для статического хостинга (Render static-сайт), где фронт и бэк живут на
// разных доменах, есть два надёжных способа задать адрес бэкенда — оба
// срабатывают даже если переменные окружения сборки не долетели:
//   1) window.__BIOTORF_API__ — задать в index.html до загрузки бандла;
//   2) localStorage 'biotorf.api.url' — можно выставить прямо в консоли браузера.
function resolveApiUrl() {
  if (typeof window !== 'undefined') {
    const runtime = window.__BIOTORF_API__
      || (() => { try { return localStorage.getItem('biotorf.api.url'); } catch { return null; } })();
    if (runtime && /^https?:\/\//.test(runtime)) return runtime.replace(/\/+$/, '');
  }
  const configured = import.meta.env?.VITE_COMMS_API;
  if (configured) return configured;
  if (typeof window !== 'undefined' && window.location && window.location.origin
      && !window.location.origin.startsWith('file:')) {
    return window.location.origin;   // прод/докер: тот же хост, что отдаёт фронт
  }
  return 'http://127.0.0.1:8787';    // локальная разработка вразноброс
}

export const COMMS_API_URL = resolveApiUrl();

// Флаг включается после успешного /health (см. checkApi)
export const apiState = reactive({ online: false });
export function apiEnabled() {
  return apiState.online;
}

async function req(path, { signal, timeout = 8000, ...options } = {}) {
  // JWT авторизованного сотрудника (см. authClient); в DEMO-режиме пусто
  const { authHeaders, authToken, rejectSession } = await import('./authClient');
  const token = authToken();
  const resp = await fetch(COMMS_API_URL + path, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...authHeaders(), ...(options.headers || {}) },
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeout)]) : AbortSignal.timeout(timeout),
  });
  if (!resp.ok) {
    rejectSession(resp.status, token);
    const raw = await resp.text();
    let detail;
    try { detail = JSON.parse(raw).detail; } catch { /* ответ прокси может быть не JSON */ }
    const message = typeof detail === 'string' ? detail : detail?.message;
    const error = new Error(resp.status === 401 ? 'Сеанс завершился. Войдите в CRM заново.'
      : message || (resp.status === 403 ? 'У вашей роли нет доступа к этому действию.'
        : `Сервер коммуникаций ответил с ошибкой ${resp.status}.`));
    error.status = resp.status;
    error.detail = detail;
    throw error;
  }
  if (resp.status === 204) return null;
  return resp.json();
}

let healthPromise = null;
let healthCheckedAt = 0;
let healthTimer = null;
export function checkApi({ force = false } = {}) {
  if (healthPromise) return healthPromise;
  if (!force && Date.now() - healthCheckedAt < 30000) return Promise.resolve(apiState.online);
  healthPromise ??= req('/health', { cache: 'no-store' })
    .then(() => { apiState.online = true; return true; })
    .catch(() => { apiState.online = false; return false; })
    .finally(() => { healthPromise = null; healthCheckedAt = Date.now(); });
  // фоновый watchdog: если бэкенд (или telegram-worker) упал и снова поднялся,
  // лента должна «вернуться к жизни» без перезагрузки страницы — иначе
  // входящие Telegram-сообщения перестают приходить на сайт молча
  if (!healthTimer && typeof setInterval === 'function') {
    healthTimer = setInterval(() => checkApi({ force: true }), 30000);
  }
  return healthPromise;
}

// Возможности сервера (что настроено): telegramSend / whatsappSend.
// Подтягивается при синхронизации ленты; по умолчанию считаем что отправки нет.
export const caps = { telegramSend: false, telegramBot: null, whatsappSend: false, whatsappPhone: null, whatsappError: null };

export const commsApi = {
  list: (params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.set(k, v);
    });
    const qs = q.toString();
    return req('/api/comms' + (qs ? `?${qs}` : ''));
  },
  create: (entry) => req('/api/comms', { method: 'POST', body: JSON.stringify(entry) }),
  markRead: (id) => req(`/api/comms/${id}/read`, { method: 'POST' }),
  readAll: () => req('/api/comms/read-all', { method: 'POST' }),
  link: (id, farmId) => req(`/api/comms/${id}/link?farmId=${encodeURIComponent(farmId)}`, { method: 'POST' }),
  stats: () => req('/api/stats'),
  // Реальный ответ клиенту: POST /api/comms/{id}/send → sendMessage в Telegram
  send: (id, text) => req(`/api/comms/${id}/send`, { method: 'POST', body: JSON.stringify({ text }) }),
  capabilities: () => req('/api/capabilities').then((c) => Object.assign(caps, c)),
  // ── мессенджер: диалоги-чаты ────────────────────────────────────────────
  chats: (limit = 200, queue = 'all', { compact, signal } = {}) => req('/api/chat-list?' + new URLSearchParams({
    limit, queue, ...(compact ? { compact: true } : {}),
  }), { signal }),
  chat: (peerKey, { signal } = {}) => req(`/api/chat/${encodeURIComponent(peerKey)}`, { signal }),
  assignees: () => req('/api/chat-assignees'),
  updateWork: (peerKey, work) => req(`/api/chat/${encodeURIComponent(peerKey)}/work`, { method: 'PUT', body: JSON.stringify(work) }),
  createLead: (peerKey, revision) => req(`/api/chat/${encodeURIComponent(peerKey)}/lead`, { method: 'POST', body: JSON.stringify({ revision }) }),
  clientContext: (peerKey) => req(`/api/chat/${encodeURIComponent(peerKey)}/client`),
  saveClient: (peerKey, body) => req(`/api/chat/${encodeURIComponent(peerKey)}/client`, { method: 'POST', body: JSON.stringify(body) }),
  markChatRead: (peerKey, through = 0) => req(`/api/chat/${encodeURIComponent(peerKey)}/read` +
    (through > 0 ? '?' + new URLSearchParams({ through }) : ''), { method: 'POST' }),
  saveDraft: (peerKey, draft) => req(`/api/chat/${encodeURIComponent(peerKey)}/draft`, { method: 'PUT', body: JSON.stringify({ draft }) }),
  sendToChat: (peerKey, text, kind = null) => req(`/api/chat/${encodeURIComponent(peerKey)}/send`, { method: 'POST', body: JSON.stringify({ text, kind }), timeout: 30000 }),
  whatsappTemplates: () => req('/api/comms/whatsapp/templates'),
  sendWhatsAppTemplate: (entry) => req('/api/comms/whatsapp/templates/send', {
    method: 'POST', body: JSON.stringify(entry), timeout: 30000,
  }),
  startChat: (entry) => req('/api/comms/send-to', { method: 'POST', body: JSON.stringify(entry), timeout: 30000 }),
};
