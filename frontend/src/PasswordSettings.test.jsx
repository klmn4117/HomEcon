import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import PasswordSettings from './PasswordSettings.jsx';

let calls, failure;
beforeEach(() => {
  calls = [];
  failure = false;
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path, options) => {
      calls.push([path, JSON.parse(options.body)]);
      return {
        ok: !failure,
        status: failure ? 400 : 204,
        json: async () => ({ detail: '現在のパスワードが違います' }),
      };
    }),
  );
});
async function fill(user, currentLabel = '現在のパスワード') {
  await user.type(screen.getByLabelText(currentLabel, { exact: true }), 'old-password-123');
  await user.type(screen.getByLabelText('新しいパスワード', { exact: true }), 'new-password-456');
  await user.type(
    screen.getByLabelText('新しいパスワードの確認', { exact: true }),
    'new-password-456',
  );
}

it('changes own password, clears fields and reports completion', async () => {
  const user = userEvent.setup(),
    onChanged = vi.fn();
  render(<PasswordSettings onChanged={onChanged} />);
  await fill(user);
  await user.click(screen.getByRole('button', { name: 'パスワードを変更', exact: true }));
  expect(calls).toEqual([
    ['/auth/password', { current_password: 'old-password-123', new_password: 'new-password-456' }],
  ]);
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText('新しいパスワード', { exact: true })).toHaveValue('');
});

it('validates confirmation locally and retains inputs after a wrong current password', async () => {
  const user = userEvent.setup(),
    onChanged = vi.fn();
  render(<PasswordSettings onChanged={onChanged} />);
  await fill(user);
  await user.type(screen.getByLabelText('新しいパスワードの確認'), 'x');
  await user.click(screen.getByRole('button', { name: 'パスワードを変更', exact: true }));
  expect(calls).toHaveLength(0);
  await user.clear(screen.getByLabelText('新しいパスワードの確認'));
  await user.type(screen.getByLabelText('新しいパスワードの確認'), 'new-password-456');
  failure = true;
  await user.click(screen.getByRole('button', { name: 'パスワードを変更', exact: true }));
  await screen.findByText('現在のパスワードが違います');
  expect(screen.getByLabelText('新しいパスワード', { exact: true })).toHaveValue(
    'new-password-456',
  );
  expect(onChanged).not.toHaveBeenCalled();
});

it('requires explicit confirmation and own password for an administrator reset', async () => {
  const user = userEvent.setup(),
    onChanged = vi.fn();
  const target = {
    id: 2,
    username: 'family',
    display_name: '家族',
    is_active: false,
    revision: 'a'.repeat(64),
  };
  render(<PasswordSettings target={target} onChanged={onChanged} />);
  await fill(user, '管理者（自分）の現在のパスワード');
  window.confirm.mockReturnValue(false);
  await user.click(screen.getByRole('button', { name: 'パスワードを再設定', exact: true }));
  expect(calls).toHaveLength(0);
  window.confirm.mockReturnValue(true);
  await user.click(screen.getByRole('button', { name: 'パスワードを再設定', exact: true }));
  expect(calls[0]).toEqual([
    '/users/2/password',
    {
      admin_password: 'old-password-123',
      new_password: 'new-password-456',
      expected_revision: target.revision,
    },
  ]);
  expect(onChanged).toHaveBeenCalledTimes(1);
});
