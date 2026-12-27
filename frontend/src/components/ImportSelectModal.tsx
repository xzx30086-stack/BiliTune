import React, { useEffect, useMemo, useState } from 'react';
import { Check, Loader2, Music, X } from 'lucide-react';
import type { ExpandItem, ExpandKind, ExpandResult } from '../types';

function itemKey(item: ExpandItem): string {
  return `${item.bvid}:p${item.page || 1}`;
}

function formatDuration(sec: number): string {
  if (!sec || sec <= 0) return '--:--';
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

export function kindLabel(kind: ExpandKind): string {
  switch (kind) {
    case 'multi_page':
      return '多P视频';
    case 'collection':
      return '合集';
    case 'favorite':
      return '收藏夹';
    default:
      return '单视频';
  }
}

interface SelectorProps {
  result: ExpandResult;
  dedupeSkipIngested: boolean;
  submitting?: boolean;
  hasMore?: boolean;
  loadingMore?: boolean;
  totalCount?: number;
  onLoadMore?: () => void;
  onSubmit: (selectedItems: ExpandItem[], hasForceIngested: boolean) => Promise<void>;
  onCancel?: () => void;
}

export const ExpandItemSelector: React.FC<SelectorProps> = ({
  result,
  dedupeSkipIngested,
  submitting = false,
  hasMore = false,
  loadingMore = false,
  totalCount = 0,
  onLoadMore,
  onSubmit,
  onCancel,
}) => {
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const scopeKey = `${result.kind}:${result.source_fav_media_id}:${result.title}`;
  const prevScopeRef = React.useRef<string>('');

  useEffect(() => {
    const isSameScope = prevScopeRef.current === scopeKey;
    prevScopeRef.current = scopeKey;
    setSelected((prev) => {
      const next: Record<string, boolean> = isSameScope ? { ...prev } : {};
      for (const item of result.items) {
        const k = itemKey(item);
        if (!(k in next)) {
          next[k] = !(dedupeSkipIngested && item.ingested);
        }
      }
      return next;
    });
  }, [scopeKey, result.items, dedupeSkipIngested]);

  const selectedItems = useMemo(
    () => result.items.filter((item) => selected[itemKey(item)]),
    [result.items, selected],
  );

  const ingestedSelectedCount = useMemo(
    () => selectedItems.filter((item) => item.ingested).length,
    [selectedItems],
  );

  const ingestedTotalCount = useMemo(
    () => result.items.filter((item) => item.ingested).length,
    [result.items],
  );

  const setAll = (val: boolean) => {
    const next: Record<string, boolean> = {};
    for (const item of result.items) {
      next[itemKey(item)] = val;
    }
    setSelected(next);
  };

  const selectOnlyNew = () => {
    const next: Record<string, boolean> = {};
    for (const item of result.items) {
      next[itemKey(item)] = !item.ingested;
    }
    setSelected(next);
  };

  const toggleItem = (item: ExpandItem) => {
    const k = itemKey(item);
    setSelected((prev) => ({ ...prev, [k]: !prev[k] }));
  };

  return (
    <div className="flex flex-col flex-1 min-h-0">
      {/* 工具栏 */}
      <div className="px-5 py-2.5 border-b border-slate-100 bg-slate-50/70 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2">
          <span className="text-slate-600">
            {totalCount > result.items.length ? (
              <>
                已加载 <strong>{result.items.length}</strong> / {totalCount} 首
              </>
            ) : (
              <>
                共 <strong>{result.items.length}</strong> 首
              </>
            )}
            {ingestedTotalCount > 0 && (
              <span className="text-slate-400 ml-1">（其中 {ingestedTotalCount} 首已入库）</span>
            )}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setAll(true)}
            className="px-2.5 py-1 rounded-md bg-white border border-slate-200 hover:border-pink-300 text-slate-600 transition"
          >
            全选
          </button>
          <button
            type="button"
            onClick={() => setAll(false)}
            className="px-2.5 py-1 rounded-md bg-white border border-slate-200 hover:border-pink-300 text-slate-600 transition"
          >
            全不选
          </button>
          {ingestedTotalCount > 0 && (
            <button
              type="button"
              onClick={selectOnlyNew}
              className="px-2.5 py-1 rounded-md bg-pink-50 border border-pink-200 hover:bg-pink-100 text-pink-700 font-medium transition"
            >
              仅选未入库
            </button>
          )}
        </div>
      </div>

      {/* 列表 */}
      <div
        className="flex-1 overflow-y-auto divide-y divide-slate-100"
        onScroll={(e) => {
          if (!hasMore || loadingMore || !onLoadMore) return;
          const el = e.currentTarget;
          if (el.scrollHeight - el.scrollTop - el.clientHeight < 80) {
            onLoadMore();
          }
        }}
      >
        {result.items.length === 0 ? (
          <div className="py-12 text-center text-xs text-slate-400">暂无可导入的有效视频条目</div>
        ) : (
          result.items.map((item) => {
            const k = itemKey(item);
            const checked = Boolean(selected[k]);
            return (
              <label
                key={k}
                className={`flex items-center gap-3 px-5 py-2.5 cursor-pointer hover:bg-slate-50/80 transition ${
                  item.ingested && !checked ? 'opacity-65' : ''
                }`}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggleItem(item)}
                  className="rounded border-slate-300 text-pink-600 focus:ring-pink-500 shrink-0"
                />
                {item.cover ? (
                  <img
                    src={item.cover}
                    alt=""
                    referrerPolicy="no-referrer"
                    className="w-16 h-10 rounded-md object-cover bg-slate-100 border border-slate-200/70 shrink-0"
                  />
                ) : (
                  <div className="w-16 h-10 rounded-md bg-slate-100 flex items-center justify-center shrink-0 text-slate-300">
                    <Music className="w-4 h-4" />
                  </div>
                )}

                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-slate-800 truncate">
                      {result.kind === 'multi_page' && item.part_title
                        ? `P${item.page} · ${item.part_title}`
                        : item.title || item.bvid}
                    </span>
                    {item.ingested && (
                      <span
                        className="text-[11px] px-1.5 py-0.5 rounded bg-slate-100 text-slate-500 border border-slate-200 shrink-0"
                        title={item.ingested_path ? `已存在：${item.ingested_path}` : '此前已入库'}
                      >
                        已入库
                      </span>
                    )}
                  </div>
                  <div className="text-xs text-slate-400 flex items-center gap-2 mt-0.5 truncate">
                    <span className="font-mono">{item.bvid}</span>
                    {item.page > 1 && <span>P{item.page}</span>}
                    {item.uploader_name && <span>UP：{item.uploader_name}</span>}
                    <span>{formatDuration(item.duration_sec)}</span>
                  </div>
                </div>
              </label>
            );
          })
        )}

        {hasMore && onLoadMore && (
          <div className="py-3.5 px-5 flex items-center justify-center bg-slate-50/40">
            <button
              type="button"
              disabled={loadingMore}
              onClick={onLoadMore}
              className="px-4 py-1.5 rounded-lg bg-white border border-slate-200 hover:border-pink-300 hover:text-pink-700 disabled:opacity-60 text-xs font-medium text-slate-600 inline-flex items-center gap-1.5 transition"
            >
              {loadingMore ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin text-pink-500" />
                  正在加载下一页…
                </>
              ) : (
                '加载下一页'
              )}
            </button>
          </div>
        )}
        {!hasMore && totalCount > 20 && result.items.length > 0 && (
          <div className="py-3 text-center text-[11px] text-slate-400">
            已加载全部 {result.items.length} 首有效视频
          </div>
        )}
      </div>

      {/* 底部提交栏 */}
      <div className="px-5 py-3.5 border-t border-slate-100 bg-slate-50/70 flex items-center justify-between gap-3">
        <div className="text-xs text-slate-500">
          {ingestedSelectedCount > 0 && (
            <span className="text-amber-700">
              含 {ingestedSelectedCount} 首已入库曲目（将重新下载识别）
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {onCancel && (
            <button
              type="button"
              onClick={onCancel}
              className="px-4 py-2 rounded-xl text-sm text-slate-600 hover:bg-slate-200/60 transition"
            >
              取消
            </button>
          )}
          <button
            type="button"
            disabled={submitting || selectedItems.length === 0}
            onClick={() => onSubmit(selectedItems, ingestedSelectedCount > 0)}
            className="inline-flex items-center gap-1.5 px-5 py-2 rounded-xl bg-pink-600 hover:bg-pink-700 disabled:opacity-50 text-white text-sm font-semibold shadow-xs transition"
          >
            {submitting ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" /> 提交中…
              </>
            ) : (
              <>
                <Check className="w-4 h-4" /> 导入选中 ({selectedItems.length})
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
};

interface ModalProps {
  open: boolean;
  result: ExpandResult | null;
  dedupeSkipIngested: boolean;
  submitting: boolean;
  onSubmit: (selectedItems: ExpandItem[], hasForceIngested: boolean) => Promise<void>;
  onClose: () => void;
}

export const ImportSelectModal: React.FC<ModalProps> = ({
  open,
  result,
  dedupeSkipIngested,
  submitting,
  onSubmit,
  onClose,
}) => {
  if (!open || !result) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/55 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-3xl max-h-[86vh] flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-100">
          <div className="min-w-0 pr-4">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-pink-50 text-pink-700 border border-pink-200">
                {kindLabel(result.kind)}
              </span>
              <h3 className="text-base font-semibold text-slate-900 truncate">
                {result.title || '选择要导入的曲目'}
              </h3>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <ExpandItemSelector
          result={result}
          dedupeSkipIngested={dedupeSkipIngested}
          submitting={submitting}
          onSubmit={onSubmit}
          onCancel={onClose}
        />
      </div>
    </div>
  );
};
