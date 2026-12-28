import Prose from './Prose';
import React, { useEffect, useState } from 'react';
import { api } from './api.js';
import { yen } from './utils.js';

export default function MonthlySettlement({ month, user, onBusyChange }) {
  const [view, setView] = useState(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api(`/settlements/monthly?month=${month}`, { signal: controller.signal })
      .then((current) => {
        if (!controller.signal.aborted) setView(current);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err.message);
      });
    return () => controller.abort();
  }, [month, reload]);

  async function changeConfirmation() {
    const locked = view.status === 'confirmed';
    const prompt = locked
      ? `${month} の精算確定を解除しますか？ 対象月のレシートを編集できるようになります。`
      : `${month} の精算額を確定しますか？ 対象月のレシートは編集できなくなります。`;
    if (!window.confirm(prompt)) return;
    setBusy(true);
    onBusyChange?.(true);
    setError('');
    setNotice('');
    try {
      const current = await api(locked ? '/settlements/unlock' : '/settlements/confirm', {
        method: 'POST',
        body: locked ? { month } : { month, calculation_token: view.calculation_token },
      });
      setView(current);
      setNotice(locked ? '精算の確定を解除しました。' : '精算額を確定しました。');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      onBusyChange?.(false);
    }
  }

  const locked = view?.status === 'confirmed';
  const names = new Map(view?.members.map((member) => [member.user_id, member.display_name]));
  return (
    <section className="panel" aria-labelledby="monthly-settlement-heading">
      <div className="section-heading">
        <h2 id="monthly-settlement-heading">この月の精算</h2>
        {view && (
          <span className={`pill ${locked ? 'success' : ''}`}>{locked ? '確定済み' : '暫定'}</span>
        )}
      </div>
      {error && (
        <div className="notice error" role="alert">
          <Prose>{error}</Prose>
          <button
            disabled={busy}
            onClick={() => {
              setView(null);
              setError('');
              setNotice('');
              setReload((n) => n + 1);
            }}
          >
            再読み込み
          </button>
        </div>
      )}
      {notice && (
        <p className="notice success" role="status">
          <Prose>{notice}</Prose>
        </p>
      )}
      {!view && !error && <p role="status">精算額を読み込んでいます…</p>}
      {view && (
        <>
          {view.payment_plan.length > 0 ? (
            <ul className="payment-plan lined-list" aria-label="精算の支払い先と金額">
              {view.payment_plan.map(({ from_user_id, to_user_id, amount_jpy }) => (
                <li key={`${from_user_id}-${to_user_id}`}>
                  <span>
                    {names.get(from_user_id)} から {names.get(to_user_id)}
                  </span>
                  <strong>{yen(amount_jpy)}</strong>
                </li>
              ))}
            </ul>
          ) : (
            view.issues.length === 0 && <p className="muted">精算の支払いはありません。</p>
          )}
          {view.issues.length > 0 && (
            <div className="notice error" role="alert">
              {view.issues.map((issue) => (
                <p key={issue}>
                  <Prose>{issue}</Prose>
                </p>
              ))}
            </div>
          )}
          {!locked && view.confirmation_blockers.length > 0 && (
            <p className="small muted">
              <Prose>
                {view.confirmation_blockers
                  .map((reason) =>
                    reason.replace(/^(この月に確認待ちのレシートが\d+件あります)$/, '$1。'),
                  )
                  .join(' / ')}
              </Prose>
            </p>
          )}
          {view.undated_receipt_count > 0 && (
            <p className="small muted">
              <Prose>{`購入日が未入力のレシートが${view.undated_receipt_count}件あります。対象月の記録か確認してください。`}</Prose>
            </p>
          )}
          {user.is_admin && (
            <div className="settlement-actions">
              <button
                className={locked ? undefined : 'primary'}
                disabled={busy || (!locked && !view.can_confirm)}
                onClick={changeConfirmation}
              >
                {locked ? '精算の確定を解除' : 'この月の精算額を確定'}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
