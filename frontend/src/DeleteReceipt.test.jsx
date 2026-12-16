import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import DeleteReceipt from './DeleteReceipt.jsx';

const receipt = {
  id: 7,
  store_name: '確認用店',
  purchase_date: '2026-11-30',
  total_jpy: 500,
  status: 'confirmed',
  revision: 'a'.repeat(64),
};
let fail, finish;
beforeEach(() => {
  fail = false;
  finish = null;
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      if (finish) await finish;
      return {
        ok: !fail,
        status: fail ? 409 : 204,
        json: async () => ({ detail: '精算確定済みの月です' }),
      };
    }),
  );
});

it('requires acknowledgment, shows the persisted target and sends its revision', async () => {
  const user = userEvent.setup(),
    onDeleted = vi.fn();
  render(<DeleteReceipt receipt={receipt} dirty onDeleted={onDeleted} />);
  expect(screen.getByText('確認用店')).toBeInTheDocument();
  expect(screen.getByText(/未保存の変更も破棄/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'このレシートを削除', exact: true })).toBeDisabled();
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: 'このレシートを削除', exact: true }));
  await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1));
  expect(fetch).toHaveBeenCalledWith(
    `/receipts/7?expected_revision=${receipt.revision}`,
    expect.objectContaining({ method: 'DELETE' }),
  );
});

it('cancels without deleting and keeps failures visible for reloading', async () => {
  const user = userEvent.setup(),
    onCancel = vi.fn(),
    onDeleted = vi.fn(),
    onReload = vi.fn();
  render(
    <DeleteReceipt
      receipt={receipt}
      onCancel={onCancel}
      onDeleted={onDeleted}
      onReload={onReload}
    />,
  );
  await user.click(screen.getByRole('button', { name: '削除をやめる', exact: true }));
  expect(onCancel).toHaveBeenCalledTimes(1);
  expect(fetch).not.toHaveBeenCalled();
  fail = true;
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: 'このレシートを削除', exact: true }));
  await screen.findByText(/削除できませんでした/);
  expect(onDeleted).not.toHaveBeenCalled();
  expect(screen.getByRole('checkbox')).not.toBeChecked();
  await user.click(screen.getByRole('button', { name: '最新情報を読み直す', exact: true }));
  expect(onReload).toHaveBeenCalledTimes(1);
});

it('blocks duplicate submissions and cancellation while deleting', async () => {
  const user = userEvent.setup(),
    onBusyChange = vi.fn();
  let release;
  finish = new Promise((resolve) => {
    release = resolve;
  });
  render(<DeleteReceipt receipt={receipt} onDeleted={vi.fn()} onBusyChange={onBusyChange} />);
  await user.click(screen.getByRole('checkbox'));
  await user.click(screen.getByRole('button', { name: 'このレシートを削除', exact: true }));
  expect(screen.getByRole('button', { name: '削除をやめる' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '削除中…' })).toBeDisabled();
  expect(onBusyChange).toHaveBeenLastCalledWith(true);
  release();
  await waitFor(() => expect(onBusyChange).toHaveBeenLastCalledWith(false));
  expect(fetch).toHaveBeenCalledTimes(1);
});
