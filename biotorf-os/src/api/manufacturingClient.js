import { COMMS_API_URL } from './commsClient';

export async function previewProduction(payload, signal) {
  const { authHeaders } = await import('./authClient');
  const response = await fetch(COMMS_API_URL + '/api/production/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(payload),
    signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof result?.detail === 'string' ? result.detail : result?.detail?.message;
    throw new Error(detail || 'Не удалось рассчитать потребность в сырье.');
  }
  return result;
}
