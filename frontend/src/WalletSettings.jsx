import Prose from './Prose';
import React, { useEffect, useState } from 'react';
import CalendarField from './CalendarField.jsx';
import { api } from './api.js';
import useSettingsGuard from './useSettingsGuard.js';

const labelMode = (mode) => (mode === 'multiple' ? '別財布' : '共通財布');
function greatestCommonDivisor(a, b) {
  while (b !== 0) {
    [a, b] = [b, a % b];
  }
  return a;
}

function memberForm(view, users) {
  const weights = view.members.map((member) => Number(member.weight));
  // Use the smallest equivalent integer weights when restoring legacy decimals.
  const hasFractions = weights.some((weight) => !Number.isInteger(weight));
  const units = hasFractions ? weights.map((weight) => Math.round(weight * 1000000)) : weights;
  const divisor = hasFractions ? units.reduce(greatestCommonDivisor, 0) : 1;
  const byUser = new Map(
    view.members.map((member, index) => [member.user_id, units[index] / divisor]),
  );
  return Object.fromEntries(
    users.map((person) => [
      person.id,
      { selected: byUser.has(person.id), weight: String(byUser.get(person.id) ?? 1) },
    ]),
  );
}

export default function WalletSettings({
  month,
  onMonthChange,
  usersRevision,
  user,
  onDirtyChange,
  onBusyChange,
}) {
  const [view, setView] = useState(null);
  const [wallet, setWallet] = useState(null);
  const [users, setUsers] = useState([]);
  const [members, setMembers] = useState({});
  const [walletDraft, setWalletDraft] = useState({ mode: 'single', effective_from: '' });
  const [memberDirty, setMemberDirty] = useState(false);
  const [walletDirty, setWalletDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  useSettingsGuard(memberDirty || walletDirty, busy, onDirtyChange, onBusyChange);
  useEffect(() => {
    const controller = new AbortController();
    setView(null);
    setError('');
    setNotice('');
    Promise.all([
      api(`/settlements/monthly?month=${month}`, { signal: controller.signal }),
      api('/settings/wallet', { signal: controller.signal }),
      api('/users', { signal: controller.signal }),
    ])
      .then(([current, settings, people]) => {
        if (controller.signal.aborted) return;
        setView(current);
        setWallet(settings);
        setUsers(people);
        setMembers(memberForm(current, people));
        setWalletDraft({ mode: settings.next_mode, effective_from: settings.next_month });
        setMemberDirty(false);
        setWalletDirty(false);
      })
      .catch((err) => {
        if (err.name !== 'AbortError') setError(err.message);
      });
    return () => controller.abort();
  }, [month, usersRevision]);
  async function saveWallet(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api('/settings/wallet', { method: 'PATCH', body: walletDraft });
      setWallet(result);
      setWalletDirty(false);
      const current = await api(`/settlements/monthly?month=${month}`);
      setView(current);
      if (!memberDirty) setMembers(memberForm(current, users));
      setNotice(`${walletDraft.effective_from}からの財布設定を保存しました。`);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  async function saveMembers(event) {
    event.preventDefault();
    const selected = Object.entries(members).filter(([, value]) => value.selected);
    if (
      !selected.length ||
      selected.some(([, row]) => !/^\d+$/.test(row.weight) || Number(row.weight) > 1000000)
    ) {
      setError('参加者を1人以上選び、負担割合に0〜1,000,000の整数を入力してください。');
      return;
    }
    if (!selected.some(([, row]) => Number(row.weight) > 0)) {
      setError('負担割合が1以上の参加者を1人以上指定してください。');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const current = await api(`/settlements/${month}/members`, {
        method: 'PUT',
        body: {
          calculation_token: view.calculation_token,
          members: selected.map(([id, row]) => ({ user_id: Number(id), weight: row.weight })),
        },
      });
      setView(current);
      setMembers(memberForm(current, users));
      setMemberDirty(false);
      setNotice('この月の参加者と負担割合を保存しました。');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  const selectedWeight = Object.values(members).reduce(
    (sum, row) => sum + (row.selected ? Number(row.weight) || 0 : 0),
    0,
  );
  const locked = view?.status === 'confirmed';
  const sharedWallet = view?.wallet_mode === 'single';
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
      {!view && !error && (
        <p className="loading" role="status">
          財布設定と負担割合を読み込んでいます…
        </p>
      )}
      {view && wallet && (
        <>
          <section className="panel" aria-labelledby="wallet-allocation-heading">
            <div className="section-heading">
              <h2 id="wallet-allocation-heading">
                {month} の{sharedWallet ? '負担割合' : '参加者と負担割合'}
              </h2>
            </div>
            <label className="wallet-month-picker">
              負担割合の対象月
              <CalendarField
                type="month"
                min="0001-01"
                max="9998-12"
                value={month}
                disabled={busy}
                onChange={(event) => onMonthChange(event.target.value)}
              />
            </label>
            {sharedWallet ? (
              <p className="muted">共通財布の月は負担割合の設定が不要です。</p>
            ) : (
              <form onSubmit={saveMembers}>
                {locked && <p className="small muted">精算確定済み</p>}
                <fieldset disabled={busy || locked || !user.is_admin}>
                  {user.is_admin && !locked && (
                    <p className="small muted" id="wallet-weight-hint">
                      <Prose>均等割は全員に「1」。負担なしは「0」。</Prose>
                    </p>
                  )}
                  <div
                    className={`member-list lined-list${user.is_admin ? ' with-bottom-rule' : ''}`}
                  >
                    {users
                      .filter((person) => person.is_active || members[person.id]?.selected)
                      .map((person) => {
                        const required =
                          view.members.some(
                            (row) => row.user_id === person.id && row.paid_jpy > 0,
                          ) ||
                          view.transfers.some(
                            (row) => row.from_user_id === person.id || row.to_user_id === person.id,
                          );
                        const row = members[person.id] || { selected: false, weight: '1' };
                        return (
                          <div className="member-row" key={person.id}>
                            <label className="check-label">
                              <input
                                type="checkbox"
                                aria-label={`${person.display_name}を精算に参加`}
                                checked={row.selected}
                                disabled={required}
                                onChange={(e) => {
                                  setMembers({
                                    ...members,
                                    [person.id]: { ...row, selected: e.target.checked },
                                  });
                                  setMemberDirty(true);
                                }}
                              />
                              {person.display_name}
                              {!person.is_active && '（無効）'}
                            </label>
                            <label className="member-weight">
                              <span>負担割合</span>
                              <input
                                aria-label={`${person.display_name}の負担割合`}
                                aria-describedby={
                                  user.is_admin && !locked ? 'wallet-weight-hint' : undefined
                                }
                                inputMode="numeric"
                                pattern="[0-9]+"
                                disabled={!row.selected}
                                value={row.weight}
                                onChange={(e) => {
                                  if (!/^\d*$/.test(e.target.value)) return;
                                  setMembers({
                                    ...members,
                                    [person.id]: { ...row, weight: e.target.value },
                                  });
                                  setMemberDirty(true);
                                }}
                              />
                            </label>
                            <span className="small muted">
                              {row.selected && selectedWeight > 0
                                ? `${((Number(row.weight) / selectedWeight) * 100).toFixed(1)}%`
                                : '対象外'}
                            </span>
                          </div>
                        );
                      })}
                  </div>
                  {user.is_admin && (
                    <button type="submit" disabled={!memberDirty}>
                      参加者・負担割合を保存
                    </button>
                  )}
                </fieldset>
              </form>
            )}
          </section>
          <section className="panel">
            <div className="section-heading">
              <div>
                <h2>財布の設定</h2>
                <p className="muted small">切替は翌月以降に設定できます。</p>
              </div>
              <span className="pill">今月：{labelMode(wallet.current_mode)}</span>
            </div>
            <p className="wallet-next">
              {wallet.next_month} の設定 <strong>{labelMode(wallet.next_mode)}</strong>
            </p>
            {user.is_admin ? (
              <form onSubmit={saveWallet}>
                <fieldset disabled={busy}>
                  <div className="wallet-form">
                    <label>
                      切替月
                      <CalendarField
                        aria-label="財布の切替月"
                        type="month"
                        min={wallet.next_month}
                        max="9998-12"
                        required
                        value={walletDraft.effective_from}
                        onChange={(e) => {
                          setWalletDraft({ ...walletDraft, effective_from: e.target.value });
                          setWalletDirty(true);
                        }}
                      />
                    </label>
                    <label>
                      財布モード
                      <select
                        aria-label="財布モード"
                        value={walletDraft.mode}
                        onChange={(e) => {
                          setWalletDraft({ ...walletDraft, mode: e.target.value });
                          setWalletDirty(true);
                        }}
                      >
                        <option value="single">共通財布</option>
                        <option value="multiple">別財布</option>
                      </select>
                    </label>
                    <button type="submit" disabled={!walletDirty}>
                      財布設定を保存
                    </button>
                  </div>
                </fieldset>
              </form>
            ) : (
              <p className="muted small">財布の切替は管理者が設定します。</p>
            )}
            {wallet.changes.length > 0 && (
              <details className="wallet-schedule">
                <summary>保存済みの切替予定・履歴</summary>
                <ul>
                  {wallet.changes.map((change) => (
                    <li key={change.effective_from}>
                      {change.effective_from} から {labelMode(change.mode)}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
        </>
      )}
    </>
  );
}
