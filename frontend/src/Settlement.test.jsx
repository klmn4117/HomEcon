import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import Settlement from './Settlement.jsx';
import WalletSettings from './WalletSettings.jsx';
import { yen } from './utils.js';

let current, calls;
const admin = { id: 1, display_name: 'あおい', is_admin: true };
const people = [
  { ...admin, is_active: true },
  { id: 2, display_name: 'はる', is_active: true },
];
beforeEach(() => {
  calls = [];
  current = {
    month: '2026-11',
    wallet_mode: 'multiple',
    status: 'unconfirmed',
    total_jpy: 50000,
    confirmed_at: null,
    confirmed_by: null,
    unconfirmed_receipt_count: 0,
    undated_receipt_count: 0,
    calculation_token: 'a'.repeat(64),
    can_confirm: true,
    confirmation_blockers: [],
    issues: [],
    transfers: [],
    payment_plan: [{ from_user_id: 2, to_user_id: 1, amount_jpy: 10000 }],
    members: [
      {
        user_id: 1,
        display_name: 'あおい',
        is_active: true,
        weight: '1',
        paid_jpy: 35000,
        owed_jpy: 25000,
        net_jpy: 10000,
        remaining_jpy: 10000,
      },
      {
        user_id: 2,
        display_name: 'はる',
        is_active: true,
        weight: '1',
        paid_jpy: 15000,
        owed_jpy: 25000,
        net_jpy: -10000,
        remaining_jpy: -10000,
      },
    ],
  };
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path, options = {}) => {
      calls.push([path, options]);
      let data = current;
      if (path === '/users') data = people;
      else if (path === '/settings/wallet')
        data = {
          current_month: '2026-11',
          current_mode: 'multiple',
          next_month: '2026-12',
          next_mode: 'single',
          changes: [],
        };
      else if (path.endsWith('/members')) {
        const body = JSON.parse(options.body);
        current.members = current.members.map((row) => ({
          ...row,
          weight: body.members.find((m) => m.user_id === row.user_id).weight,
        }));
      } else if (path === '/settlements/confirm') {
        current.status = 'confirmed';
        current.confirmed_by = 1;
      } else if (path === '/settlements/unlock') current.status = 'unconfirmed';
      return { ok: true, status: 200, json: async () => structuredClone(data) };
    }),
  );
});

it('schedules a wallet change for next month', async () => {
  const user = userEvent.setup();
  render(<WalletSettings month="2026-11" user={admin} />);
  await screen.findByRole('heading', { name: '財布の設定' });
  expect(screen.getByLabelText('財布の切替月')).toHaveValue('2026-12');
  await user.selectOptions(screen.getByLabelText('財布モード'), 'multiple');
  await user.click(screen.getByRole('button', { name: '財布設定を保存' }));
  await screen.findByText('2026-12からの財布設定を保存しました。');
  const body = calls.find(
    ([path, options]) => path === '/settings/wallet' && options.method === 'PATCH',
  );
  expect(JSON.parse(body[1].body)).toEqual({ mode: 'multiple', effective_from: '2026-12' });
});

it('shows legacy weights as an equivalent integer ratio and saves integer weights', async () => {
  const user = userEvent.setup();
  current.members[0].weight = '1.5';
  render(<WalletSettings month="2026-11" user={admin} />);
  const weight = await screen.findByLabelText('あおいの負担割合');
  expect(weight).toHaveValue('3');
  expect(screen.getByLabelText('はるの負担割合')).toHaveValue('2');
  expect(screen.getByText('60.0%')).toBeInTheDocument();
  await user.clear(weight);
  await user.type(weight, '4');
  await user.click(screen.getByRole('button', { name: '参加者・負担割合を保存' }));
  await screen.findByText('この月の参加者と負担割合を保存しました。');
  const request = calls.find(([path]) => path === '/settlements/2026-11/members');
  expect(JSON.parse(request[1].body)).toEqual({
    calculation_token: 'a'.repeat(64),
    members: [
      { user_id: 1, weight: '4' },
      { user_id: 2, weight: '2' },
    ],
  });
});

it('shows the payment plan before confirmation and uses the current token to confirm', async () => {
  const user = userEvent.setup();
  render(<Settlement month="2026-11" user={admin} />);
  await screen.findByText('はる から あおい へ');
  expect(screen.getByText(yen(10000))).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'この月の精算額を確定' }));
  await screen.findByText(/精算額を確定しました/);
  const request = calls.find(([path]) => path === '/settlements/confirm');
  expect(JSON.parse(request[1].body)).toEqual({
    month: '2026-11',
    calculation_token: 'a'.repeat(64),
  });
});

it('shows the remaining payment without a transfer form or history and supports unlocking', async () => {
  current.status = 'confirmed';
  current.payment_plan[0].amount_jpy = 6000;
  current.transfers = [
    { id: 7, from_user_id: 2, to_user_id: 1, amount_jpy: 4000, status: 'pending' },
  ];
  const user = userEvent.setup();
  render(<Settlement month="2026-11" user={admin} />);
  await screen.findByText(yen(6000));
  expect(screen.queryByText(yen(4000))).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '支払いを記録' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '受け取りを確認' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '精算の確定を解除' }));
  await screen.findByText('精算の確定を解除しました。');
});
it('keeps administrative actions unavailable to a normal member', async () => {
  render(<Settlement month="2026-11" user={{ id: 2, is_admin: false }} />);
  await screen.findByText('はる から あおい へ');
  expect(screen.queryByRole('button', { name: 'この月の精算額を確定' })).not.toBeInTheDocument();
  render(<WalletSettings month="2026-11" user={{ id: 2, is_admin: false }} />);
  expect(await screen.findByLabelText('はるの負担割合')).toBeDisabled();
});

it('shows recalculation conflicts and blocks reconfirmation', async () => {
  current.issues = ['送金記録 #7 が再計算した精算額と一致しません'];
  current.can_confirm = false;
  current.confirmation_blockers = current.issues;
  render(<Settlement month="2026-11" user={admin} />);
  await screen.findByRole('alert');
  expect(screen.getByRole('button', { name: 'この月の精算額を確定' })).toBeDisabled();
});

it('guards unsaved weight edits', async () => {
  const onDirtyChange = vi.fn();
  const user = userEvent.setup();
  render(<WalletSettings month="2026-11" user={admin} onDirtyChange={onDirtyChange} />);
  await user.clear(await screen.findByLabelText('あおいの負担割合'));
  await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(true));
});
