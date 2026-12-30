export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export function getToken() {
  return sessionStorage.getItem('household-token');
}
export function setToken(token) {
  if (token) sessionStorage.setItem('household-token', token);
  else sessionStorage.removeItem('household-token');
}

export async function api(path, { method = 'GET', body, signal, blob = false } = {}) {
  const headers = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body && !(body instanceof FormData)) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {
    method,
    cache: 'no-store',
    headers,
    signal,
    body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    if (response.status === 401 && path !== '/auth/login') {
      setToken(null);
      window.dispatchEvent(new Event('auth-expired'));
    }
    const result = await response.json().catch(() => ({}));
    const message =
      typeof result.detail === 'string'
        ? result.detail
        : Array.isArray(result.detail)
          ? result.detail.map((item) => item.msg).join(' / ')
          : '処理できませんでした。接続を確認してもう一度お試しください。';
    throw new ApiError(message, response.status);
  }
  return response.status === 204 ? null : blob ? response.blob() : response.json();
}
