import { COMMS_API_URL } from './commsClient';

async function request(options = {}, path = '', expectLedger = true) {
  const { authHeaders, authToken, rejectSession } = await import('./authClient');
  const token = authToken();
  const response = await fetch(COMMS_API_URL + '/api/inventory' + path, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    signal: AbortSignal.timeout(8000),
  });
  rejectSession(response.status, token);
  const data = await response.json().catch(() => null);
  if (response.status === 404 || response.status === 405 ||
      (expectLedger && response.ok && (!Array.isArray(data?.balances) || !Array.isArray(data?.events)))) {
    throw Object.assign(new Error('Сервер не предоставил складской журнал.'), { inventoryUnavailable: true });
  }
  if (!response.ok) {
    const detail = typeof data?.detail === 'string'
      ? data.detail
      : Array.isArray(data?.detail)
        ? data.detail.map((error) => error.msg).join('; ')
        : data?.detail?.message;
    throw new Error(detail || `Не удалось выполнить запрос к складу (HTTP ${response.status}).`);
  }
  return data;
}

export const inventoryApi = {
  list: () => request(),
  reserveOrder: (id) => request({ method: 'POST' }, '/reserve/orders/' + encodeURIComponent(id), false),
  initializeValuation: (body) => request({ method: 'POST', body: JSON.stringify(body) }, '/valuation'),
  post: (event) => request({ method: 'POST', body: JSON.stringify(event) }),
};

export async function listStockMovements(offset, limit = 150) {
  const { authHeaders, authToken, rejectSession } = await import('./authClient');
  const token = authToken();
  const query = new URLSearchParams({ offset, limit });
  const response = await fetch(COMMS_API_URL + '/api/inventory/movements?' + query, {
    headers: authHeaders(),
    signal: AbortSignal.timeout(8000),
  });
  rejectSession(response.status, token);
  if (!response.ok) throw new Error('Не удалось загрузить предыдущие складские движения.');
  return response.json();
}

export async function conductShipment(collection, id) {
  const { authHeaders, authToken, rejectSession } = await import('./authClient');
  const token = authToken();
  const path = [collection, id].map(encodeURIComponent).join('/');
  const response = await fetch(COMMS_API_URL + '/api/inventory/dispatch/' + path, {
    method: 'POST',
    headers: authHeaders(),
    signal: AbortSignal.timeout(15000),
  });
  rejectSession(response.status, token);
  const answer = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof answer?.detail === 'string'
    ? answer.detail : `Не удалось провести отгрузку (HTTP ${response.status}).`);
  return answer;
}
