import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import CategoriesSettings from './CategoriesSettings.jsx';
import AdminSettings from './AdminSettings.jsx';

const admin = { id: 1, username: 'admin', display_name: '管理者', is_admin: true, is_active: true };
let rows, writes, failure;
beforeEach(() => {
  rows = [
    { id: 1, name: '食品', sort_order: 0, is_active: true, revision: 'a'.repeat(64) },
    { id: 2, name: '日用品', sort_order: 10, is_active: false, revision: 'b'.repeat(64) },
  ];
  writes = [];
  failure = null;
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path, options = {}) => {
      const writing = options.method && options.method !== 'GET';
      let data = path === '/auth/me' ? admin : path === '/users' ? [admin] : rows;
      if (path === '/settings/wallet') {
        data = {
          current_mode: 'multiple',
          next_mode: 'single',
          next_month: '2026-12',
          changes: [],
        };
      } else if (path.startsWith('/settlements/monthly')) {
        data = { wallet_mode: 'multiple', members: [], transfers: [] };
      }
      if (writing) {
        const body = JSON.parse(options.body);
        writes.push([path, body]);
        data = {
          ...(path.endsWith('/2') ? rows[1] : rows[0]),
          ...body,
          id: path === '/categories' ? 3 : path.endsWith('/2') ? 2 : 1,
        };
      }
      return {
        ok: !(writing && failure),
        status: writing && failure ? 409 : 200,
        json: async () => (writing && failure ? { detail: failure } : data),
      };
    }),
  );
});

it('creates categories, sorts them, and retains duplicate edits on failure', async () => {
  const user = userEvent.setup();
  render(<CategoriesSettings />);
  await screen.findByText('食品');
  await user.click(screen.getByRole('button', { name: 'カテゴリを追加' }));
  await user.type(screen.getByLabelText('カテゴリの名前'), '交通費');
  await user.clear(screen.getByLabelText('カテゴリの表示順'));
  await user.type(screen.getByLabelText('カテゴリの表示順'), '-5');
  failure = '同じ名前が登録済み';
  await user.click(screen.getByRole('button', { name: 'カテゴリを登録' }));
  await screen.findByText(failure);
  expect(screen.getByLabelText('カテゴリの名前')).toHaveValue('交通費');
  failure = null;
  await user.click(screen.getByRole('button', { name: 'カテゴリを登録' }));
  await screen.findByText('カテゴリを追加しました。');
  expect(writes[0]).toEqual(['/categories', { name: '交通費', sort_order: -5 }]);
  expect(screen.getAllByRole('button', { name: /のカテゴリ設定を編集/ })[0]).toHaveAccessibleName(
    '交通費のカテゴリ設定を編集',
  );
});

it('disables and re-enables without deleting the category', async () => {
  const user = userEvent.setup();
  render(<CategoriesSettings />);
  await user.click(await screen.findByLabelText('食品のカテゴリ設定を編集'));
  await user.click(screen.getByLabelText('カテゴリを有効にする'));
  await user.click(screen.getByRole('button', { name: 'カテゴリ設定を保存' }));
  await screen.findByText('カテゴリ設定を保存しました。');
  expect(writes[0][1]).toMatchObject({ is_active: false, expected_revision: 'a'.repeat(64) });
  await user.click(screen.getByLabelText('無効なカテゴリも表示'));
  expect(screen.queryByText('食品')).not.toBeInTheDocument();
  await user.click(screen.getByLabelText('無効なカテゴリも表示'));
  await user.click(screen.getByLabelText('食品のカテゴリ設定を編集'));
  await user.click(screen.getByLabelText('カテゴリを有効にする'));
  await user.click(screen.getByRole('button', { name: 'カテゴリ設定を保存' }));
  await waitFor(() => expect(writes).toHaveLength(2));
  expect(writes[1][1].is_active).toBe(true);
});

it('guards unsaved edits when switching settings tabs', async () => {
  const user = userEvent.setup(),
    onDirtyChange = vi.fn();
  render(
    <AdminSettings
      month="2026-11"
      user={admin}
      onProfileChange={vi.fn()}
      onDirtyChange={onDirtyChange}
    />,
  );
  await user.click(await screen.findByRole('button', { name: 'カテゴリ設定' }));
  await user.click(await screen.findByLabelText('食品のカテゴリ設定を編集'));
  await user.type(screen.getByLabelText('カテゴリの名前'), '変更');
  window.confirm.mockReturnValue(false);
  await user.click(screen.getByRole('button', { name: 'ユーザー設定' }));
  expect(screen.getByLabelText('カテゴリの名前')).toHaveValue('食品変更');
  expect(onDirtyChange).toHaveBeenLastCalledWith(true);
  window.confirm.mockReturnValue(true);
  await user.click(screen.getByRole('button', { name: 'ユーザー設定' }));
  await screen.findByRole('heading', { name: 'ユーザー', exact: true });
  const walletHeading = await screen.findByRole('heading', { name: '財布の設定' });
  const allocation = screen.getByRole('region', { name: '2026-11 の参加者と負担割合' });
  expect(within(allocation).getByLabelText('負担割合の対象月')).toHaveValue('2026-11');
  expect(
    allocation.compareDocumentPosition(walletHeading) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.queryByRole('button', { name: '財布・負担割合' })).not.toBeInTheDocument();
  expect(screen.queryByLabelText('カテゴリの名前')).not.toBeInTheDocument();
  expect(onDirtyChange).toHaveBeenLastCalledWith(false);

  await user.click(screen.getByRole('button', { name: 'ユーザーを追加' }));
  await user.type(screen.getByLabelText('表示名'), '追加予定');
  await user.selectOptions(screen.getByLabelText('財布モード'), 'multiple');
  const reload = screen.getByRole('button', { name: '再読み込み' });
  window.confirm.mockReturnValue(false);
  await user.click(reload);
  expect(screen.getByLabelText('財布モード')).toHaveValue('multiple');
  expect(screen.getByLabelText('表示名')).toHaveValue('追加予定');
  expect(onDirtyChange).toHaveBeenLastCalledWith(true);

  window.confirm.mockReturnValue(true);
  fetch.mockClear();
  await user.click(reload);
  expect(await screen.findByLabelText('財布モード')).toHaveValue('single');
  expect(screen.queryByLabelText('表示名')).not.toBeInTheDocument();
  expect(fetch.mock.calls.filter(([path]) => path === '/users')).toHaveLength(2);
  expect(fetch.mock.calls.some(([path]) => path === '/settings/wallet')).toBe(true);
  expect(onDirtyChange).toHaveBeenLastCalledWith(false);
});

it('shows read-only wallet settings when a fresh profile has no admin access', async () => {
  const member = { ...admin, is_admin: false };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path) => {
      const responses = {
        '/auth/me': member,
        '/users': [member],
        '/settings/wallet': {
          current_mode: 'single',
          next_mode: 'single',
          next_month: '2026-12',
          changes: [],
        },
        '/settlements/monthly?month=2026-11': { wallet_mode: 'single', members: [] },
      };
      return { ok: true, status: 200, json: async () => responses[path] };
    }),
  );
  render(<AdminSettings month="2026-11" user={admin} onProfileChange={vi.fn()} />);
  await screen.findByRole('heading', { name: '財布の設定' });
  expect(screen.queryByRole('button', { name: '財布設定を保存' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'ユーザー設定' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'カテゴリ設定' })).not.toBeInTheDocument();
});
