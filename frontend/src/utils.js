export const yen = (value) =>
  new Intl.NumberFormat('ja-JP', {
    style: 'currency',
    currency: 'JPY',
    maximumFractionDigits: 0,
  }).format(value);
export const currentMonth = () => {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
};
export function integer(value) {
  if (!/^-?\d+$/.test(String(value))) return null;
  const amount = Number(value);
  return Number.isSafeInteger(amount) && Math.abs(amount) <= 1e12 ? amount : null;
}
export const itemDraft = (item) => ({
  name: item.name,
  amount_jpy: String(item.amount_jpy),
  kind: item.kind,
  category_id: item.category_id ? String(item.category_id) : '',
});

export function draftFrom(receipt) {
  const legacySummary =
    receipt.status === 'draft' &&
    receipt.items.length === 1 &&
    receipt.items[0].kind === 'product' &&
    ['外食', 'レシート合計'].includes(receipt.items[0].name) &&
    receipt.items[0].amount_jpy === receipt.total_jpy
      ? receipt.items[0]
      : null;
  const summaryCategory = receipt.summary_category_id ?? legacySummary?.category_id;
  const items =
    receipt.status === 'confirmed' && receipt.entry_mode === 'summary'
      ? (receipt.detail_candidates ?? [])
      : receipt.items;
  return {
    purchase_date: receipt.purchase_date || '',
    store_name: receipt.store_name || '',
    total_jpy: receipt.total_jpy === null ? '' : String(receipt.total_jpy),
    payer_user_id: receipt.payer_user_id ? String(receipt.payer_user_id) : '',
    entry_mode:
      receipt.entry_mode ??
      (receipt.status === 'draft' && (receipt.summary_label || legacySummary)
        ? 'summary'
        : 'items'),
    summary_label: receipt.summary_label || legacySummary?.name || 'レシート合計',
    summary_category_id: summaryCategory ? String(summaryCategory) : '',
    items: items.map(itemDraft),
  };
}
export function prepare(draft, receipt, confirm) {
  const total = draft.total_jpy === '' ? null : integer(draft.total_jpy);
  if (draft.total_jpy !== '' && (total === null || total < 0))
    throw new Error('合計額は0円以上の整数で入力してください。');
  const summary = draft.entry_mode === 'summary';
  const entries = summary ? [] : draft.items;
  if (entries.length > 300) throw new Error('明細は300件以内にしてください。');
  const items = entries.map((item, index) => {
    const amount = integer(item.amount_jpy);
    if (!item.name.trim()) throw new Error(`${index + 1}行目の商品名を入力してください。`);
    if (amount === null || (item.kind === 'product' && amount < 0))
      throw new Error(`${index + 1}行目の金額を整数で入力してください。商品は0円以上です。`);
    return {
      name: item.name.trim(),
      amount_jpy: amount,
      kind: item.kind,
      category_id:
        item.kind === 'adjustment' || !item.category_id ? null : Number(item.category_id),
    };
  });
  if (confirm || receipt.status === 'confirmed') {
    if (!draft.purchase_date || !draft.store_name.trim() || total === null)
      throw new Error('購入日・店舗・合計額を入力してください。');
    if (summary) {
      if (!draft.summary_category_id) throw new Error('合計のカテゴリを選択してください。');
    } else {
      if (!items.some((item) => item.kind === 'product'))
        throw new Error('商品明細を1件以上登録してください。');
      if (items.some((item) => item.kind === 'product' && !item.category_id))
        throw new Error('すべての商品にカテゴリを指定してください。');
      if (items.reduce((sum, item) => sum + item.amount_jpy, 0) !== total)
        throw new Error('明細合計とレシート合計を一致させてください。');
    }
    if (receipt.wallet_mode === 'multiple' && !draft.payer_user_id)
      throw new Error('支払者を選択してください。');
  }
  const body = {
    purchase_date: draft.purchase_date || null,
    store_name: draft.store_name.trim() || null,
    total_jpy: total,
    entry_mode: summary ? 'summary' : 'items',
    ...(summary ? { summary_category_id: Number(draft.summary_category_id) || null } : { items }),
  };
  if (receipt.status === 'confirmed')
    body.payer_user_id = receipt.wallet_mode === 'multiple' ? Number(draft.payer_user_id) : null;
  return body;
}
