import Prose from './Prose';
import useFormScroll from './useFormScroll.js';
import React, { useEffect, useRef, useState } from 'react';
import CalendarField from './CalendarField.jsx';
import { api } from './api.js';
import DeleteReceipt from './DeleteReceipt.jsx';
import { draftFrom, integer, itemDraft, prepare, yen } from './utils.js';

const emptyItem = () => ({ name: '', amount_jpy: '', kind: 'product', category_id: '' });

const manualReceipt = {
  status: 'draft',
  entry_mode: 'summary',
  ocr_status: 'completed',
  image_available: false,
  total_jpy: null,
  items: [],
};

export default function Review({
  id,
  user,
  onClose,
  onDirtyChange,
  onBusyChange,
  onDeleted,
  onCreated,
}) {
  const manual = id == null;
  const [receipt, setReceipt] = useState(() => (manual ? manualReceipt : null));
  const [draft, setDraft] = useState(() => (manual ? draftFrom(manualReceipt) : null));
  const [detailEdit, setDetailEdit] = useState(null);
  const [categories, setCategories] = useState([]);
  const [users, setUsers] = useState([]);
  const [context, setContext] = useState({ loading: true });
  const [image, setImage] = useState(null);
  const [imageError, setImageError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [zoom, setZoom] = useState(false);
  const [reload, setReload] = useState(0);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteHeading, revealDelete] = useFormScroll();
  const [newItemHeading, revealNewItem] = useFormScroll();
  useEffect(() => {
    onBusyChange?.(busy);
  }, [busy, onBusyChange]);
  useEffect(
    () => () => {
      onBusyChange?.(false);
      onDirtyChange?.(false);
    },
    [onBusyChange, onDirtyChange],
  );
  const zoomClose = useRef(null);
  const zoomButton = useRef(null);
  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);
  useEffect(() => {
    const prevent = (event) => {
      event.preventDefault();
      event.returnValue = '';
    };
    if (dirty) window.addEventListener('beforeunload', prevent);
    return () => window.removeEventListener('beforeunload', prevent);
  }, [dirty]);
  useEffect(() => {
    const controller = new AbortController();
    let timer;
    setError('');
    Promise.all([
      api('/categories?include_inactive=true', { signal: controller.signal }),
      api('/users', { signal: controller.signal }),
    ])
      .then(([cats, people]) => {
        setCategories(cats);
        setUsers(people);
      })
      .catch((err) => {
        if (err.name !== 'AbortError') setError(err.message);
      });
    async function load() {
      try {
        const row = await api(`/receipts/${id}`, { signal: controller.signal });
        const edit =
          row.status === 'confirmed' && row.entry_mode === 'summary'
            ? await api(`/receipts/${id}/detail-edit`, { signal: controller.signal })
            : null;
        if (controller.signal.aborted) return;
        setReceipt(row);
        setDetailEdit(edit);
        const initial = draftFrom(row);
        setDraft(
          edit
            ? {
                ...initial,
                ...edit.draft,
                entry_mode: 'items',
                items: edit.draft.items.length ? edit.draft.items : edit.candidates.map(itemDraft),
              }
            : initial,
        );
        setDirty(false);
        if (row.ocr_status === 'pending' || row.ocr_status === 'processing')
          timer = setTimeout(load, 1800);
      } catch (err) {
        if (err.name !== 'AbortError') setError(err.message);
      }
    }
    if (!manual) load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [id, reload, manual]);
  const detailReading = ['pending', 'processing'].includes(detailEdit?.ocr_status);
  useEffect(() => {
    if (!detailReading) return;
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const edit = await api(`/receipts/${id}/detail-edit`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setDetailEdit(edit);
        if (edit?.ocr_status === 'review') {
          setDraft((previous) =>
            previous.items.length
              ? previous
              : {
                  ...previous,
                  items: edit.candidates.map(itemDraft),
                },
          );
          setNotice('明細の読み取りが終わりました。内容を確認して登録できます。');
        }
        if (['pending', 'processing'].includes(edit?.ocr_status)) timer = setTimeout(poll, 1800);
      } catch (err) {
        if (err.name !== 'AbortError' && err.status !== 401) timer = setTimeout(poll, 3000);
      }
    }
    poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [id, detailReading]);
  const hasImage = receipt?.image_available === true;
  useEffect(() => {
    if (!hasImage) return;
    const controller = new AbortController();
    let url;
    api(`/receipts/${id}/image`, { signal: controller.signal, blob: true })
      .then((blob) => {
        if (controller.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setImage(url);
      })
      .catch((err) => {
        if (err.name !== 'AbortError')
          setImageError('元画像を表示できません。手動での確認・修正は続けられます。');
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [id, hasImage]);
  const selectedMonth = draft?.purchase_date?.slice(0, 7);
  useEffect(() => {
    const controller = new AbortController();
    if (!selectedMonth) {
      setContext({ wallet_mode: 'single', month_locked: false });
      return;
    }
    setContext({ loading: true });
    api(`/reports/monthly?month=${selectedMonth}`, { signal: controller.signal })
      .then((row) => setContext({ wallet_mode: row.wallet_mode, month_locked: row.month_locked }))
      .catch((err) => {
        if (err.name !== 'AbortError') setContext({ error: err.message });
      });
    return () => controller.abort();
  }, [selectedMonth]);
  useEffect(() => {
    if (!zoom) return;
    zoomClose.current?.focus();
    const close = (event) => {
      if (event.key === 'Escape') {
        setZoom(false);
        zoomButton.current?.focus();
      }
      if (event.key === 'Tab') {
        event.preventDefault();
        zoomClose.current?.focus();
      }
    };
    document.addEventListener('keydown', close);
    return () => document.removeEventListener('keydown', close);
  }, [zoom]);
  function change(key, value) {
    setDraft((previous) => ({ ...previous, [key]: value }));
    setDirty(true);
    setNotice('');
  }
  function changeItem(index, key, value) {
    change(
      'items',
      draft.items.map((item, n) =>
        n === index
          ? {
              ...item,
              [key]: value,
              ...(key === 'kind' && value === 'adjustment' ? { category_id: '' } : {}),
            }
          : item,
      ),
    );
  }
  async function save(confirm = false) {
    setError('');
    setNotice('');
    let body;
    try {
      body = prepare(draft, { ...receipt, wallet_mode: context.wallet_mode }, confirm);
      if (receipt.status === 'confirmed' && canChoosePayer) {
        body.payer_user_id = draft.payer_user_id ? Number(draft.payer_user_id) : null;
      }
    } catch (err) {
      setError(err.message);
      return;
    }
    setBusy(true);
    const payer =
      canChoosePayer && draft.payer_user_id ? { payer_user_id: Number(draft.payer_user_id) } : {};
    let saved = false;
    try {
      if (manual) {
        const row = await api('/receipts/manual', {
          method: 'POST',
          body: {
            receipt: body,
            confirmation: confirm ? payer : null,
          },
        });
        setDirty(false);
        onCreated(row);
        return;
      }
      const revision = converting
        ? `?expected_revision=${detailEdit?.base_revision ?? receipt.revision}`
        : '';
      let row = await api(`/receipts/${id}${revision}`, { method: 'PATCH', body });
      saved = true;
      setReceipt(row);
      if (converting) setDetailEdit(null);
      const refreshed = draftFrom(row);
      setDraft({
        ...refreshed,
        items: draft.entry_mode === 'summary' ? draft.items : refreshed.items,
        payer_user_id: draft.payer_user_id,
      });
      setDirty(false);
      if (confirm) {
        row = await api(`/receipts/${id}/confirm`, {
          method: 'POST',
          body: payer,
        });
        setReceipt(row);
        setDraft(draftFrom(row));
      }
      setNotice(
        confirm
          ? '確定しました。月次集計に反映されました。'
          : row.status === 'confirmed'
            ? '変更を保存しました。集計も更新されています。'
            : '下書きを保存しました。',
      );
    } catch (err) {
      setError(
        saved && confirm
          ? `下書きは保存しましたが、確定できませんでした。${err.message}`
          : err.message,
      );
    } finally {
      setBusy(false);
    }
  }
  async function retry() {
    setBusy(true);
    setError('');
    try {
      const revision = receipt.revision ? `?expected_revision=${receipt.revision}` : '';
      await api(`/receipts/${id}/ocr/retry${revision}`, { method: 'POST' });
      setDirty(false);
      setNotice('');
      setReload((n) => n + 1);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  async function saveDetailDraft(read = false) {
    setBusy(true);
    setError('');
    try {
      const { purchase_date, store_name, total_jpy, payer_user_id, items } = draft;
      const edit = await api(`/receipts/${id}/detail-edit${read ? '/ocr' : ''}`, {
        method: read ? 'POST' : 'PUT',
        body: {
          base_revision: detailEdit?.base_revision ?? receipt.revision,
          draft: { purchase_date, store_name, total_jpy, payer_user_id, items },
        },
      });
      setDetailEdit(edit);
      setDirty(false);
      setNotice(
        read
          ? '明細の読み取りを受け付けました。他の操作もできます。'
          : '変更を下書きに保存しました。',
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  async function discardDetailDraft() {
    if (!window.confirm('明細変更の下書きを破棄しますか？')) return;
    setBusy(true);
    setError('');
    try {
      await api(`/receipts/${id}/detail-edit`, { method: 'DELETE' });
      setDetailEdit(null);
      setDraft(draftFrom(receipt));
      setDirty(false);
      setNotice('明細変更の下書きを破棄しました。');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  const processing = receipt && ['pending', 'processing'].includes(receipt.ocr_status);
  const locked = receipt?.status === 'confirmed' && receipt.month_locked;
  const blocked =
    busy ||
    deleteOpen ||
    processing ||
    locked ||
    context.loading ||
    Boolean(context.error) ||
    context.month_locked;
  const aggregate = draft?.entry_mode === 'summary';
  const selectedCategories = new Set(
    aggregate
      ? [draft.summary_category_id]
      : draft?.items.filter((item) => item.kind === 'product').map((item) => item.category_id),
  );
  const hasPersonal = categories.some(
    (category) =>
      category.include_in_settlement === false && selectedCategories.has(String(category.id)),
  );
  const showPayer = context.wallet_mode === 'multiple' || hasPersonal;
  const canChooseOtherPayers = user?.is_admin !== false;
  const payerReadOnly =
    !canChooseOtherPayers && receipt?.payer_user_id != null && receipt.payer_user_id !== user.id;
  const canChoosePayer = showPayer && !payerReadOnly;
  const payerOptions = users.filter(
    (person) =>
      (canChooseOtherPayers || person.id === user.id) &&
      (person.is_active || String(person.id) === draft?.payer_user_id),
  );
  const confirmedSummary = receipt?.status === 'confirmed' && receipt.entry_mode === 'summary';
  const converting = confirmedSummary && !aggregate;
  const staleDetail = converting && detailEdit && detailEdit.base_revision !== receipt.revision;
  const ocrItems = detailEdit?.candidates.map(itemDraft) ?? [];
  const showOcrItems =
    ocrItems.length > 0 && JSON.stringify(ocrItems) !== JSON.stringify(draft.items);
  const total = draft?.total_jpy === '' ? null : integer(draft?.total_jpy);
  const sum = aggregate
    ? (total ?? 0)
    : (draft?.items.reduce((value, item) => value + (integer(item.amount_jpy) ?? 0), 0) ?? 0);
  const difference = total === null ? null : total - sum;
  const unclassified = aggregate
    ? draft.summary_category_id
      ? 0
      : 1
    : (draft?.items.filter((item) => item.kind === 'product' && !item.category_id).length ?? 0);
  let confirmError = '';
  if (receipt && draft) {
    try {
      prepare(draft, { ...receipt, wallet_mode: context.wallet_mode }, true);
    } catch (err) {
      confirmError = err.message;
    }
  }
  const incomplete =
    receipt && (!receipt.purchase_date || !receipt.store_name || receipt.total_jpy === null);
  const canRetry = hasImage && receipt?.status === 'draft' && !processing;
  const retryAction = canRetry ? (
    <button
      type="button"
      disabled={busy || deleteOpen}
      title="未保存の編集と前回の読み取り結果を破棄して読み直します"
      onClick={retry}
    >
      読取再試行
    </button>
  ) : null;
  return (
    <>
      <div className="review-top">
        <button
          className="text-button"
          disabled={busy}
          onClick={() => {
            if (!dirty || window.confirm('未保存の変更を破棄して一覧に戻りますか？')) onClose();
          }}
        >
          {manual ? 'キャンセル' : '一覧に戻る'}
        </button>
        <span className="small muted">
          {manual ? '画像なしの新規登録' : `レシート #${id}`}
          {dirty && ' · 未保存の変更あり'}
        </span>
      </div>
      {error && (
        <div className="notice error" role="alert">
          <Prose>{error}</Prose>
          {!receipt && <button onClick={() => setReload((n) => n + 1)}>再読み込み</button>}
        </div>
      )}
      {notice && (
        <div className="notice success" role="status">
          <Prose>{notice}</Prose>
        </div>
      )}
      {!receipt || !draft ? (
        !error && (
          <p className="loading" role="status">
            レシートを読み込んでいます…
          </p>
        )
      ) : (
        <>
          {processing && (
            <div className="notice" role="status">
              画像を読み取り中…
            </div>
          )}
          {canRetry && incomplete && receipt.ocr_status === 'review' && (
            <div className="notice warning">
              <p>
                <Prose>
                  読み取れなかった項目があります。画像が見切れている場合は撮り直すか、元のレシートを確認して入力してください。
                </Prose>
              </p>
            </div>
          )}
          {receipt.ocr_status === 'failed' && (
            <div className="notice warning">
              <strong>
                <Prose>読み取れませんでした。再試行するか、手入力してください。</Prose>
              </strong>
            </div>
          )}
          {(locked || context.month_locked) && (
            <div className="notice warning">
              <Prose>
                {'精算確定済みの月です。' +
                  (receipt.status === 'draft'
                    ? '購入日を修正する場合は、別の未確定月を選んでください。'
                    : '')}
              </Prose>
            </div>
          )}
          {context.error && (
            <div className="notice error" role="alert">
              <Prose>{'月の設定を確認できません。' + context.error}</Prose>
            </div>
          )}
          {!manual && (
            <section className="receipt-delete-actions">
              {processing && <p className="small muted">読み取り中は削除できません。</p>}
              {retryAction}
              <button
                type="button"
                className="danger-outline"
                disabled={
                  busy || processing || receipt.month_locked || !receipt.revision || deleteOpen
                }
                onClick={() => {
                  setDeleteOpen(true);
                  revealDelete();
                }}
              >
                レシートを削除
              </button>
            </section>
          )}
          {deleteOpen && (
            <DeleteReceipt
              headingRef={deleteHeading}
              receipt={receipt}
              dirty={dirty}
              onBusyChange={setBusy}
              onDeleted={onDeleted || onClose}
              onCancel={() => setDeleteOpen(false)}
              onReload={() => {
                if (dirty && !window.confirm('未保存の変更を破棄して最新情報を読み直しますか？'))
                  return;
                setDeleteOpen(false);
                setReload((n) => n + 1);
              }}
            />
          )}
          <div className="review-layout">
            {hasImage && (
              <section className="panel image-panel">
                <div className="section-heading">
                  <h2>元のレシート</h2>
                  <button ref={zoomButton} disabled={!image} onClick={() => setZoom(true)}>
                    拡大表示
                  </button>
                </div>
                {image ? (
                  <div className="image-well">
                    <img src={image} alt="確認用の元レシート" />
                  </div>
                ) : (
                  <p className="muted">
                    <Prose>{imageError || '画像を読み込んでいます…'}</Prose>
                  </p>
                )}
              </section>
            )}
            <form
              className="review-form"
              onSubmit={(event) => {
                event.preventDefault();
                if (!blocked) save(false);
              }}
            >
              <section className="panel">
                <div className="section-heading">
                  <h2>{manual ? '支払いの情報' : '買い物の情報'}</h2>
                  <span className={`pill ${receipt.status === 'confirmed' ? 'success' : ''}`}>
                    {receipt.status === 'confirmed' ? '確定済み' : '確認待ち'}
                  </span>
                </div>
                <fieldset disabled={busy || processing || locked || deleteOpen}>
                  <div className="form-grid receipt-details-fields">
                    <label>
                      購入日
                      <CalendarField
                        aria-label="購入日"
                        type="date"
                        min="0001-01-01"
                        max="9998-12-31"
                        value={draft.purchase_date}
                        onChange={(e) => change('purchase_date', e.target.value)}
                      />
                    </label>
                    <label>
                      レシート合計（円）
                      <input
                        aria-label="レシート合計（円）"
                        inputMode="numeric"
                        value={draft.total_jpy}
                        onChange={(e) => change('total_jpy', e.target.value)}
                      />
                    </label>
                    <label className="span-two">
                      {manual ? '店舗名・支払先' : '店舗名'}
                      <input
                        aria-label={manual ? '店舗名・支払先' : '店舗名'}
                        maxLength={200}
                        value={draft.store_name}
                        onChange={(e) => change('store_name', e.target.value)}
                      />
                    </label>
                    {canChoosePayer && (
                      <label className="span-two">
                        {context.wallet_mode === 'multiple' ? '支払者' : '支払者（任意）'}
                        <select
                          aria-label="支払者"
                          value={draft.payer_user_id}
                          onChange={(e) => change('payer_user_id', e.target.value)}
                        >
                          <option value="">
                            {context.wallet_mode === 'multiple' ? '選択してください' : '指定しない'}
                          </option>
                          {payerOptions.map((person) => (
                            <option key={person.id} value={person.id}>
                              {person.display_name}
                              {!person.is_active && '（無効）'}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {showPayer && payerReadOnly && (
                      <p className="span-two small muted">
                        支払者：
                        {users.find((person) => person.id === receipt.payer_user_id)
                          ?.display_name || '記録済み'}
                        （管理者のみ変更できます）
                      </p>
                    )}
                  </div>
                </fieldset>
              </section>
              <section className="panel items-panel">
                <div className="section-heading">
                  <h2>{aggregate ? 'レシート合計' : '商品明細'}</h2>
                  {unclassified > 0 && (
                    <span className="pill warning">未分類 {unclassified}件</span>
                  )}
                </div>
                <fieldset disabled={busy || processing || locked || deleteOpen}>
                  {(receipt.status === 'draft' || confirmedSummary) && !processing && (
                    <button
                      type="button"
                      className="receipt-item-mode"
                      aria-expanded={!aggregate}
                      onClick={() => change('entry_mode', aggregate ? 'items' : 'summary')}
                    >
                      {aggregate
                        ? confirmedSummary
                          ? '明細別に変更'
                          : '明細を表示'
                        : '明細を閉じる'}
                    </button>
                  )}
                  {aggregate ? (
                    <div className="item-card">
                      <div className="item-row-heading">
                        <strong>{draft.summary_label}</strong>
                        <strong>{total === null ? '合計額を入力' : yen(total)}</strong>
                      </div>
                      <label>
                        合計のカテゴリ
                        <select
                          aria-label="合計のカテゴリ"
                          value={draft.summary_category_id}
                          onChange={(e) => change('summary_category_id', e.target.value)}
                        >
                          <option value="">未分類</option>
                          {categories
                            .filter(
                              (cat) =>
                                cat.is_active || String(cat.id) === draft.summary_category_id,
                            )
                            .map((cat) => (
                              <option value={cat.id} key={cat.id}>
                                {cat.name}
                                {!cat.is_active && '（無効）'}
                              </option>
                            ))}
                        </select>
                      </label>
                    </div>
                  ) : (
                    <>
                      <div className="item-list">
                        {draft.items.map((item, index) => (
                          <div className="item-card" key={index}>
                            <div className="item-row-heading">
                              <span
                                className="small muted form-scroll-target"
                                ref={index === draft.items.length - 1 ? newItemHeading : null}
                                tabIndex={index === draft.items.length - 1 ? -1 : undefined}
                              >
                                明細 {index + 1}
                              </span>
                              <button
                                type="button"
                                className="danger-text"
                                aria-label={`${index + 1}行目を削除`}
                                onClick={() =>
                                  change(
                                    'items',
                                    draft.items.filter((_, n) => n !== index),
                                  )
                                }
                              >
                                削除
                              </button>
                            </div>
                            <label className="item-name">
                              商品名
                              <input
                                aria-label={`${index + 1}行目の商品名`}
                                maxLength={500}
                                value={item.name}
                                onChange={(e) => changeItem(index, 'name', e.target.value)}
                              />
                            </label>
                            <div className="item-fields">
                              <label>
                                金額（円）
                                <input
                                  aria-label={`${index + 1}行目の金額`}
                                  inputMode="numeric"
                                  value={item.amount_jpy}
                                  onChange={(e) => changeItem(index, 'amount_jpy', e.target.value)}
                                />
                              </label>
                              <label>
                                種類
                                <select
                                  aria-label={`${index + 1}行目の種類`}
                                  value={item.kind}
                                  onChange={(e) => changeItem(index, 'kind', e.target.value)}
                                >
                                  <option value="product">商品</option>
                                  <option value="adjustment">調整</option>
                                </select>
                              </label>
                              <label className="item-category">
                                カテゴリ
                                <select
                                  aria-label={`${index + 1}行目のカテゴリ`}
                                  disabled={item.kind === 'adjustment'}
                                  value={item.category_id}
                                  onChange={(e) => changeItem(index, 'category_id', e.target.value)}
                                >
                                  <option value="">
                                    {item.kind === 'adjustment' ? '調整はカテゴリなし' : '未分類'}
                                  </option>
                                  {categories
                                    .filter(
                                      (cat) => cat.is_active || String(cat.id) === item.category_id,
                                    )
                                    .map((cat) => (
                                      <option value={cat.id} key={cat.id}>
                                        {cat.name}
                                        {!cat.is_active && '（無効）'}
                                      </option>
                                    ))}
                                </select>
                              </label>
                            </div>
                          </div>
                        ))}
                      </div>
                      {!draft.items.length && <p className="empty">明細はありません。</p>}
                      {converting && detailReading && (
                        <p role="status">
                          <Prose>明細を読み取り中です。この画面を離れても続きます。</Prose>
                        </p>
                      )}
                      {converting && detailEdit?.ocr_status === 'failed' && (
                        <p role="status">
                          <Prose>明細を読み取れませんでした。再試行か手入力ができます。</Prose>
                        </p>
                      )}
                      {converting &&
                        !detailReading &&
                        !staleDetail &&
                        !ocrItems.length &&
                        !receipt.detail_candidates?.length &&
                        receipt.image_available && (
                          <button
                            type="button"
                            className="add-item"
                            onClick={() => saveDetailDraft(true)}
                          >
                            元画像から明細を読み直す
                          </button>
                        )}
                      {converting && showOcrItems && (
                        <button
                          type="button"
                          className="add-item"
                          onClick={() => {
                            if (
                              !draft.items.length ||
                              window.confirm('入力した明細を読み取り結果に入れ替えますか？')
                            )
                              change('items', ocrItems);
                          }}
                        >
                          読み取り結果を使う
                        </button>
                      )}
                      <button
                        type="button"
                        className="add-item"
                        disabled={draft.items.length >= 300}
                        onClick={() => {
                          change('items', [...draft.items, emptyItem()]);
                          revealNewItem();
                        }}
                      >
                        ＋ 明細を追加
                      </button>
                    </>
                  )}
                </fieldset>
              </section>
              <section className="panel confirm-panel">
                <div className="sum-row">
                  <span>明細の合計</span>
                  <strong>{yen(sum)}</strong>
                </div>
                <div
                  className={`sum-row ${difference === 0 ? 'balanced' : 'unbalanced'}`}
                  aria-live="polite"
                >
                  <span>レシートとの差額</span>
                  <strong>
                    {difference === null
                      ? '合計額を入力'
                      : difference === 0
                        ? '差額なし'
                        : yen(difference)}
                  </strong>
                </div>
                {(staleDetail ||
                  (confirmError && (converting || receipt.status !== 'confirmed'))) && (
                  <p className="small confirmation-warning">
                    <Prose>
                      {staleDetail
                        ? 'レシートが更新されました。下書きを確認し、最新の記録からやり直してください。'
                        : confirmError}
                    </Prose>
                  </p>
                )}
                <div className="save-actions">
                  {converting && (
                    <button
                      type="button"
                      disabled={blocked || staleDetail}
                      onClick={() => saveDetailDraft()}
                    >
                      変更を下書き保存
                    </button>
                  )}
                  <button
                    type="submit"
                    disabled={
                      blocked ||
                      (manual && !dirty) ||
                      (converting && (detailReading || staleDetail || Boolean(confirmError)))
                    }
                  >
                    {busy
                      ? '保存中…'
                      : converting
                        ? '明細別で登録'
                        : receipt.status === 'confirmed'
                          ? '変更を保存'
                          : '下書きを保存'}
                  </button>
                  {receipt.status !== 'confirmed' && (
                    <button
                      type="button"
                      className="primary"
                      disabled={blocked || Boolean(confirmError)}
                      onClick={() => save(true)}
                    >
                      確定して集計に反映
                    </button>
                  )}
                </div>
                {converting && detailEdit && (
                  <button
                    type="button"
                    className="text-button"
                    disabled={busy}
                    onClick={discardDetailDraft}
                  >
                    明細変更の下書きを破棄
                  </button>
                )}
              </section>
            </form>
          </div>
        </>
      )}
      {zoom && (
        <div
          className="image-modal"
          role="dialog"
          aria-modal="true"
          aria-label="元レシートの拡大表示"
        >
          <button
            ref={zoomClose}
            onClick={() => {
              setZoom(false);
              zoomButton.current?.focus();
            }}
          >
            閉じる
          </button>
          <img src={image} alt="拡大した元レシート" />
        </div>
      )}
    </>
  );
}
