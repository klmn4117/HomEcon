import React, { useEffect, useState } from 'react';
import { api } from './api.js';
import useSettingsGuard from './useSettingsGuard.js';

const empty = () => ({ name: '', sort_order: '0', is_active: true });
const ordered = (rows) => [...rows].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
export default function CategoriesSettings({ onDirtyChange, onBusyChange }) {
  const [rows, setRows] = useState(null);
  const [editor, setEditor] = useState(null);
  const [form, setForm] = useState(empty);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [reload, setReload] = useState(0);
  const [showInactive, setShowInactive] = useState(true);
  useSettingsGuard(dirty, busy, onDirtyChange, onBusyChange);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    api('/categories?include_inactive=true', { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setRows(ordered(data));
      })
      .catch((err) => {
        if (err.name !== 'AbortError') setError(err.message);
      });
    return () => controller.abort();
  }, [reload]);
  function change(key, value) {
    setForm((previous) => ({ ...previous, [key]: value }));
    setDirty(true);
    setNotice('');
  }
  function discard() {
    return !dirty || window.confirm('未保存のカテゴリ設定を破棄しますか？');
  }
  function open(row) {
    if (!discard()) return;
    setEditor(row || 'create');
    setForm(row ? { ...row, sort_order: String(row.sort_order) } : empty());
    setDirty(false);
    setError('');
    setNotice('');
  }
  function close() {
    if (discard()) {
      setEditor(null);
      setForm(empty());
      setDirty(false);
      setError('');
    }
  }
  function refresh() {
    if (discard()) {
      setEditor(null);
      setForm(empty());
      setDirty(false);
      setRows(null);
      setReload((n) => n + 1);
    }
  }
  async function submit(event) {
    event.preventDefault();
    setError('');
    setNotice('');
    const order = Number(form.sort_order),
      creating = editor === 'create';
    if (
      !form.name.trim() ||
      form.sort_order.trim() === '' ||
      !Number.isInteger(order) ||
      Math.abs(order) > 1000000
    ) {
      setError('カテゴリ名と表示順（-1000000〜1000000の整数）を確認してください。');
      return;
    }
    setBusy(true);
    try {
      const body = { name: form.name.trim(), sort_order: order };
      if (!creating) {
        body.is_active = form.is_active;
        body.expected_revision = editor.revision;
      }
      const result = await api(creating ? '/categories' : `/categories/${editor.id}`, {
        method: creating ? 'POST' : 'PATCH',
        body,
      });
      setRows((previous) =>
        ordered(
          creating
            ? [...previous, result]
            : previous.map((row) => (row.id === result.id ? result : row)),
        ),
      );
      setEditor(null);
      setForm(empty());
      setDirty(false);
      setNotice(creating ? 'カテゴリを追加しました。' : 'カテゴリ設定を保存しました。');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  const creating = editor === 'create';
  return (
    <>
      <div className="settings-toolbar">
        <p className="muted small">無効にしたカテゴリも、過去の購入記録と集計には残ります。</p>
        <button disabled={busy} onClick={refresh}>
          カテゴリを再読み込み
        </button>
      </div>
      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}
      {notice && (
        <div className="notice success" role="status">
          {notice}
        </div>
      )}
      <section className="panel management-panel">
        <div className="section-heading">
          <div>
            <h2>支出のカテゴリ</h2>
            <p className="muted small">表示順が小さいものから並びます。同じ値は登録順です。</p>
          </div>
          <button className="primary" disabled={busy || !rows} onClick={() => open(null)}>
            カテゴリを追加
          </button>
        </div>
        <label className="check-label inactive-filter">
          <input
            type="checkbox"
            checked={showInactive}
            onChange={(e) => setShowInactive(e.target.checked)}
          />
          無効なカテゴリも表示
        </label>
        {!rows && !error && (
          <p className="loading" role="status">
            カテゴリを読み込んでいます…
          </p>
        )}
        {rows && !rows.filter((row) => showInactive || row.is_active).length && (
          <p className="muted">表示するカテゴリはありません。</p>
        )}
        <div className="management-list">
          {rows
            ?.filter((row) => showInactive || row.is_active)
            .map((row) => (
              <div
                className={`management-row ${!row.is_active ? 'inactive-row' : ''}`}
                key={row.id}
              >
                <div className="management-identity">
                  <strong>{row.name}</strong>
                  <span className="small muted">表示順 {row.sort_order}</span>
                </div>
                <div className="management-badges">
                  <span className={`pill ${row.is_active ? 'success' : ''}`}>
                    {row.is_active ? '有効' : '無効'}
                  </span>
                </div>
                <button
                  disabled={busy}
                  aria-label={`${row.name}のカテゴリ設定を編集`}
                  onClick={() => open(row)}
                >
                  編集
                </button>
              </div>
            ))}
        </div>
      </section>
      {editor && (
        <form className="panel settings-editor" onSubmit={submit}>
          <div className="section-heading">
            <h2>{creating ? '新しいカテゴリ' : `${editor.name}のカテゴリ設定`}</h2>
          </div>
          <fieldset disabled={busy}>
            <div className="form-grid">
              <label>
                カテゴリ名
                <input
                  aria-label="カテゴリの名前"
                  maxLength={100}
                  value={form.name}
                  onChange={(e) => change('name', e.target.value)}
                  required
                />
              </label>
              <label>
                表示順
                <input
                  aria-label="カテゴリの表示順"
                  type="number"
                  min={-1000000}
                  max={1000000}
                  step={1}
                  value={form.sort_order}
                  onChange={(e) => change('sort_order', e.target.value)}
                  required
                />
              </label>
            </div>
            {!creating && (
              <label className="check-label settings-checks">
                <input
                  aria-label="カテゴリを有効にする"
                  type="checkbox"
                  checked={form.is_active}
                  onChange={(e) => change('is_active', e.target.checked)}
                />
                このカテゴリを有効にする
              </label>
            )}
            <p className="small muted">
              無効にすると、新しい明細の選択候補・自動分類の候補から外れます。名称変更は過去の集計にも反映されます。
            </p>
            <div className="save-actions">
              <button type="button" onClick={close}>
                キャンセル
              </button>
              <button className="primary" type="submit" disabled={!dirty}>
                {busy ? '保存中…' : creating ? 'カテゴリを登録' : 'カテゴリ設定を保存'}
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </>
  );
}
