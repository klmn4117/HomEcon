import React, { useEffect, useState } from 'react';
import { api } from './api.js';
import UsersSettings from './UsersSettings.jsx';
import CategoriesSettings from './CategoriesSettings.jsx';
import WalletSettings from './WalletSettings.jsx';
import './settings.css';

const tabs = [
  ['users', 'ユーザー設定'],
  ['categories', 'カテゴリ設定'],
];

export default function AdminSettings({
  month,
  onMonthChange,
  user,
  onProfileChange,
  onDirtyChange,
  onBusyChange,
}) {
  const [verifiedProfile, setVerifiedProfile] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState('users');
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [walletDirty, setWalletDirty] = useState(false);
  const [walletBusy, setWalletBusy] = useState(false);
  const [usersRevision, setUsersRevision] = useState(0);
  const [walletRevision, setWalletRevision] = useState(0);
  const hasUnsavedChanges = dirty || walletDirty;
  const isSaving = busy || walletBusy;
  useEffect(() => {
    onDirtyChange?.(hasUnsavedChanges);
  }, [hasUnsavedChanges, onDirtyChange]);
  useEffect(() => {
    onBusyChange?.(isSaving);
  }, [isSaving, onBusyChange]);
  useEffect(() => {
    if (!walletDirty && !walletBusy) setWalletRevision(usersRevision);
  }, [usersRevision, walletDirty, walletBusy]);
  useEffect(
    () => () => {
      onDirtyChange?.(false);
      onBusyChange?.(false);
    },
    [onDirtyChange, onBusyChange],
  );
  useEffect(() => {
    const controller = new AbortController();
    api('/auth/me', { signal: controller.signal })
      .then((profile) => {
        if (controller.signal.aborted) return;
        onProfileChange?.(profile);
        setVerifiedProfile(profile);
      })
      .catch((err) => {
        if (err.name !== 'AbortError') setError(err.message);
      });
    return () => controller.abort();
  }, [user.id, onProfileChange]);
  function navigate(next) {
    if (
      next === tab ||
      isSaving ||
      (hasUnsavedChanges && !window.confirm('未保存の設定を破棄しますか？'))
    )
      return;
    setDirty(false);
    setWalletDirty(false);
    setTab(next);
  }
  if (error)
    return (
      <div className="notice error" role="alert">
        {error}
      </div>
    );
  if (!verifiedProfile || verifiedProfile.id !== user.id)
    return (
      <p className="loading" role="status">
        設定を読み込んでいます…
      </p>
    );
  const active = verifiedProfile.is_admin ? tab : 'users';
  return (
    <>
      {verifiedProfile.is_admin && (
        <nav className="settings-tabs" aria-label="設定の種類">
          {tabs.map(([id, label]) => (
            <button
              key={id}
              className={active === id ? 'active' : ''}
              aria-current={active === id ? 'page' : undefined}
              disabled={isSaving}
              onClick={() => navigate(id)}
            >
              {label}
            </button>
          ))}
        </nav>
      )}
      {active === 'users' && (
        <>
          {verifiedProfile.is_admin ? (
            <UsersSettings
              user={verifiedProfile}
              onProfileChange={onProfileChange}
              onUsersSaved={() => setUsersRevision((revision) => revision + 1)}
              onDirtyChange={setDirty}
              onBusyChange={setBusy}
            />
          ) : (
            <h2>ユーザー設定</h2>
          )}
          <WalletSettings
            key={month}
            month={month}
            onMonthChange={(next) => onMonthChange(next, walletDirty)}
            usersRevision={walletRevision}
            user={verifiedProfile}
            onDirtyChange={setWalletDirty}
            onBusyChange={setWalletBusy}
          />
        </>
      )}
      {active === 'categories' && (
        <CategoriesSettings onDirtyChange={setDirty} onBusyChange={setBusy} />
      )}
    </>
  );
}
