import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import Review from './Review.jsx';

const original = {
  id: 1,
  revision: 'a'.repeat(64),
  purchase_date: '2026-11-30',
  store_name: 'スーパー',
  total_jpy: 250,
  status: 'draft',
  ocr_status: 'review',
  wallet_mode: 'single',
  month_locked: false,
  payer_user_id: null,
  items: [{ id: 1, line_no: 1, name: '牛乳', amount_jpy: 250, kind: 'product', category_id: 1 }],
};
let calls, stored, detailEdit, rejectConfirmation;
beforeEach(() => {
  calls = [];
  stored = structuredClone(original);
  detailEdit = null;
  rejectConfirmation = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (path, options = {}) => {
      calls.push([path, options]);
      let data;
      if (path.endsWith('/image')) return { ok: true, blob: async () => new Blob(['image']) };
      if (path.startsWith('/categories')) data = [{ id: 1, name: '食品', is_active: true }];
      else if (path === '/users') data = [{ id: 1, display_name: '家族', is_active: true }];
      else if (path.startsWith('/reports')) data = { wallet_mode: 'single', month_locked: false };
      else if (path.endsWith('/detail-edit/ocr')) {
        detailEdit = { ...JSON.parse(options.body), ocr_status: 'pending', candidates: [] };
        data = detailEdit;
      } else if (path.endsWith('/detail-edit')) {
        if (options.method === 'PUT') {
          detailEdit = {
            ocr_status: 'idle',
            candidates: [],
            ...detailEdit,
            ...JSON.parse(options.body),
          };
        }
        data = detailEdit;
      } else if (path.endsWith('/confirm')) {
        if (rejectConfirmation)
          return { ok: false, status: 409, json: async () => ({ detail: '確定月です' }) };
        stored.status = 'confirmed';
        data = stored;
      } else if (options.method === 'PATCH') {
        stored = { ...stored, ...JSON.parse(options.body) };
        data = stored;
      } else data = stored;
      return { ok: true, status: 200, json: async () => structuredClone(data) };
    }),
  );
});

it('saves reviewed values before confirmation and displays success', async () => {
  const user = userEvent.setup();
  render(<Review id={1} onClose={() => {}} />);
  await screen.findByDisplayValue('スーパー');
  const store = screen.getByLabelText('店舗名');
  await user.clear(store);
  await user.type(store, '修正した店舗');
  await user.click(screen.getByRole('button', { name: '確定して集計に反映' }));
  await screen.findByText('確定しました。月次集計に反映されました。');
  const writes = calls.filter(([, options]) => ['PATCH', 'POST'].includes(options.method));
  expect(writes.map(([path]) => path)).toEqual(['/receipts/1', '/receipts/1/confirm']);
  expect(JSON.parse(writes[0][1].body).store_name).toBe('修正した店舗');
});

it('blocks confirmation when the amount differs and leaves draft saving available', async () => {
  const user = userEvent.setup();
  render(<Review id={1} onClose={() => {}} />);
  await screen.findByDisplayValue('スーパー');
  const total = screen.getByLabelText('レシート合計（円）');
  await user.clear(total);
  await user.type(total, '251');
  expect(screen.getByRole('button', { name: '確定して集計に反映' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '下書きを保存' })).toBeEnabled();
  expect(calls.some(([path]) => path.endsWith('/confirm'))).toBe(false);
});

it('retains saved draft and explains confirmation failure', async () => {
  rejectConfirmation = true;
  const user = userEvent.setup();
  render(<Review id={1} onClose={() => {}} />);
  await screen.findByDisplayValue('スーパー');
  await waitFor(() =>
    expect(screen.getByRole('button', { name: '確定して集計に反映' })).toBeEnabled(),
  );
  await user.click(screen.getByRole('button', { name: '確定して集計に反映' }));
  await screen.findByText(/下書きは保存しましたが、確定できませんでした/);
  expect(screen.getByLabelText('店舗名')).toHaveValue('スーパー');
});

it('makes a confirmed settlement month read-only', async () => {
  stored.status = 'confirmed';
  stored.month_locked = true;
  render(<Review id={1} onClose={() => {}} />);
  await screen.findByDisplayValue('スーパー');
  expect(screen.getByLabelText('店舗名')).toBeDisabled();
  expect(screen.getByRole('button', { name: '変更を保存' })).toBeDisabled();
});

it('opens deletion without changing or saving the draft and restores it on cancel', async () => {
  const user = userEvent.setup();
  render(<Review id={1} onClose={vi.fn()} />);
  await user.clear(await screen.findByLabelText('店舗名'));
  await user.type(screen.getByLabelText('店舗名'), '未保存の店舗');
  await user.click(screen.getByRole('button', { name: 'レシートを削除', exact: true }));
  await screen.findByRole('region', { name: 'レシート削除の確認' });
  expect(screen.getByText('スーパー')).toBeInTheDocument();
  expect(screen.getByLabelText('店舗名')).toBeDisabled();
  await user.click(screen.getByRole('button', { name: '削除をやめる', exact: true }));
  expect(screen.getByLabelText('店舗名')).toHaveValue('未保存の店舗');
  expect(calls.some(([, options]) => ['DELETE', 'PATCH', 'POST'].includes(options.method))).toBe(
    false,
  );
});

it('prevents deleting receipts in a settled month or while OCR is running', async () => {
  stored.month_locked = true;
  const { unmount } = render(<Review id={1} onClose={vi.fn()} />);
  await screen.findByLabelText('店舗名');
  expect(screen.getByRole('button', { name: 'レシートを削除', exact: true })).toBeDisabled();
  unmount();
  stored.month_locked = false;
  stored.ocr_status = 'processing';
  render(<Review id={1} onClose={vi.fn()} />);
  await screen.findByLabelText('店舗名');
  expect(screen.getByRole('button', { name: 'レシートを削除', exact: true })).toBeDisabled();
});

it('shows one total category and exposes only individual categories while details are open', async () => {
  const user = userEvent.setup();
  stored.summary_label = 'レシート合計';
  render(<Review id={1} onClose={() => {}} />);
  expect(await screen.findByLabelText('合計のカテゴリ')).toBeInTheDocument();
  expect(screen.queryByLabelText('1行目のカテゴリ')).not.toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('合計のカテゴリ'), '1');
  await user.click(screen.getByRole('button', { name: '明細を表示' }));
  expect(screen.queryByLabelText('合計のカテゴリ')).not.toBeInTheDocument();
  expect(screen.getByLabelText('1行目のカテゴリ')).toHaveValue('1');
  const item = screen.getByLabelText('1行目の商品名');
  await user.clear(item);
  await user.type(item, '明細の補足');
  await user.click(screen.getByRole('button', { name: '明細を閉じる' }));
  expect(screen.getByLabelText('合計のカテゴリ')).toHaveValue('1');
  await user.click(screen.getByRole('button', { name: '明細を表示' }));
  expect(screen.getByLabelText('1行目の商品名')).toHaveValue('明細の補足');
  await user.click(screen.getByRole('button', { name: '下書きを保存' }));
  await screen.findByText('下書きを保存しました。');
  const payload = JSON.parse(calls.find(([, request]) => request.method === 'PATCH')[1].body);
  expect(payload.entry_mode).toBe('items');
  expect(payload).not.toHaveProperty('summary_category_id');
});

it('saves a total category without replacing OCR detail candidates in a draft', async () => {
  const user = userEvent.setup();
  stored.store_name = '飲食店';
  stored.summary_label = '外食';
  stored.summary_category_id = 1;
  render(<Review id={1} onClose={() => {}} />);
  expect(await screen.findByLabelText('合計のカテゴリ')).toHaveValue('1');
  const total = screen.getByLabelText('レシート合計（円）');
  await user.clear(total);
  await user.type(total, '300');
  await user.click(screen.getByRole('button', { name: '下書きを保存' }));
  await screen.findByText('下書きを保存しました。');
  const payload = JSON.parse(calls.find(([, request]) => request.method === 'PATCH')[1].body);
  expect(payload).toMatchObject({ entry_mode: 'summary', summary_category_id: 1, total_jpy: 300 });
  expect(payload).not.toHaveProperty('items');
  await user.click(screen.getByRole('button', { name: '明細を表示' }));
  expect(screen.getByLabelText('1行目の商品名')).toHaveValue('牛乳');
});

it('edits a confirmed total using retained details and replaces it only on save', async () => {
  const user = userEvent.setup();
  stored = {
    ...stored,
    status: 'confirmed',
    entry_mode: 'summary',
    summary_label: 'レシート合計',
    summary_category_id: 1,
    items: [{ ...stored.items[0], name: 'レシート合計' }],
    detail_candidates: [{ ...stored.items[0], category_id: null }],
  };
  render(<Review id={1} onClose={() => {}} />);
  await user.click(await screen.findByRole('button', { name: '明細別に変更' }));
  expect(screen.queryByLabelText('合計のカテゴリ')).not.toBeInTheDocument();
  expect(screen.getByLabelText('1行目の商品名')).toHaveValue('牛乳');
  expect(screen.getByRole('button', { name: '明細別で登録' })).toBeDisabled();
  expect(calls.some(([, options]) => options.method === 'PATCH')).toBe(false);
  await user.selectOptions(screen.getByLabelText('1行目のカテゴリ'), '1');
  await user.click(screen.getByRole('button', { name: '明細別で登録' }));
  await screen.findByText('変更を保存しました。集計も更新されています。');
  const [path, options] = calls.find(([, request]) => request.method === 'PATCH');
  expect(path).toBe(`/receipts/1?expected_revision=${original.revision}`);
  expect(JSON.parse(options.body)).toMatchObject({
    entry_mode: 'items',
    items: [{ name: '牛乳', amount_jpy: 250, category_id: 1 }],
  });
});

it('offers OCR or manual input when a confirmed total has no retained detail candidates', async () => {
  const user = userEvent.setup();
  stored.status = 'confirmed';
  stored.entry_mode = 'summary';
  stored.summary_category_id = 1;
  stored.image_available = true;
  render(<Review id={1} onClose={() => {}} />);
  await user.click(await screen.findByRole('button', { name: '明細別に変更' }));
  expect(screen.getByRole('button', { name: /明細を追加/ })).toBeEnabled();
  expect(screen.queryByLabelText('1行目の商品名')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '元画像から明細を読み直す' }));
  await screen.findByText('明細を読み取り中です。この画面を離れても続きます。');
  expect(screen.getByRole('button', { name: /明細を追加/ })).toBeEnabled();
  expect(screen.getByRole('button', { name: '明細別で登録' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: '変更を下書き保存' }));
  await screen.findByText('変更を下書きに保存しました。');
  detailEdit.ocr_status = 'review';
  detailEdit.candidates = original.items;
  expect(await screen.findByLabelText('1行目の商品名', {}, { timeout: 3500 })).toHaveValue('牛乳');
  expect(calls.some(([, options]) => options.method === 'PATCH')).toBe(false);
});

it('restores manual edits on reopen and leaves completed OCR suggestions available', async () => {
  stored.status = 'confirmed';
  stored.entry_mode = 'summary';
  detailEdit = {
    base_revision: original.revision,
    ocr_status: 'review',
    candidates: original.items,
    draft: {
      purchase_date: stored.purchase_date,
      store_name: stored.store_name,
      total_jpy: '250',
      payer_user_id: '',
      items: [{ name: '手入力した商品', amount_jpy: '', kind: 'product', category_id: '' }],
    },
  };
  render(<Review id={1} onClose={() => {}} />);
  expect(await screen.findByLabelText('1行目の商品名')).toHaveValue('手入力した商品');
  expect(screen.getByRole('button', { name: '読み取り結果を使う' })).toBeEnabled();
  expect(screen.getByRole('button', { name: '明細別で登録' })).toBeDisabled();
});
