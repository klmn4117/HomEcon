import Prose from './Prose';
import React, { useState } from 'react';
import { api } from './api.js';
import useSettingsGuard from './useSettingsGuard.js';

export default function PasswordSettings({
  target,
  headingRef,
  onChanged,
  onCancel,
  onDirtyChange,
  onBusyChange,
}) {
  const [current, setCurrent] = useState('');
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const dirty = Boolean(current || password || repeat);
  useSettingsGuard(dirty, busy, onDirtyChange, onBusyChange);
  async function submit(event) {
    event.preventDefault();
    setError('');
    if (password.length < 12 || password.length > 256 || password !== repeat) {
      setError('新しいパスワードは12〜256文字で、確認用と同じ内容を入力してください。');
      return;
    }
    if (
      target &&
      !window.confirm(
        `${target.display_name}${target.display_name !== target.username ? `（${target.username}）` : ''}のパスワードを再設定します。このユーザーの既存ログインはすべて無効になります。`,
      )
    )
      return;
    setBusy(true);
    try {
      await api(target ? `/users/${target.id}/password` : '/auth/password', {
        method: 'POST',
        body: target
          ? { admin_password: current, new_password: password, expected_revision: target.revision }
          : { current_password: current, new_password: password },
      });
      setCurrent('');
      setPassword('');
      setRepeat('');
      onChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="panel settings-editor password-panel" onSubmit={submit}>
      <h2 className="form-scroll-target" ref={headingRef} tabIndex={-1}>
        {target ? `${target.display_name}のパスワード再設定` : 'パスワードの変更'}
      </h2>
      {target && (target.display_name !== target.username || !target.is_active) && (
        <p className="muted small">
          {target.display_name !== target.username && target.username}
          {!target.is_active && '（利用停止中）'}
        </p>
      )}
      <p className="small">
        {target
          ? '再設定すると対象ユーザーは全端末で再ログインが必要です。'
          : '変更後は全端末で再ログインが必要です。'}
      </p>
      {error && (
        <div className="notice error" role="alert">
          <Prose>{error}</Prose>
        </div>
      )}
      <fieldset disabled={busy}>
        <label>
          {target ? '管理者（自分）の現在のパスワード' : '現在のパスワード'}
          <input
            type="password"
            autoComplete="current-password"
            value={current}
            maxLength={256}
            required
            onChange={(e) => setCurrent(e.target.value)}
          />
        </label>
        <label>
          新しいパスワード
          <input
            type="password"
            autoComplete="new-password"
            value={password}
            minLength={12}
            maxLength={256}
            required
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        <label>
          新しいパスワードの確認
          <input
            type="password"
            autoComplete="new-password"
            value={repeat}
            minLength={12}
            maxLength={256}
            required
            onChange={(e) => setRepeat(e.target.value)}
          />
        </label>
        <div className="save-actions">
          {onCancel && (
            <button type="button" onClick={onCancel}>
              キャンセル
            </button>
          )}
          <button className="primary" disabled={!dirty} type="submit">
            {busy ? '変更中…' : target ? 'パスワードを再設定' : 'パスワードを変更'}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
