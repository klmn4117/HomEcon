import Prose from './Prose';
import React, { useState } from 'react';
import { api } from './api.js';
import { yen } from './utils.js';
import useSettingsGuard from './useSettingsGuard.js';

export default function DeleteReceipt({
  headingRef,
  receipt,
  dirty,
  onCancel,
  onDeleted,
  onBusyChange,
  onReload,
}) {
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useSettingsGuard(false, busy, undefined, onBusyChange);
  async function remove() {
    if (!acknowledged || busy) return;
    setBusy(true);
    setError('');
    try {
      await api(
        `/receipts/${receipt.id}?expected_revision=${encodeURIComponent(receipt.revision)}`,
        { method: 'DELETE' },
      );
      onDeleted();
    } catch (err) {
      setAcknowledged(false);
      setError(`削除できませんでした。${err.message}`);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel delete-panel" role="region" aria-label="レシート削除の確認">
      <h2 className="form-scroll-target" ref={headingRef} tabIndex={-1}>
        このレシートを削除しますか？
      </h2>
      <dl className="delete-summary">
        <dt>対象</dt>
        <dd>
          レシート #{receipt.id} · {receipt.status === 'confirmed' ? '確定済み' : '下書き'}
        </dd>
        <dt>購入日</dt>
        <dd>{receipt.purchase_date || '未入力'}</dd>
        <dt>店舗</dt>
        <dd>{receipt.store_name || '未入力'}</dd>
        <dt>合計</dt>
        <dd>{receipt.total_jpy === null ? '未入力' : yen(receipt.total_jpy)}</dd>
      </dl>
      <p>
        <Prose>
          明細・支払記録・元画像も削除されます。確定済みの支出は月次集計と未確定の精算計算から除かれます。この操作は元に戻せません。
        </Prose>
      </p>
      {dirty && (
        <p className="notice warning">
          <Prose>未保存の変更も破棄されます。上の対象は保存済みの内容です。</Prose>
        </p>
      )}
      {error && (
        <div className="notice error" role="alert">
          <Prose>{error}</Prose>
          <button type="button" disabled={busy} onClick={onReload}>
            最新情報を読み直す
          </button>
        </div>
      )}
      <fieldset disabled={busy}>
        <label className="check-label">
          <input
            type="checkbox"
            checked={acknowledged}
            onChange={(e) => setAcknowledged(e.target.checked)}
          />
          <Prose>元画像と明細を含めて削除し、元に戻せないことを確認しました</Prose>
        </label>
        <div className="save-actions">
          <button type="button" onClick={onCancel}>
            削除をやめる
          </button>
          <button type="button" className="danger" disabled={!acknowledged} onClick={remove}>
            {busy ? '削除中…' : 'このレシートを削除'}
          </button>
        </div>
      </fieldset>
    </section>
  );
}
