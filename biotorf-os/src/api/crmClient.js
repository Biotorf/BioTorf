// Клиент CRM API бэкенда (backend/crm.py, FastAPI + SQLite).
// Двухрежимный, как commsClient/logisticsClient:
//   • бэкенд поднят  — все сотрудники работают с общей базой (state-sync);
//   • бэкенда нет    — фронтенд остаётся на localStorage (демо-режим v0.9).
import { COMMS_API_URL, checkApi } from './commsClient';

async function req(path, { binary = false, timeout = 8000, ...options } = {}) {
  const { authHeaders, authToken, rejectSession } = await import('./authClient');
  const token = authToken();
  const resp = await fetch(COMMS_API_URL + path, {
    ...options,
    headers: { ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), ...authHeaders(), ...(options.headers || {}) },
    signal: AbortSignal.timeout(timeout),
  });
  if (!resp.ok) {
    rejectSession(resp.status, token);
    const data = await resp.json().catch(() => ({}));
    const detail = typeof data.detail === 'string' ? data.detail : data.detail?.message;
    const error = new Error(`CRM API ${resp.status}: ${detail || resp.statusText}`);
    error.status = resp.status;
    throw error;
  }
  if (resp.status === 204) return null;
  return binary ? resp.blob() : resp.json();
}

export const crmApi = {
  online: () => checkApi(),
  confirmOrder: (source, id) => req(`/api/sales/${source}/${encodeURIComponent(id)}/confirm`, { method: 'POST', timeout: 15000 }),
  cancelOrder: (id) => req(`/api/sales/orders/${encodeURIComponent(id)}/cancel`, { method: 'POST', timeout: 15000 }),
  materialRequirements: () => req('/api/purchases/requirements', { cache: 'no-store', timeout: 15000 }),
  purchaseReceived: (id) => req('/api/purchases/' + encodeURIComponent(id) + '/received', { cache: 'no-store' }),
  getState: () => req('/api/crm/state', { cache: 'no-store' }),
  getOptions: () => req('/api/crm/options?includePermissions=true'),
  hideOption: (listKey, value) => req('/api/crm/options/hide', { method: 'POST', body: JSON.stringify({ listKey, value }) }),
  addOptions: (options, restore = false) => req('/api/crm/options' + (restore ? '?restore=true' : ''), { method: 'POST', body: JSON.stringify(options) }),
  putState: (payload) => req('/api/crm/state', { method: 'PUT', body: JSON.stringify(payload) }),
  seed: (payload) => req('/api/crm/seed', { method: 'POST', body: JSON.stringify(payload) }),
  list: (coll) => req(`/api/crm/${coll}`).then((r) => r.items),
  create: (coll, rec) => req(`/api/crm/${coll}`, { method: 'POST', body: JSON.stringify(rec) }),
  update: (coll, id, patch) => req(`/api/crm/${coll}/${id}`, { method: 'PUT', body: JSON.stringify(patch) }),
  remove: (coll, id, revision) => {
    const query = revision ? '?' + new URLSearchParams({ revision }) : '';
    return req(`/api/crm/${coll}/${encodeURIComponent(id)}${query}`, { method: 'DELETE' });
  },
  journeyProcess: (journeyId) => req(`/api/crm/journeys/${journeyId}/process`),
  // массовая загрузка таблицы (CSV-импорт): mode = merge | replace
  importCollection: (coll, records, mode = 'merge', manual = false) =>
    req(`/api/crm/${coll}/import`, { method: 'POST', body: JSON.stringify({ records, mode, manual }) }),
  wipeCollection: (coll) => req(`/api/crm/${coll}`, { method: 'DELETE' }),
};

export const testerApi = {
  tables: () => req('/api/tester/tables'),
  records: (table) => req('/api/tester/tables/' + encodeURIComponent(table)),
  save: (table, id, record) => req(testerRecordPath(table, id), { method: 'PUT', body: JSON.stringify(record) }),
  remove: (table, id) => req(testerRecordPath(table, id), { method: 'DELETE' }),
};

function testerRecordPath(table, id) {
  return '/api/tester/tables/' + [table, id].map(encodeURIComponent).join('/');
}

const employeeMessagesPath = '/api/employee-messages';
const employeeThread = (peer) => employeeMessagesPath + '/threads/' + encodeURIComponent(peer);
export const employeeMessagesApi = {
  people: () => req(employeeMessagesPath + '/people'),
  profile: (peer) => req(employeeMessagesPath + '/people/' + encodeURIComponent(peer)),
  attachment: (id) => req(employeeMessagesPath + '/attachments/' + encodeURIComponent(id), { binary: true }),
  attach: (peer, file, kind) => {
    const body = new FormData();
    body.append('file', file, file.name || 'voice');
    body.append('kind', kind);
    return req(employeeThread(peer) + '/attachment', { method: 'POST', body, timeout: 60000 });
  },
  unread: () => req(employeeMessagesPath + '/unread', { cache: 'no-store' }),
  edit: (id, text) => req(employeeMessagesPath + '/messages/' + encodeURIComponent(id), { method: 'PATCH', body: JSON.stringify({ text }) }),
  remove: (id) => req(employeeMessagesPath + '/messages/' + encodeURIComponent(id), { method: 'DELETE' }),
  thread: (peer, older) => req(employeeThread(peer) +
    (older ? '?' + new URLSearchParams({ before: older.createdAt, before_id: older.id }) : ''), { cache: 'no-store' }),
  send: (peer, text) => req(employeeThread(peer), { method: 'POST', body: JSON.stringify({ text }) }),
  read: (peer, ids) => req(employeeThread(peer) + '/read', { method: 'POST', body: JSON.stringify({ ids }) }),
};
