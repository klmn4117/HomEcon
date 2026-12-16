import { describe, expect, it } from 'vitest';
import { integer, prepare } from './utils.js';

const receipt = { status: 'draft', wallet_mode: 'single' };
const draft = {
  purchase_date: '2026-11-30',
  store_name: 'スーパー',
  total_jpy: '250',
  payer_user_id: '',
  items: [
    { name: '牛乳', amount_jpy: '300', kind: 'product', category_id: '1' },
    { name: '値引', amount_jpy: '-50', kind: 'adjustment', category_id: '' },
  ],
};

describe('receipt form validation', () => {
  it('preserves signed integer adjustments', () => {
    const body = prepare(draft, receipt, true);
    expect(body.items[1]).toMatchObject({ amount_jpy: -50, category_id: null });
    expect(body).not.toHaveProperty('payer_user_id');
  });
  it.each(['', '1.5', 'Infinity', '1e3', '1000000000001'])(
    'rejects invalid integer %s',
    (value) => {
      expect(integer(value)).toBeNull();
    },
  );
  it('requires total equality, categories, and multiple-wallet payer before confirming', () => {
    expect(() => prepare({ ...draft, total_jpy: '251' }, receipt, true)).toThrow('一致');
    expect(() =>
      prepare({ ...draft, items: [{ ...draft.items[0], category_id: '' }] }, receipt, true),
    ).toThrow('カテゴリ');
    expect(() => prepare(draft, { ...receipt, wallet_mode: 'multiple' }, true)).toThrow('支払者');
  });
  it('allows incomplete drafts but validates edits of confirmed receipts', () => {
    expect(
      prepare(
        { ...draft, purchase_date: '', store_name: '', total_jpy: '', items: [] },
        receipt,
        false,
      ),
    ).toMatchObject({ total_jpy: null, items: [] });
    expect(() =>
      prepare({ ...draft, total_jpy: '249' }, { ...receipt, status: 'confirmed' }, false),
    ).toThrow('一致');
  });
});
