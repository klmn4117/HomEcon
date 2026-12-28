import Prose from './Prose';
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
  initialTab = 'users',
  onTabChange,
  onMonthChange,
  user,
  onProfileChange,
  onDirtyChange,
  onBusyChange,
}) {
  const [verifiedProfile, setVerifiedProfile] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState(initialTab);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reloadRevision, setReloadRevision] = useState(0);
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
    onTabChange?.(next);
  }
  function reload() {
    if (
      isSaving ||
      (hasUnsavedChanges && !window.confirm('未保存の設定を破棄して再読み込みしますか？'))
    ) {
      return;
    }
    setReloadRevision((revision) => revision + 1);
  }
  if (error)
    return (
      <div className="notice error" role="alert">
        <Prose>{error}</Prose>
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
      <div className="settings-toolbar">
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
        <button
          type="button"
          className="settings-reload"
          aria-label="再読み込み"
          title="再読み込み"
          disabled={isSaving}
          onClick={reload}
        >
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            width="26"
            height="26"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M18.2 15.3A7 7 0 1 1 16.95 7.05L19 10" />
            <path d="M19 5v5h-5" />
          </svg>
        </button>
      </div>
      {active === 'users' && (
        <React.Fragment key={reloadRevision}>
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
        </React.Fragment>
      )}
      {active === 'categories' && (
        <CategoriesSettings key={reloadRevision} onDirtyChange={setDirty} onBusyChange={setBusy} />
      )}
    </>
  );
}
