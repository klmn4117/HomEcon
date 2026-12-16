import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import App from './App.jsx';
import { yen } from './utils.js';

it('logs in, renders monthly report, and drills down into confirmed receipts', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path) => {
      const users = [
        { id: 2, display_name: '家族', is_admin: false, is_active: true },
        { id: 1, display_name: '管理者', is_admin: true, is_active: true },
      ];
      const members = users.map(({ id, display_name }) => ({
        user_id: id,
        display_name,
        weight: '1',
      }));
      const data =
        path === '/auth/login'
          ? { access_token: 'test' }
          : path === '/auth/me'
            ? users[0]
            : path === '/users'
              ? users
              : path === '/settings/wallet'
                ? {
                    current_mode: 'multiple',
                    next_month: '2027-01',
                    next_mode: 'multiple',
                    changes: [],
                  }
                : path.startsWith('/settlements/monthly')
                  ? {
                      wallet_mode: 'multiple',
                      status: 'unconfirmed',
                      issues: [],
                      confirmation_blockers: [],
                      members,
                      transfers: [],
                      payment_plan: [{ from_user_id: 2, to_user_id: 1, amount_jpy: 100 }],
                    }
                  : path.startsWith('/reports')
                    ? {
                        total_jpy: 550,
                        receipt_count: 2,
                        wallet_mode: 'multiple',
                        difference_jpy: 150,
                        previous_month: '2026-10',
                        previous_total_jpy: 400,
                        adjustment_jpy: -50,
                        categories: [
                          { category_id: 1, name: '食品', amount_jpy: 600, is_active: true },
                        ],
                        payments: [],
                      }
                    : [];
      return { ok: true, status: 200, json: async () => data };
    }),
  );
  const user = userEvent.setup();
  render(<App />);
  await user.type(screen.getByLabelText('ユーザー名'), 'family');
  await user.type(screen.getByLabelText('パスワード'), 'password');
  await user.click(screen.getByRole('button', { name: 'ログイン' }));
  await screen.findByText(yen(550));
  const camera = screen.getByLabelText('レシートを撮影');
  const picker = screen.getByLabelText('レシート画像');
  const openCamera = vi.spyOn(camera, 'click');
  const openPicker = vi.spyOn(picker, 'click');
  expect(camera).toHaveAttribute('capture', 'environment');
  expect(picker).not.toHaveAttribute('capture');
  const register = screen.getByRole('button', { name: /レシートを登録/ });
  const tabs = screen.getByRole('navigation', { name: 'メインメニュー' });
  expect(screen.getByRole('banner')).toContainElement(register);
  expect(tabs).not.toContainElement(register);
  expect(register.compareDocumentPosition(tabs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.queryByRole('button', { name: '画像を選ぶ' })).not.toBeInTheDocument();
  await user.click(register);
  expect(openCamera).not.toHaveBeenCalled();
  expect(openPicker).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'カメラで撮る' }));
  expect(register).toHaveAttribute('aria-expanded', 'false');
  await user.click(register);
  await user.click(screen.getByRole('button', { name: '画像を選ぶ' }));
  expect(openCamera).toHaveBeenCalledOnce();
  expect(openPicker).toHaveBeenCalledOnce();
  await user.click(register);
  await user.tab();
  await user.keyboard('{Escape}');
  expect(register).toHaveFocus();
  expect(register).toHaveAttribute('aria-expanded', 'false');
  await screen.findByText('家族 から 管理者 へ');
  expect(screen.queryByRole('button', { name: '精算・財布' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '設定', exact: true }));
  await screen.findByRole('heading', { name: '財布の設定' });
  expect(screen.getByLabelText('家族の負担割合')).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'ユーザー設定' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '月次集計' }));
  await user.click(await screen.findByRole('button', { name: /食品/ }));
  await screen.findByText('食品のレシート');
  expect(
    fetch.mock.calls.some(
      ([path]) =>
        path.startsWith('/receipts?') &&
        path.includes('category_id=1') &&
        path.includes('status=confirmed'),
    ),
  ).toBe(true);
});

it('lets a regular user change their password and returns to login', async () => {
  sessionStorage.setItem('household-token', 'old-session');
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path) => {
      const data =
        path === '/auth/me'
          ? { id: 2, display_name: '家族', is_admin: false }
          : { total_jpy: 0, receipt_count: 0, wallet_mode: 'single', categories: [], payments: [] };
      return { ok: true, status: path === '/auth/password' ? 204 : 200, json: async () => data };
    }),
  );
  const user = userEvent.setup();
  render(<App />);
  await user.click(await screen.findByLabelText('アカウントのパスワード変更'));
  await user.type(screen.getByLabelText('現在のパスワード', { exact: true }), 'old-password-123');
  await user.type(screen.getByLabelText('新しいパスワード', { exact: true }), 'new-password-456');
  await user.type(
    screen.getByLabelText('新しいパスワードの確認', { exact: true }),
    'new-password-456',
  );
  await user.click(screen.getByRole('button', { name: 'パスワードを変更', exact: true }));
  await screen.findByText('パスワードを変更しました。新しいパスワードでログインしてください。');
  expect(sessionStorage.getItem('household-token')).toBeNull();
  expect(screen.getByLabelText('パスワード', { exact: true })).toHaveValue('');
});

it('returns to the refreshed history and shows deletion success', async () => {
  sessionStorage.setItem('household-token', 'test');
  const receipt = {
    id: 1,
    purchase_date: '2026-11-30',
    store_name: '削除対象店',
    total_jpy: 500,
    status: 'draft',
    ocr_status: 'review',
    items: [],
    revision: 'a'.repeat(64),
  };
  let deleted = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path, options = {}) => {
      if (options.method === 'DELETE') {
        deleted = true;
        return { ok: true, status: 204 };
      }
      if (path.endsWith('/image'))
        return { ok: true, status: 200, blob: async () => new Blob(['image']) };
      const data =
        path === '/auth/me'
          ? { id: 2, display_name: '家族', is_admin: false }
          : path === '/users'
            ? []
            : path.startsWith('/categories')
              ? []
              : path === '/receipts/1'
                ? receipt
                : path.startsWith('/receipts?')
                  ? deleted
                    ? []
                    : [receipt]
                  : {
                      total_jpy: 0,
                      receipt_count: 0,
                      wallet_mode: 'single',
                      month_locked: false,
                      categories: [],
                      payments: [],
                    };
      return { ok: true, status: 200, json: async () => data };
    }),
  );
  const user = userEvent.setup();
  render(<App />);
  await user.click(await screen.findByRole('button', { name: 'レシート', exact: true }));
  await user.click(await screen.findByRole('button', { name: /削除対象店/ }));
  await user.click(await screen.findByRole('button', { name: 'レシートを削除', exact: true }));
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: 'このレシートを削除', exact: true }));
  await screen.findByText('レシートを削除しました。集計にも反映されます。');
  await screen.findByText('該当するレシートはありません。');
});
