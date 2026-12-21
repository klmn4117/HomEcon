const key = 'household-view';
const pages = new Set(['dashboard', 'history', 'settings', 'account']);
const historyStatuses = new Set(['', 'draft', 'confirmed']);
export const isMonth = (value) =>
  typeof value === 'string' &&
  /^\d{4}-(0[1-9]|1[0-2])$/.test(value) &&
  value >= '0001-01' &&
  value <= '9998-12';

export function readView(userId) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key));
    if (!saved || saved.userId !== userId || !pages.has(saved.page) || !isMonth(saved.month)) {
      return null;
    }
    const filter = saved.filter;
    return {
      page: saved.page,
      month: saved.month,
      settingsTab: saved.settingsTab === 'categories' ? 'categories' : 'users',
      receiptId:
        saved.page === 'history' && Number.isSafeInteger(saved.receiptId) && saved.receiptId > 0
          ? saved.receiptId
          : null,
      filter:
        saved.page === 'history' &&
        isMonth(filter?.month) &&
        Number.isSafeInteger(filter.category_id) &&
        filter.category_id > 0 &&
        typeof filter.name === 'string'
          ? filter
          : null,
      historyStatus: historyStatuses.has(saved.historyStatus) ? saved.historyStatus : '',
      historyOffset:
        Number.isSafeInteger(saved.historyOffset) && saved.historyOffset >= 0
          ? saved.historyOffset
          : 0,
      scrollY: Number.isFinite(saved.scrollY) ? Math.max(0, saved.scrollY) : 0,
    };
  } catch {
    return null;
  }
}

export function writeView(view) {
  try {
    if (view) sessionStorage.setItem(key, JSON.stringify(view));
    else sessionStorage.removeItem(key);
  } catch {
    // Navigation still works in browsers with storage disabled.
  }
}

export function restoreViewScroll(target) {
  if (!target) return;
  const events = ['wheel', 'touchstart', 'pointerdown', 'keydown'];
  const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(restore) : null;
  const timer = window.setTimeout(stop, 2500);
  for (const event of events) window.addEventListener(event, stop, { passive: true });
  observer?.observe(document.body);
  restore();
  function restore() {
    const bottom = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    window.scrollTo({ top: Math.min(target, bottom), behavior: 'instant' });
    if (bottom >= target) stop();
  }
  function stop() {
    observer?.disconnect();
    window.clearTimeout(timer);
    for (const event of events) window.removeEventListener(event, stop);
  }
  return stop;
}
