import Prose from './Prose';
import useFormScroll from './useFormScroll.js';
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import CalendarField from './CalendarField.jsx';
import { api, getToken, setToken } from './api.js';
import { currentMonth, yen } from './utils.js';
import { isMonth, readView, restoreViewScroll, writeView } from './viewState.js';
import Review from './Review.jsx';
import ReceiptCamera from './ReceiptCamera.jsx';
import Settlement from './Settlement.jsx';
import AdminSettings from './AdminSettings.jsx';
import PasswordSettings from './PasswordSettings.jsx';
import './settlement.css';

function Mark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <path d="M5 6h14v14H5zM8 3v6m8-6v6M8 13h3m2 0h3m-8 4h3" />
      </svg>
    </span>
  );
}
function ErrorBox({ children }) {
  return (
    children && (
      <div className="notice error" role="alert">
        <Prose>{children}</Prose>
      </div>
    )
  );
}

function Login({ onLogin, notice }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault();
    setError('');
    setBusy(true);
    const form = new FormData(event.currentTarget);
    try {
      const result = await api('/auth/login', { method: 'POST', body: Object.fromEntries(form) });
      setToken(result.access_token);
      onLogin(await api('/auth/me'));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="login-page">
      <section className="login-card">
        <div className="brand">
          <Mark />
          <span>うち勘定</span>
        </div>
        <h1>おかえりなさい。</h1>
        {notice && (
          <div className="notice success" role="status">
            <Prose>{notice}</Prose>
          </div>
        )}
        <form onSubmit={submit}>
          <label>
            ユーザー名
            <input name="username" autoComplete="username" required autoFocus />
          </label>
          <label>
            パスワード
            <input name="password" type="password" autoComplete="current-password" required />
          </label>
          <ErrorBox>{error}</ErrorBox>
          <button className="primary wide" disabled={busy}>
            {busy ? 'ログイン中…' : 'ログイン'}
          </button>
        </form>
      </section>
    </main>
  );
}

function Dashboard({ month, user, onBusyChange, onDrilldown, refresh }) {
  const [state, setState] = useState({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    setState({ loading: true });
    api(`/reports/monthly?month=${month}`, { signal: controller.signal })
      .then((data) => setState({ data }))
      .catch((err) => {
        if (err.name !== 'AbortError') setState({ error: err.message });
      });
    return () => controller.abort();
  }, [month, refresh]);
  if (state.loading)
    return (
      <p className="loading" role="status">
        集計を読み込んでいます…
      </p>
    );
  if (state.error) return <ErrorBox>{state.error}</ErrorBox>;
  const report = state.data;
  const categorySubtotal = report.categories.reduce((sum, row) => sum + row.amount_jpy, 0);
  return (
    <>
      <section className="total-card" aria-label="共同支出">
        <span className="eyebrow">共同支出</span>
        <div className="total-amount">
          <span>{yen(report.total_jpy)}</span>
          {Number.isFinite(report.difference_jpy) && (
            <span
              className="total-comparison"
              title={`${report.previous_month}の共同支出 ${yen(report.previous_total_jpy)}`}
            >
              （前月比 {report.difference_jpy > 0 ? '+' : ''}
              {yen(report.difference_jpy)}）
            </span>
          )}
        </div>
        <div className="total-meta">
          <span>確定済み {report.receipt_count} 件</span>
          <span>{report.wallet_mode === 'single' ? '共通財布' : '別財布'}</span>
        </div>
      </section>
      <section className="panel category-panel">
        <div className="section-heading">
          <h2>カテゴリごとの支出</h2>
        </div>
        {report.categories.length === 0 ? (
          <div className="empty">
            <strong>確定済みの共同支出はありません。</strong>
          </div>
        ) : (
          <>
            <div className="category-list" aria-label="カテゴリ別支出の横棒グラフ">
              {report.categories.map((row) => {
                const share =
                  categorySubtotal > 0 ? (row.amount_jpy / categorySubtotal) * 100 : null;
                return (
                  <button
                    className="category-row"
                    key={row.category_id}
                    onClick={() => onDrilldown(row)}
                  >
                    <span className="category-name">
                      {row.name}
                      {!row.is_active && <span className="small muted">（無効）</span>}
                    </span>
                    <span className="category-figures">
                      <strong>{yen(row.amount_jpy)}</strong>
                      <span
                        className="category-share small muted"
                        title="カテゴリ明細小計に対する割合"
                      >
                        {share === null ? '—' : `${share.toFixed(1)}%`}
                      </span>
                    </span>
                    <span className="bar-track" aria-hidden="true">
                      <span style={{ width: `${Math.max(0, Math.min(100, share ?? 0))}%` }} />
                    </span>
                  </button>
                );
              })}
            </div>
          </>
        )}
        <div className="adjustment-row">
          <span>値引き・税などの調整</span>
          <strong>{yen(report.adjustment_jpy)}</strong>
        </div>
      </section>
      <section className="panel">
        <h2>支払者ごとの支出</h2>
        {report.wallet_mode === 'single' && <p className="small muted">個人支出のみ</p>}
        <div className="payer-list lined-list">
          {report.payments.map((row) => (
            <PaymentRow
              key={row.user_id}
              name={row.display_name}
              total={row.amount_jpy}
              personal={report.wallet_mode === 'multiple' ? row.personal_jpy : 0}
            />
          ))}
          {report.unassigned_total_jpy > 0 && (
            <PaymentRow
              name="支払者未記録"
              total={report.unassigned_total_jpy}
              personal={report.wallet_mode === 'multiple' ? report.unassigned_personal_jpy : 0}
            />
          )}
        </div>
        {!report.payments.length && !report.unassigned_total_jpy && (
          <p className="muted">
            {report.wallet_mode === 'single' ? '個人支出はありません。' : '支払記録はありません。'}
          </p>
        )}
      </section>
      {report.wallet_mode === 'multiple' && (
        <Settlement key={month} month={month} user={user} onBusyChange={onBusyChange} />
      )}
    </>
  );
}

function PaymentRow({ name, total, personal }) {
  return (
    <div className="adjustment-row payer-row">
      <span>{name}</span>
      <div className="payer-amount">
        <strong>{yen(total)}</strong>
        {personal > 0 && <span className="small muted">（うち個人支出 {yen(personal)}）</span>}
      </div>
    </div>
  );
}

function History({ filter, onOpen, refresh, status, setStatus, offset, setOffset }) {
  const [state, setState] = useState({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ limit: '20', offset: String(offset) });
    if (filter) {
      query.set('month', filter.month);
      query.set('category_id', filter.category_id);
    }
    if (status) query.set('status', status);
    setState({ loading: true });
    api(`/receipts?${query}`, { signal: controller.signal })
      .then((rows) => setState({ rows }))
      .catch((err) => {
        if (err.name !== 'AbortError') setState({ error: err.message });
      });
    return () => controller.abort();
  }, [filter, status, offset, refresh]);
  return (
    <section className="panel history-panel">
      <div className="section-heading">
        <label className="inline-label">
          表示
          <select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">すべて</option>
            <option value="draft">確認待ち</option>
            <option value="confirmed">確定済み</option>
          </select>
        </label>
      </div>
      {state.loading && (
        <p className="loading" role="status">
          一覧を読み込んでいます…
        </p>
      )}
      <ErrorBox>{state.error}</ErrorBox>
      {state.rows?.length === 0 && (
        <div className="empty">
          <strong>該当するレシートはありません。</strong>
        </div>
      )}
      <div className="receipt-list">
        {state.rows?.map((row) => (
          <button className="receipt-row" key={row.id} onClick={() => onOpen(row.id)}>
            <span className="receipt-icon" aria-hidden="true">
              ▤
            </span>
            <span className="receipt-summary">
              <strong>{row.store_name || '店舗名を確認してください'}</strong>
              <span className="small muted">
                {row.purchase_date || '購入日未入力'} · #{row.id}
              </span>
            </span>
            <span className="receipt-value">
              <strong>{row.total_jpy === null ? '金額未入力' : yen(row.total_jpy)}</strong>
              <span className={`pill ${row.status === 'confirmed' ? 'success' : ''}`}>
                {row.status === 'confirmed'
                  ? '確定済み'
                  : row.ocr_status === 'processing' || row.ocr_status === 'pending'
                    ? '読取中'
                    : '確認待ち'}
              </span>
            </span>
          </button>
        ))}
      </div>
      <div className="pagination">
        <button
          disabled={!offset || state.loading}
          onClick={() => setOffset(Math.max(0, offset - 20))}
        >
          前の20件
        </button>
        <span className="small muted">{offset + 1}件目から表示</span>
        <button
          disabled={!state.rows || state.rows.length < 20}
          onClick={() => setOffset(offset + 20)}
        >
          次の20件
        </button>
      </div>
    </section>
  );
}

function ReceiptUpload({ disabled, uploading, onUpload, onManual }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef(null);
  const options = useRef(null);
  const uploadMenu = useRef(null);
  const imageTypes = 'image/jpeg,image/png,image/webp';

  const closePicker = useCallback(() => {
    setOpen(false);
    trigger.current?.focus();
  }, []);

  useEffect(() => {
    const element = options.current;
    element.addEventListener('cancel', closePicker);
    return () => element.removeEventListener('cancel', closePicker);
  }, [closePicker]);

  useEffect(() => {
    if (!open) return;
    // A touch can blur the trigger before click, without focusing the tapped control.
    function dismissOutside(event) {
      if (!uploadMenu.current?.contains(event.target)) setOpen(false);
    }
    document.addEventListener('pointerdown', dismissOutside, true);
    document.addEventListener('focusin', dismissOutside);
    return () => {
      document.removeEventListener('pointerdown', dismissOutside, true);
      document.removeEventListener('focusin', dismissOutside);
    };
  }, [open]);

  return (
    <div
      ref={uploadMenu}
      className="receipt-upload"
      onKeyDown={(event) => {
        if (open && event.key === 'Escape') {
          event.stopPropagation();
          closePicker();
        }
      }}
    >
      <button
        ref={trigger}
        className="primary"
        disabled={disabled}
        aria-expanded={open && !disabled}
        aria-controls="receipt-upload-options"
        onClick={() => {
          trigger.current.focus();
          setOpen((expanded) => !expanded);
        }}
      >
        {uploading ? '画像を登録中…' : '＋ レシートを登録'}
      </button>
      <div
        ref={options}
        id="receipt-upload-options"
        className="receipt-upload-options"
        hidden={!open || disabled}
      >
        <ReceiptCamera closeMenu={closePicker} onPhoto={onUpload} />
        <label className="receipt-upload-option">
          <span>画像を選ぶ</span>
          <input
            type="file"
            accept={imageTypes}
            disabled={disabled}
            onChange={(event) => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = '';
              closePicker();
              if (file) onUpload(file);
            }}
          />
        </label>
        <button
          type="button"
          disabled={disabled}
          onClick={() => {
            closePicker();
            onManual();
          }}
        >
          画像なしで手入力
        </button>
      </div>
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState(null);
  const [starting, setStarting] = useState(Boolean(getToken()));
  const [page, setPage] = useState('dashboard');
  const [settingsTab, setSettingsTab] = useState('users');
  const [historyStatus, setHistoryStatus] = useState('');
  const [historyOffset, setHistoryOffset] = useState(0);
  const pendingScroll = useRef(0);
  const navigation = useRef(null);
  const showNavigation = !starting && Boolean(user);
  useLayoutEffect(() => {
    const bar = navigation.current;
    if (!showNavigation || !bar) return;
    const root = document.documentElement;
    const measure = () => root.style.setProperty('--app-nav-height', bar.offsetHeight + 'px');
    measure();
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null;
    observer?.observe(bar);
    return () => {
      observer?.disconnect();
      root.style.removeProperty('--app-nav-height');
    };
  }, [showNavigation]);
  const [formHeading, revealForm] = useFormScroll();
  const [month, setMonth] = useState(currentMonth);
  const [filter, setFilter] = useState(null);
  const [receiptId, setReceiptId] = useState(null);
  const [reviewDirty, setReviewDirty] = useState(false);
  const [screenBusy, setScreenBusy] = useState(false);
  const [loginNotice, setLoginNotice] = useState('');
  const [actionNotice, setActionNotice] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    if (getToken())
      api('/auth/me', { signal: controller.signal })
        .then((profile) => {
          if (controller.signal.aborted) return;
          const saved = readView(profile.id);
          if (saved) {
            setPage(saved.page);
            setMonth(saved.month);
            setSettingsTab(saved.settingsTab);
            setHistoryStatus(saved.historyStatus);
            setHistoryOffset(saved.historyOffset);
            setFilter(saved.filter);
            setReceiptId(saved.receiptId);
            pendingScroll.current = saved.scrollY;
          }
          setUser(profile);
        })
        .catch(() => setToken(null))
        .finally(() => setStarting(false));
    const logout = () => {
      resetView();
      setReviewDirty(false);
      setScreenBusy(false);
      setLoginNotice(
        'ログインの有効期限が切れたか、アカウントが変更されました。ログインし直してください。',
      );
      setUser(null);
      setReceiptId(null);
      setPage('dashboard');
      setFilter(null);
      setActionNotice('');
    };
    window.addEventListener('auth-expired', logout);
    return () => {
      controller.abort();
      window.removeEventListener('auth-expired', logout);
    };
  }, []);
  useEffect(() => {
    if (!user) return;
    function persist() {
      writeView({
        userId: user.id,
        page,
        month,
        settingsTab,
        receiptId: Number.isSafeInteger(receiptId) ? receiptId : null,
        filter,
        historyStatus,
        historyOffset,
        scrollY: receiptId === 'manual' ? 0 : window.scrollY,
      });
    }
    function onHidden() {
      if (document.visibilityState === 'hidden') persist();
    }
    window.addEventListener('pagehide', persist);
    document.addEventListener('visibilitychange', onHidden);
    return () => {
      window.removeEventListener('pagehide', persist);
      document.removeEventListener('visibilitychange', onHidden);
    };
  }, [user, page, month, settingsTab, receiptId, filter, historyStatus, historyOffset]);
  useEffect(() => {
    if (!user) return;
    const target = pendingScroll.current;
    pendingScroll.current = 0;
    return restoreViewScroll(target);
  }, [user?.id, page, receiptId, settingsTab]);
  function resetView() {
    writeView(null);
    setSettingsTab('users');
    setMonth(currentMonth());
    setHistoryStatus('');
    setHistoryOffset(0);
  }
  function changeHistoryFilter(next) {
    setFilter(next);
    setHistoryStatus(next ? 'confirmed' : '');
    setHistoryOffset(0);
  }
  function navigate(target) {
    if (reviewDirty && !window.confirm('未保存の変更を破棄して移動しますか？')) return;
    setReceiptId(null);
    setReviewDirty(false);
    setPage(target);
    if (target === 'account') revealForm();
    else if ((target !== page || receiptId !== null) && window.scrollY > 0) {
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
    changeHistoryFilter(null);
    setError('');
    setActionNotice('');
  }
  function changeMonth(next, hasUnsavedChanges = reviewDirty) {
    if (!isMonth(next) || next === month) return;
    if (hasUnsavedChanges && !window.confirm('未保存の変更を破棄して月を切り替えますか？')) return;
    setMonth(next);
  }
  function startManual() {
    if (receiptId === 'manual') return;
    if (reviewDirty && !window.confirm('別のレシートを登録します。未保存の変更は破棄されます。'))
      return;
    setError('');
    setActionNotice('');
    setReviewDirty(false);
    setReceiptId('manual');
    revealForm();
    setPage('history');
    changeHistoryFilter(null);
  }
  async function upload(file) {
    if (reviewDirty && !window.confirm('別のレシートを登録します。未保存の変更は破棄されます。'))
      return;
    if (file.size > 10 * 1024 * 1024) {
      setError('画像は10MiB以下にしてください。');
      return;
    }
    const form = new FormData();
    form.append('image', file);
    setUploading(true);
    setError('');
    try {
      const row = await api('/receipts', { method: 'POST', body: form });
      setReceiptId(row.id);
      revealForm();
      setReviewDirty(false);
      setPage('history');
      changeHistoryFilter(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  }
  if (starting)
    return (
      <main className="loading" role="status">
        ログイン情報を確認しています…
      </main>
    );
  if (!user)
    return (
      <Login
        notice={loginNotice}
        onLogin={(profile) => {
          setLoginNotice('');
          setUser(profile);
        }}
      />
    );
  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="header-inner">
          <div className="brand">
            <Mark />
            <span>うち勘定</span>
          </div>
          <div className="account">
            <span className="small">{user.display_name}</span>
            <button
              disabled={screenBusy}
              aria-label="アカウントのパスワード変更"
              onClick={() => navigate('account')}
            >
              アカウント
            </button>
            <button
              disabled={screenBusy}
              onClick={() => {
                if (reviewDirty && !window.confirm('未保存の変更を破棄してログアウトしますか？'))
                  return;
                setActionNotice('');
                resetView();
                setToken(null);
                setUser(null);
                setReceiptId(null);
                setReviewDirty(false);
                setPage('dashboard');
              }}
            >
              ログアウト
            </button>
          </div>
        </div>
      </header>
      <div className="app-navigation" ref={navigation}>
        <div className="header-inner header-navigation">
          <nav aria-label="メインメニュー">
            <button
              className={page === 'dashboard' ? 'active' : ''}
              disabled={screenBusy}
              onClick={() => navigate('dashboard')}
            >
              月次集計
            </button>
            <button
              className={page === 'history' ? 'active' : ''}
              disabled={screenBusy}
              onClick={() => navigate('history')}
            >
              レシート
            </button>
            <button
              className={page === 'settings' ? 'active' : ''}
              disabled={screenBusy}
              onClick={() => navigate('settings')}
            >
              設定
            </button>
          </nav>
          <div className="header-receipt-action">
            <ReceiptUpload
              disabled={uploading || screenBusy}
              uploading={uploading}
              onUpload={upload}
              onManual={startManual}
            />
          </div>
        </div>
      </div>
      <main className="main-content">
        <h1
          className={receiptId === null ? 'visually-hidden' : 'page-heading form-scroll-target'}
          ref={receiptId === null ? null : formHeading}
          tabIndex={receiptId === null ? undefined : -1}
        >
          {receiptId !== null
            ? receiptId === 'manual'
              ? '画像なしで手入力'
              : 'レシートの確認'
            : page === 'dashboard'
              ? '月次集計'
              : page === 'settings'
                ? '設定'
                : page === 'account'
                  ? 'パスワード変更'
                  : 'レシート'}
        </h1>
        {receiptId === null && page === 'dashboard' && (
          <div className="dashboard-toolbar">
            <label className="month-picker">
              表示月
              <CalendarField
                aria-label="表示月"
                disabled={screenBusy}
                type="month"
                min="0001-01"
                max="9998-12"
                value={month}
                onChange={(e) => changeMonth(e.target.value)}
              />
            </label>
          </div>
        )}
        <ErrorBox>{error}</ErrorBox>
        {actionNotice && (
          <div className="notice success" role="status">
            <Prose>{actionNotice}</Prose>
          </div>
        )}
        {receiptId !== null ? (
          <Review
            key={receiptId}
            id={receiptId === 'manual' ? null : receiptId}
            user={user}
            onCreated={(row) => {
              setReviewDirty(false);
              setReceiptId(row.id);
              setActionNotice(
                row.status === 'confirmed'
                  ? '確定しました。月次集計に反映されました。'
                  : '下書きを保存しました。',
              );
            }}
            onBusyChange={setScreenBusy}
            onDeleted={() => {
              setReceiptId(null);
              setReviewDirty(false);
              setScreenBusy(false);
              setRefresh((n) => n + 1);
              setPage('history');
              setActionNotice('レシートを削除しました。集計にも反映されます。');
            }}
            onDirtyChange={setReviewDirty}
            onClose={() => {
              setReceiptId(null);
              setReviewDirty(false);
              setRefresh((n) => n + 1);
            }}
          />
        ) : page === 'account' ? (
          <PasswordSettings
            headingRef={formHeading}
            onDirtyChange={setReviewDirty}
            onBusyChange={setScreenBusy}
            onChanged={() => {
              resetView();
              setToken(null);
              setUser(null);
              setReceiptId(null);
              setReviewDirty(false);
              setScreenBusy(false);
              setPage('dashboard');
              setLoginNotice('パスワードを変更しました。新しいパスワードでログインしてください。');
            }}
          />
        ) : page === 'settings' ? (
          <AdminSettings
            month={month}
            initialTab={settingsTab}
            onTabChange={setSettingsTab}
            onMonthChange={changeMonth}
            user={user}
            onProfileChange={setUser}
            onDirtyChange={setReviewDirty}
            onBusyChange={setScreenBusy}
          />
        ) : page === 'dashboard' ? (
          <Dashboard
            month={month}
            user={user}
            onBusyChange={setScreenBusy}
            refresh={refresh}
            onDrilldown={(row) => {
              changeHistoryFilter({ ...row, month });
              setPage('history');
            }}
          />
        ) : (
          <>
            {filter && (
              <div className="filter-note">
                <span>
                  {filter.month} · <strong>{filter.name}のレシート</strong>
                </span>
                <button onClick={() => changeHistoryFilter(null)}>絞り込みを解除</button>
              </div>
            )}
            <History
              filter={filter}
              refresh={refresh}
              onOpen={(id) => {
                setReceiptId(id);
                revealForm();
              }}
              status={historyStatus}
              setStatus={setHistoryStatus}
              offset={historyOffset}
              setOffset={setHistoryOffset}
            />
          </>
        )}
        <footer className="app-footer">うち勘定</footer>
      </main>
    </div>
  );
}
