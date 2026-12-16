import React, { useEffect, useState } from 'react';
import { api } from './api.js';
import useSettingsGuard from './useSettingsGuard.js';
import PasswordSettings from './PasswordSettings.jsx';

const empty = () => ({
  username: '',
  display_name: '',
  password: '',
  repeat: '',
  is_admin: false,
  is_active: true,
});
export default function UsersSettings({
  user,
  onProfileChange,
  onUsersSaved,
  onDirtyChange,
  onBusyChange,
}) {
  const [users, setUsers] = useState(null);
  const [editor, setEditor] = useState(null);
  const [passwordTarget, setPasswordTarget] = useState(null);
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
    api('/users', { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setUsers(data);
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
    return !dirty || window.confirm('未保存のユーザー設定を破棄しますか？');
  }
  function open(row) {
    if (!discard()) return;
    setPasswordTarget(null);
    setEditor(row || 'create');
    setForm(row ? { ...empty(), ...row } : empty());
    setDirty(false);
    setError('');
    setNotice('');
  }
  function close() {
    if (discard()) {
      setPasswordTarget(null);
      setEditor(null);
      setForm(empty());
      setDirty(false);
      setError('');
    }
  }
  function refresh() {
    if (discard()) {
      setPasswordTarget(null);
      setEditor(null);
      setForm(empty());
      setDirty(false);
      setUsers(null);
      setReload((n) => n + 1);
    }
  }
  async function submit(event) {
    event.preventDefault();
    setError('');
    setNotice('');
    const creating = editor === 'create';
    if (!form.display_name.trim()) {
      setError('表示名を入力してください。');
      return;
    }
    if (
      creating &&
      (!/^[a-zA-Z0-9_.-]{1,80}$/.test(form.username.trim()) ||
        form.password.length < 12 ||
        form.password.length > 256 ||
        form.password !== form.repeat)
    ) {
      setError(
        'ユーザー名と12文字以上のパスワードを確認してください。確認用パスワードも同じ内容にします。',
      );
      return;
    }
    if (
      !creating &&
      editor.is_active &&
      !form.is_active &&
      !window.confirm(`${editor.display_name}の利用を停止します。既存のログインも無効になります。`)
    )
      return;
    if (
      form.is_admin &&
      (creating || !editor.is_admin) &&
      !window.confirm(
        '管理者権限を付与します。ユーザー・財布・精算設定を変更できるようになります。',
      )
    )
      return;
    setBusy(true);
    try {
      const body = creating
        ? {
            username: form.username.trim(),
            display_name: form.display_name.trim(),
            password: form.password,
            is_admin: form.is_admin,
          }
        : {
            display_name: form.display_name.trim(),
            is_admin: form.is_admin,
            is_active: form.is_active,
            expected_revision: editor.revision,
          };
      const result = await api(creating ? '/users' : `/users/${editor.id}`, {
        method: creating ? 'POST' : 'PATCH',
        body,
      });
      setUsers((previous) =>
        creating
          ? [...previous, result]
          : previous.map((row) => (row.id === result.id ? result : row)),
      );
      onUsersSaved?.();
      if (result.id === user.id) onProfileChange?.(result);
      setPasswordTarget(null);
      setEditor(null);
      setForm(empty());
      setDirty(false);
      setNotice(creating ? 'ユーザーを追加しました。' : 'ユーザー設定を保存しました。');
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
        <p className="muted small">利用を停止しても、購入履歴や精算記録は残ります。</p>
        <button disabled={busy} onClick={refresh}>
          ユーザーを再読み込み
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
            <h2>家族のユーザー</h2>
            <p className="muted small">自分自身の利用停止・管理者解除はできません。</p>
          </div>
          <button className="primary" disabled={busy || !users} onClick={() => open(null)}>
            ユーザーを追加
          </button>
        </div>
        <label className="check-label inactive-filter">
          <input
            type="checkbox"
            checked={showInactive}
            onChange={(e) => setShowInactive(e.target.checked)}
          />
          利用停止中も表示
        </label>
        {!users && !error && (
          <p className="loading" role="status">
            ユーザーを読み込んでいます…
          </p>
        )}
        <div className="management-list">
          {users
            ?.filter((row) => showInactive || row.is_active)
            .map((row) => (
              <div
                className={`management-row ${!row.is_active ? 'inactive-row' : ''}`}
                key={row.id}
              >
                <div className="management-identity">
                  <strong>
                    {row.display_name}
                    {row.id === user.id && <span className="small muted">（自分）</span>}
                  </strong>
                  <span className="small muted">{row.username}</span>
                </div>
                <div className="management-badges">
                  <span className="pill">{row.is_admin ? '管理者' : '一般ユーザー'}</span>
                  <span className={`pill ${row.is_active ? 'success' : ''}`}>
                    {row.is_active ? '利用中' : '利用停止中'}
                  </span>
                </div>
                <div className="management-actions">
                  {' '}
                  <button
                    disabled={busy}
                    aria-label={`${row.display_name}のユーザー設定を編集`}
                    onClick={() => open(row)}
                  >
                    編集
                  </button>
                  {row.id !== user.id && (
                    <button
                      disabled={busy}
                      aria-label={`${row.display_name}のパスワードを再設定`}
                      onClick={() => {
                        if (!discard()) return;
                        setEditor(null);
                        setForm(empty());
                        setDirty(false);
                        setError('');
                        setNotice('');
                        setPasswordTarget(row);
                      }}
                    >
                      再設定
                    </button>
                  )}
                </div>
              </div>
            ))}
        </div>
      </section>
      {passwordTarget && (
        <PasswordSettings
          key={passwordTarget.id}
          target={passwordTarget}
          onDirtyChange={setDirty}
          onBusyChange={setBusy}
          onCancel={close}
          onChanged={() => {
            setPasswordTarget(null);
            setDirty(false);
            setNotice(
              'パスワードを再設定しました。対象ユーザーは新しいパスワードでログインしてください。',
            );
          }}
        />
      )}
      {editor && (
        <form className="panel settings-editor" onSubmit={submit}>
          <div className="section-heading">
            <h2>{creating ? '新しいユーザー' : `${editor.display_name}のユーザー設定`}</h2>
          </div>
          <fieldset disabled={busy}>
            <div className="form-grid">
              <label>
                ユーザー名
                <input
                  aria-label="設定するユーザー名"
                  autoComplete="off"
                  maxLength={80}
                  disabled={!creating}
                  value={form.username}
                  onChange={(e) => change('username', e.target.value)}
                  required
                />
              </label>
              <label>
                表示名
                <input
                  aria-label="ユーザーの表示名"
                  autoComplete="off"
                  maxLength={100}
                  value={form.display_name}
                  onChange={(e) => change('display_name', e.target.value)}
                  required
                />
              </label>
              {creating && (
                <>
                  <label>
                    パスワード（12文字以上）
                    <input
                      aria-label="新しいユーザーのパスワード"
                      type="password"
                      autoComplete="new-password"
                      minLength={12}
                      maxLength={256}
                      value={form.password}
                      onChange={(e) => change('password', e.target.value)}
                      required
                    />
                  </label>
                  <label>
                    パスワード確認
                    <input
                      aria-label="新しいユーザーのパスワード確認"
                      type="password"
                      autoComplete="new-password"
                      minLength={12}
                      maxLength={256}
                      value={form.repeat}
                      onChange={(e) => change('repeat', e.target.value)}
                      required
                    />
                  </label>
                </>
              )}
            </div>
            <div className="settings-checks">
              <label className="check-label">
                <input
                  aria-label="管理者権限"
                  type="checkbox"
                  checked={form.is_admin}
                  disabled={!creating && editor.id === user.id}
                  onChange={(e) => change('is_admin', e.target.checked)}
                />
                管理者として利用する
              </label>
              {!creating && (
                <label className="check-label">
                  <input
                    aria-label="ユーザーの利用を有効にする"
                    type="checkbox"
                    checked={form.is_active}
                    disabled={editor.id === user.id}
                    onChange={(e) => change('is_active', e.target.checked)}
                  />
                  このユーザーの利用を有効にする
                </label>
              )}
            </div>
            <p className="small muted">
              {creating
                ? 'ユーザー名には半角英数字・ピリオド・ハイフン・アンダースコアを使えます。'
                : 'ユーザー名は変更しません。パスワードの再設定は一覧の「再設定」から行えます。'}
            </p>
            <div className="save-actions">
              <button type="button" onClick={close}>
                キャンセル
              </button>
              <button className="primary" type="submit" disabled={!dirty}>
                {busy ? '保存中…' : creating ? 'ユーザーを登録' : 'ユーザー設定を保存'}
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </>
  );
}
