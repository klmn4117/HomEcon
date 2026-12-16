import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import UsersSettings from './UsersSettings.jsx';

const admin = {
  id: 1,
  username: 'admin',
  display_name: '管理者',
  is_admin: true,
  is_active: true,
  revision: 'a'.repeat(64),
};
const member = {
  id: 2,
  username: 'member',
  display_name: '家族',
  is_admin: false,
  is_active: true,
  revision: 'b'.repeat(64),
};
let writes, failure;
beforeEach(() => {
  writes = [];
  failure = null;
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path, options = {}) => {
      if (!options.method || options.method === 'GET')
        return { ok: true, status: 200, json: async () => [admin, member] };
      const body = JSON.parse(options.body);
      writes.push([path, body]);
      return {
        ok: !failure,
        status: failure ? 409 : 200,
        json: async () =>
          failure
            ? { detail: failure }
            : {
                ...(path === '/users/1' ? admin : member),
                ...body,
                id: path === '/users' ? 3 : path === '/users/1' ? 1 : 2,
              },
      };
    }),
  );
});
function mount(props = {}) {
  return render(<UsersSettings user={admin} {...props} />);
}

it('prevents self lockout and updates the signed-in display name', async () => {
  const user = userEvent.setup(),
    onProfileChange = vi.fn();
  mount({ onProfileChange });
  await user.click(await screen.findByLabelText('管理者のユーザー設定を編集'));
  expect(screen.getByLabelText('管理者権限')).toBeDisabled();
  expect(screen.getByLabelText('ユーザーの利用を有効にする')).toBeDisabled();
  expect(screen.getByLabelText('設定するユーザー名')).toBeDisabled();
  await user.clear(screen.getByLabelText('ユーザーの表示名'));
  await user.type(screen.getByLabelText('ユーザーの表示名'), '新しい名前');
  await user.click(screen.getByRole('button', { name: 'ユーザー設定を保存' }));
  await screen.findByText('ユーザー設定を保存しました。');
  expect(writes[0][1]).toMatchObject({
    expected_revision: admin.revision,
    display_name: '新しい名前',
  });
  expect(onProfileChange).toHaveBeenCalledWith(
    expect.objectContaining({ display_name: '新しい名前' }),
  );
});

it('confirms suspension and retains failed edits until reloading', async () => {
  const user = userEvent.setup();
  mount();
  await user.click(await screen.findByLabelText('家族のユーザー設定を編集'));
  await user.click(screen.getByLabelText('ユーザーの利用を有効にする'));
  failure = '他の画面で変更されています';
  await user.click(screen.getByRole('button', { name: 'ユーザー設定を保存' }));
  await screen.findByRole('alert');
  expect(screen.getByLabelText('ユーザーの利用を有効にする')).not.toBeChecked();
  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('既存のログインも無効'));
  expect(writes[0][1]).toMatchObject({ is_active: false, expected_revision: member.revision });
  await user.click(screen.getByRole('button', { name: 'ユーザーを再読み込み' }));
  await waitFor(() =>
    expect(screen.queryByLabelText('ユーザーの利用を有効にする')).not.toBeInTheDocument(),
  );
});

it('checks password confirmation, retains duplicate inputs, and clears credentials after creation', async () => {
  const user = userEvent.setup();
  mount();
  await screen.findByText('家族');
  await user.click(screen.getByRole('button', { name: 'ユーザーを追加' }));
  await user.type(screen.getByLabelText('設定するユーザー名'), 'newmember');
  await user.type(screen.getByLabelText('ユーザーの表示名'), '新しい家族');
  await user.type(screen.getByLabelText('新しいユーザーのパスワード'), 'test-password-123');
  await user.type(screen.getByLabelText('新しいユーザーのパスワード確認'), 'other-password-123');
  await user.click(screen.getByRole('button', { name: 'ユーザーを登録' }));
  expect(writes).toHaveLength(0);
  await user.clear(screen.getByLabelText('新しいユーザーのパスワード確認'));
  await user.type(screen.getByLabelText('新しいユーザーのパスワード確認'), 'test-password-123');
  failure = '同じ名前が登録済み';
  await user.click(screen.getByRole('button', { name: 'ユーザーを登録' }));
  await screen.findByText(failure);
  expect(screen.getByLabelText('設定するユーザー名')).toHaveValue('newmember');
  failure = null;
  await user.click(screen.getByRole('button', { name: 'ユーザーを登録' }));
  await screen.findByText('ユーザーを追加しました。');
  expect(screen.queryByLabelText('新しいユーザーのパスワード')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'ユーザーを追加' }));
  expect(screen.getByLabelText('新しいユーザーのパスワード')).toHaveValue('');
});

it('opens reset for another user and clears the form on cancel', async () => {
  const user = userEvent.setup();
  mount();
  await user.click(await screen.findByLabelText('家族のパスワードを再設定'));
  expect(screen.queryByLabelText('管理者のパスワードを再設定')).not.toBeInTheDocument();
  await user.type(
    screen.getByLabelText('管理者（自分）の現在のパスワード'),
    'private-password-123',
  );
  await user.click(screen.getByRole('button', { name: 'キャンセル', exact: true }));
  expect(screen.queryByLabelText('管理者（自分）の現在のパスワード')).not.toBeInTheDocument();
  await user.click(screen.getByLabelText('家族のパスワードを再設定'));
  expect(screen.getByLabelText('管理者（自分）の現在のパスワード')).toHaveValue('');
});
