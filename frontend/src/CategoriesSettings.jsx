import Prose from './Prose';
import React, { useEffect, useState } from 'react';
import { api } from './api.js';
import useSettingsGuard from './useSettingsGuard.js';
import useCreateFormScroll from './useCreateFormScroll.js';

const empty = (sortOrder = 0) => ({
  name: '',
  sort_order: String(sortOrder),
  is_active: true,
  include_in_settlement: true,
});
const ordered = (rows) =>
  [...rows].sort(
    (a, b) =>
      Number(a.sort_order < 0) - Number(b.sort_order < 0) ||
      a.sort_order - b.sort_order ||
      a.id - b.id,
  );
export default function CategoriesSettings({ onDirtyChange, onBusyChange }) {
  const [rows, setRows] = useState(null);
  const [editor, setEditor] = useState(null);
  const [createHeading, revealCreateForm] = useCreateFormScroll();
  const [form, setForm] = useState(() => empty());
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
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
  }, []);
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
    if (!row) revealCreateForm();
    const last = rows?.filter((row) => row.sort_order >= 0).at(-1);
    setForm(
      row
        ? {
            ...row,
            sort_order: String(row.sort_order),
            include_in_settlement: row.include_in_settlement !== false,
          }
        : empty(last ? Math.min(last.sort_order + 1, 1000000) : 0),
    );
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
      const body = {
        name: form.name.trim(),
        sort_order: order,
        include_in_settlement: form.include_in_settlement,
      };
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
      {error && (
        <div className="notice error" role="alert">
          <Prose>{error}</Prose>
        </div>
      )}
      {notice && (
        <div className="notice success" role="status">
          <Prose>{notice}</Prose>
        </div>
      )}
      <section className="panel management-panel">
        <div className="section-heading">
          <h2>支出カテゴリ</h2>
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
                  {row.include_in_settlement === false && <span className="pill">家計対象外</span>}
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
            <h2 ref={creating ? createHeading : null} tabIndex={creating ? -1 : undefined}>
              {creating ? '新しいカテゴリ' : `${editor.name}のカテゴリ設定`}
            </h2>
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
                  aria-describedby="category-sort-hint"
                  type="number"
                  min={-1000000}
                  max={1000000}
                  step={1}
                  value={form.sort_order}
                  onChange={(e) => change('sort_order', e.target.value)}
                  required
                />
                <span id="category-sort-hint" className="small muted">
                  <Prose>0から昇順に表示。負の値は末尾からの位置を指定(－1で末尾)。</Prose>
                </span>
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
            {!creating && (
              <p className="small muted">
                <Prose>無効にしても履歴は残ります。名称変更は過去の集計にも反映されます。</Prose>
              </p>
            )}
            <div className="category-save-policy">
              <label className="check-label">
                <input
                  type="checkbox"
                  aria-describedby="category-household-hint"
                  checked={form.include_in_settlement}
                  onChange={(e) => change('include_in_settlement', e.target.checked)}
                />
                家計に計上する
              </label>
              <p id="category-household-hint" className="small muted">
                オフにするとこのカテゴリは個人支出。
              </p>
            </div>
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
