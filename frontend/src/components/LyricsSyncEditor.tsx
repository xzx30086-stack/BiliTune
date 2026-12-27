import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Crosshair,
  Keyboard,
  Pause,
  Play,
  Plus,
  RotateCcw,
  RotateCw,
  Trash2,
  Volume2,
} from 'lucide-react';
import type { ConfidenceLevel, LineAlignmentMeta } from '../types';

interface ParsedRow {
  id: number;
  timeMs: number | null;
  text: string;
}

interface Props {
  audioUrl: string;
  hasRawAudio: boolean;
  lrcText: string;
  lineMeta: LineAlignmentMeta[];
  onChangeLrc: (nextLrc: string) => void;
}

const LRC_META_LINE_RE = /^\[(ti|ar|al|by|offset|re|ve|length):/i;
const MULTI_TAG_RE = /\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/g;

export function formatMsToLrc(ms: number): string {
  const totalCs = Math.max(0, Math.round(ms / 10));
  const mm = Math.floor(totalCs / 6000);
  const ss = Math.floor((totalCs % 6000) / 100);
  const cc = totalCs % 100;
  return `[${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}.${String(cc).padStart(2, '0')}]`;
}

function formatMsShort(ms: number): string {
  const safe = Math.max(0, Math.round(ms));
  const totalSec = Math.floor(safe / 1000);
  const mm = Math.floor(totalSec / 60);
  const ss = totalSec % 60;
  const cc = Math.floor((safe % 1000) / 10);
  return `${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}.${String(cc).padStart(2, '0')}`;
}

function parseTagToMs(mStr: string, sStr: string, fStr?: string): number {
  const mins = parseInt(mStr, 10);
  const secs = parseInt(sStr, 10);
  let frac = 0;
  if (fStr) {
    if (fStr.length === 1) frac = parseInt(fStr, 10) * 100;
    else if (fStr.length === 2) frac = parseInt(fStr, 10) * 10;
    else frac = parseInt(fStr.slice(0, 3), 10);
  }
  return Math.max(0, mins * 60000 + secs * 1000 + frac);
}

function parseLrcToRows(raw: string): ParsedRow[] {
  if (!raw) return [];
  const lines = raw.split(/\r?\n/);
  const rows: ParsedRow[] = [];
  let hasMultiTag = false;
  let nextId = 0;

  lines.forEach((line) => {
    const trimmed = line.trim();
    if (!trimmed || LRC_META_LINE_RE.test(trimmed)) return;
    const matches = Array.from(trimmed.matchAll(MULTI_TAG_RE));
    if (matches.length > 0) {
      if (matches.length > 1) hasMultiTag = true;
      const body = trimmed.replace(MULTI_TAG_RE, '').trim();
      for (const m of matches) {
        rows.push({
          id: nextId++,
          timeMs: parseTagToMs(m[1], m[2], m[3]),
          text: body,
        });
      }
    } else {
      rows.push({
        id: nextId++,
        timeMs: null,
        text: trimmed,
      });
    }
  });

  if (hasMultiTag && rows.every((r) => r.timeMs !== null)) {
    rows.sort((a, b) => (a.timeMs as number) - (b.timeMs as number));
  }
  return rows;
}

function serializeRowsToLrc(rows: ParsedRow[]): string {
  return rows
    .map((r) => (r.timeMs !== null ? `${formatMsToLrc(r.timeMs)}${r.text}` : r.text))
    .join('\n');
}

export const LyricsSyncEditor: React.FC<Props> = ({
  audioUrl,
  hasRawAudio,
  lrcText,
  lineMeta,
  onChangeLrc,
}) => {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const rowInputRefs = useRef<Record<number, HTMLInputElement | null>>({});
  const rowElRefs = useRef<Record<number, HTMLDivElement | null>>({});

  const [playing, setPlaying] = useState(false);
  const [currentMs, setCurrentMs] = useState(0);
  const [durationMs, setDurationMs] = useState(0);
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [selectedIdx, setSelectedIdx] = useState<number>(0);
  const [tapMode, setTapMode] = useState(false);
  const [autoPlayOnFocus, setAutoPlayOnFocus] = useState(true);
  const [followScroll, setFollowScroll] = useState(true);
  const [audioError, setAudioError] = useState<string | null>(null);

  const rows = useMemo(() => parseLrcToRows(lrcText), [lrcText]);

  // 将 lineMeta 映射到行（匹配最接近时间戳的行，或按索引兜底）
  const rowConfidenceMap = useMemo(() => {
    const map = new Map<number, { confidence: ConfidenceLevel; score: number; interpolated: boolean }>();
    if (!lineMeta || lineMeta.length === 0) return map;

    // 找出原文行（过滤掉紧邻同时间戳的译文行）
    const origRowIndices: number[] = [];
    for (let i = 0; i < rows.length; i++) {
      if (
        i > 0 &&
        rows[i].timeMs !== null &&
        rows[i - 1].timeMs !== null &&
        Math.abs((rows[i].timeMs as number) - (rows[i - 1].timeMs as number)) <= 50 &&
        rows[i].text !== '' &&
        rows[i - 1].text !== ''
      ) {
        continue;
      }
      origRowIndices.push(i);
    }

    lineMeta.forEach((meta, idx) => {
      const targetRow = origRowIndices[idx];
      if (targetRow !== undefined) {
        map.set(targetRow, {
          confidence: meta.confidence,
          score: meta.score,
          interpolated: meta.interpolated,
        });
      }
    });
    return map;
  }, [rows, lineMeta]);

  const lowConfidenceIndices = useMemo(() => {
    const out: number[] = [];
    rowConfidenceMap.forEach((v, k) => {
      if (v.confidence === 'low') out.push(k);
    });
    return out.sort((a, b) => a - b);
  }, [rowConfidenceMap]);

  // 当前播放时间命中的歌词行（双语同时间戳紧邻双行一并高亮）
  const activePlayingIndices = useMemo(() => {
    let best = -1;
    for (let i = 0; i < rows.length; i++) {
      const t = rows[i].timeMs;
      if (t !== null && t <= currentMs + 80) {
        best = i;
      }
    }
    if (best < 0) return [] as number[];
    const targetMs = rows[best].timeMs;
    const hit: number[] = [];
    for (let i = best; i >= 0; i--) {
      if (rows[i].timeMs !== null && Math.abs((rows[i].timeMs as number) - (targetMs as number)) <= 50) {
        hit.unshift(i);
      } else {
        break;
      }
    }
    return hit;
  }, [rows, currentMs]);

  const activePlayingIdx = activePlayingIndices.length > 0 ? activePlayingIndices[0] : -1;

  // 播放时自动平滑滚动到当前唱到的歌词行
  useEffect(() => {
    if (!playing || !followScroll || activePlayingIdx < 0) return;
    rowElRefs.current[activePlayingIdx]?.scrollIntoView({
      block: 'center',
      behavior: 'smooth',
    });
  }, [playing, followScroll, activePlayingIdx]);

  const firstTimestampRowIdx = useMemo(
    () => rows.findIndex((r) => r.timeMs !== null),
    [rows],
  );

  const nextUpcomingRow = useMemo(() => {
    const startSearch =
      activePlayingIndices.length > 0
        ? activePlayingIndices[activePlayingIndices.length - 1] + 1
        : 0;
    for (let i = startSearch; i < rows.length; i++) {
      if (rows[i].timeMs !== null && rows[i].text.trim()) {
        return rows[i];
      }
    }
    return null;
  }, [rows, activePlayingIndices]);

  useEffect(() => {
    if (selectedIdx >= rows.length && rows.length > 0) {
      setSelectedIdx(rows.length - 1);
    }
  }, [rows.length, selectedIdx]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.playbackRate = playbackRate;
  }, [playbackRate]);

  // 播放时平滑更新毫秒时间
  useEffect(() => {
    if (!playing) return;
    let rafId = 0;
    const tick = () => {
      if (audioRef.current) {
        setCurrentMs(Math.round(audioRef.current.currentTime * 1000));
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [playing]);

  const seekAndMaybePlay = useCallback((targetMs: number, shouldPlay = true) => {
    const audio = audioRef.current;
    if (!audio) return;
    const clampedSec = Math.max(0, targetMs / 1000);
    audio.currentTime = clampedSec;
    setCurrentMs(Math.round(clampedSec * 1000));
    if (shouldPlay) {
      audio.play().catch(() => {});
    }
  }, []);

  const togglePlay = useCallback(() => {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      audio.play().catch(() => {});
    } else {
      audio.pause();
    }
  }, []);

  const updateRow = useCallback(
    (idx: number, patch: Partial<ParsedRow>) => {
      const next = rows.map((r, i) => (i === idx ? { ...r, ...patch } : r));
      onChangeLrc(serializeRowsToLrc(next));
    },
    [rows, onChangeLrc],
  );

  const stampRowWithCurrentTime = useCallback(
    (idx: number, advance = false) => {
      const audio = audioRef.current;
      const nowMs = audio ? Math.round(audio.currentTime * 1000) : currentMs;
      const curRow = rows[idx];
      if (!curRow) return;

      const next = [...rows];
      next[idx] = { ...curRow, timeMs: nowMs };
      // 若紧邻下一行原本与当前行同时间戳（双语译文），自动同步更新译文时间戳
      if (
        idx + 1 < next.length &&
        curRow.timeMs !== null &&
        next[idx + 1].timeMs !== null &&
        Math.abs((next[idx + 1].timeMs as number) - curRow.timeMs) <= 50 &&
        next[idx + 1].text &&
        curRow.text
      ) {
        next[idx + 1] = { ...next[idx + 1], timeMs: nowMs };
        if (advance) {
          const nextTarget = Math.min(next.length - 1, idx + 2);
          setSelectedIdx(nextTarget);
          rowElRefs.current[nextTarget]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        }
      } else if (advance && idx + 1 < next.length) {
        const nextTarget = idx + 1;
        setSelectedIdx(nextTarget);
        rowElRefs.current[nextTarget]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
      onChangeLrc(serializeRowsToLrc(next));
    },
    [rows, currentMs, onChangeLrc],
  );

  const nudgeRowTime = useCallback(
    (idx: number, deltaMs: number) => {
      const cur = rows[idx];
      if (!cur) return;
      const base = cur.timeMs ?? 0;
      const nextMs = Math.max(0, base + deltaMs);
      const next = [...rows];
      next[idx] = { ...cur, timeMs: nextMs };
      // 同步微调紧邻同时间戳译文行
      if (
        idx + 1 < next.length &&
        cur.timeMs !== null &&
        next[idx + 1].timeMs !== null &&
        Math.abs((next[idx + 1].timeMs as number) - cur.timeMs) <= 50 &&
        next[idx + 1].text &&
        cur.text
      ) {
        next[idx + 1] = { ...next[idx + 1], timeMs: nextMs };
      }
      onChangeLrc(serializeRowsToLrc(next));
    },
    [rows, onChangeLrc],
  );

  const insertRowAfter = useCallback(
    (idx: number) => {
      const baseMs = rows[idx]?.timeMs ?? currentMs;
      const next = [...rows];
      next.splice(idx + 1, 0, { id: Date.now(), timeMs: baseMs, text: '' });
      onChangeLrc(serializeRowsToLrc(next));
      setSelectedIdx(idx + 1);
      setTimeout(() => rowInputRefs.current[idx + 1]?.focus(), 30);
    },
    [rows, currentMs, onChangeLrc],
  );

  const deleteRow = useCallback(
    (idx: number) => {
      const next = rows.filter((_, i) => i !== idx);
      onChangeLrc(serializeRowsToLrc(next));
    },
    [rows, onChangeLrc],
  );

  // 键盘快捷键监听：
  // 1) tapMode 开启：空格打轴，↑/↓ 换行
  // 2) 正常校对模式：播放时按空格 → 自动暂停并聚焦当前唱到的歌词输入框直接修改；暂停时按空格 → 继续播放
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229) return;
      const target = e.target as HTMLElement | null;
      const isEditingText =
        target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT');

      if (tapMode) {
        if (isEditingText) return;
        if (e.code === 'Space') {
          e.preventDefault();
          stampRowWithCurrentTime(selectedIdx, true);
        } else if (e.code === 'ArrowDown') {
          e.preventDefault();
          setSelectedIdx((prev) => Math.min(rows.length - 1, prev + 1));
        } else if (e.code === 'ArrowUp') {
          e.preventDefault();
          setSelectedIdx((prev) => Math.max(0, prev - 1));
        }
        return;
      }

      if (!hasRawAudio || isEditingText) return;
      if (e.code === 'Space' && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey) {
        e.preventDefault();
        const audio = audioRef.current;
        if (!audio) return;
        if (!audio.paused) {
          audio.pause();
          const targetIdx =
            activePlayingIdx >= 0
              ? activePlayingIdx
              : rows.length > 0
              ? Math.min(selectedIdx, rows.length - 1)
              : -1;
          if (targetIdx >= 0) {
            setSelectedIdx(targetIdx);
            rowElRefs.current[targetIdx]?.scrollIntoView({
              block: 'center',
              behavior: 'smooth',
            });
            setTimeout(() => {
              const inputEl = rowInputRefs.current[targetIdx];
              if (inputEl) {
                inputEl.focus();
                const len = inputEl.value.length;
                inputEl.setSelectionRange(len, len);
              }
            }, 20);
          }
        } else {
          audio.play().catch(() => {});
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [tapMode, hasRawAudio, activePlayingIdx, selectedIdx, rows.length, stampRowWithCurrentTime]);

  const jumpToNextLowConfidence = () => {
    if (lowConfidenceIndices.length === 0) return;
    const nextIdx =
      lowConfidenceIndices.find((i) => i > selectedIdx) ?? lowConfidenceIndices[0];
    setSelectedIdx(nextIdx);
    rowElRefs.current[nextIdx]?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    const ms = rows[nextIdx]?.timeMs;
    if (ms !== null && ms !== undefined) {
      seekAndMaybePlay(Math.max(0, ms - 400), true);
    }
  };

  return (
    <div className="flex flex-col flex-1 min-h-0 gap-2.5">
      {/* 紧凑内置音频播放器 + 空格手动打轴栏 */}
      <div className="rounded-xl border border-slate-200 bg-slate-50/90 p-3 space-y-2.5 shrink-0">
        {hasRawAudio ? (
          <>
            <audio
              ref={audioRef}
              src={audioUrl}
              preload="metadata"
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onEnded={() => setPlaying(false)}
              onLoadedMetadata={(e) => {
                setDurationMs(Math.round(e.currentTarget.duration * 1000) || 0);
                setAudioError(null);
              }}
              onTimeUpdate={(e) => {
                setCurrentMs(Math.round(e.currentTarget.currentTime * 1000));
              }}
              onError={() => setAudioError('音频加载失败，请确认任务原始音频仍在本地')}
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={togglePlay}
                className="w-8 h-8 rounded-full bg-pink-600 hover:bg-pink-700 text-white flex items-center justify-center shrink-0 shadow-sm transition"
                title={playing ? '暂停' : '播放'}
              >
                {playing ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4 ml-0.5" />}
              </button>

              <button
                type="button"
                onClick={() => seekAndMaybePlay(currentMs - 3000, playing)}
                className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-600"
                title="快退 3 秒"
              >
                <RotateCcw className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                onClick={() => seekAndMaybePlay(currentMs + 3000, playing)}
                className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-600"
                title="快进 3 秒"
              >
                <RotateCw className="w-3.5 h-3.5" />
              </button>

              <span className="text-[11px] font-mono text-slate-700 w-16 text-right shrink-0">
                {formatMsShort(currentMs)}
              </span>

              <input
                type="range"
                min={0}
                max={Math.max(1000, durationMs)}
                value={Math.min(currentMs, Math.max(1000, durationMs))}
                onChange={(e) => seekAndMaybePlay(Number(e.target.value), playing)}
                className="flex-1 accent-pink-600 h-1.5 cursor-pointer"
              />

              <span className="text-[11px] font-mono text-slate-400 w-16 shrink-0">
                {formatMsShort(durationMs)}
              </span>

              <div className="flex items-center gap-0.5 bg-white border border-slate-200 rounded-lg p-0.5 shrink-0">
                {[0.75, 1, 1.25].map((rate) => (
                  <button
                    key={rate}
                    type="button"
                    onClick={() => setPlaybackRate(rate)}
                    className={`px-1.5 py-0.5 rounded text-[10px] font-mono transition ${
                      playbackRate === rate
                        ? 'bg-pink-600 text-white font-semibold'
                        : 'text-slate-600 hover:bg-slate-100'
                    }`}
                  >
                    {rate}x
                  </button>
                ))}
              </div>
            </div>

            {audioError && (
              <div className="text-[11px] text-red-600">{audioError}</div>
            )}

            {/* 实时时间轴同步核对条（一眼核对当前唱词与下一句预告） */}
            {rows.length > 0 && (
              <div className="rounded-lg bg-slate-900 text-white px-3 py-2 flex items-center justify-between gap-3">
                <div className="min-w-0 flex-1 space-y-0.5">
                  {activePlayingIndices.length > 0 ? (
                    <>
                      <div className="text-xs font-semibold text-pink-300 truncate">
                        {rows[activePlayingIndices[0]]?.text || '（空白时间轴行 · 请填词）'}
                      </div>
                      {activePlayingIndices.length > 1 && rows[activePlayingIndices[1]]?.text ? (
                        <div className="text-[11px] text-slate-300 truncate">
                          {rows[activePlayingIndices[1]].text}
                        </div>
                      ) : nextUpcomingRow ? (
                        <div className="text-[11px] text-slate-400 truncate">
                          下一句 {formatMsShort(nextUpcomingRow.timeMs ?? 0)}：{nextUpcomingRow.text}
                        </div>
                      ) : null}
                    </>
                  ) : (
                    <div className="text-xs text-slate-400 truncate">
                      {firstTimestampRowIdx >= 0
                        ? `前奏中 · 首句将在 ${formatMsShort(rows[firstTimestampRowIdx].timeMs ?? 0)} 进唱：${rows[firstTimestampRowIdx].text || '（空行）'}`
                        : '暂无时间戳 · 可先打轴或开启「空格键手动打轴」'}
                    </div>
                  )}
                </div>
                {firstTimestampRowIdx >= 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      const targetRow =
                        rows[selectedIdx]?.timeMs !== null && rows[selectedIdx]?.timeMs !== undefined
                          ? rows[selectedIdx]
                          : rows[firstTimestampRowIdx];
                      const startMs = Math.max(0, (targetRow.timeMs ?? 0) - 500);
                      setFollowScroll(true);
                      seekAndMaybePlay(startMs, true);
                    }}
                    className="px-2.5 py-1 rounded-md bg-pink-600 hover:bg-pink-500 text-white text-[11px] font-medium shrink-0 inline-flex items-center gap-1 transition"
                    title="从当前选中句（或首句）提前 0.5 秒开始按时间轴同步播放核对"
                  >
                    <Play className="w-3 h-3" /> 按时间轴试听
                  </button>
                )}
              </div>
            )}
          </>
        ) : (
          <div className="text-xs text-slate-400 flex items-center gap-1.5">
            <Volume2 className="w-3.5 h-3.5" /> 原始音频未就绪，暂无法试听播放
          </div>
        )}

        {/* 手动打轴 & 低把握度定位工具条 */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-200/70">
          <div className="flex items-center gap-2 flex-wrap">
            <button
              type="button"
              disabled={!hasRawAudio || rows.length === 0}
              onClick={() => {
                const nextTap = !tapMode;
                setTapMode(nextTap);
                if (nextTap && audioRef.current?.paused) {
                  audioRef.current.play().catch(() => {});
                }
              }}
              className={`px-2.5 py-1 rounded-lg text-[11px] font-medium inline-flex items-center gap-1.5 border transition disabled:opacity-40 ${
                tapMode
                  ? 'bg-pink-600 text-white border-pink-600 shadow-sm'
                  : 'bg-white text-slate-700 border-slate-300 hover:border-pink-400 hover:text-pink-700'
              }`}
            >
              <Keyboard className="w-3.5 h-3.5" />
              {tapMode ? '退出空格打轴模式' : '空格键手动打轴'}
            </button>

            {tapMode && (
              <button
                type="button"
                onClick={() => stampRowWithCurrentTime(selectedIdx, true)}
                className="px-2.5 py-1 rounded-lg text-[11px] font-medium bg-emerald-600 hover:bg-emerald-700 text-white transition"
              >
                打当前行时间 (Space) → 第 {selectedIdx + 1} 行
              </button>
            )}

            <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer">
              <input
                type="checkbox"
                checked={followScroll}
                onChange={(e) => setFollowScroll(e.target.checked)}
                className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
              />
              跟随滚动
            </label>

            <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer">
              <input
                type="checkbox"
                checked={autoPlayOnFocus}
                onChange={(e) => setAutoPlayOnFocus(e.target.checked)}
                className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
              />
              点击行自动跳听
            </label>
          </div>

          <div className="flex items-center gap-2">
            {lowConfidenceIndices.length > 0 && (
              <button
                type="button"
                onClick={jumpToNextLowConfidence}
                className="px-2 py-0.5 rounded-lg bg-amber-50 hover:bg-amber-100 border border-amber-300 text-amber-800 text-[11px] font-medium inline-flex items-center gap-1 transition"
              >
                <AlertTriangle className="w-3 h-3 text-amber-600" />
                {lowConfidenceIndices.length} 行需核查 · 下一处
              </button>
            )}
            <button
              type="button"
              onClick={() => insertRowAfter(Math.max(0, rows.length - 1))}
              className="px-2 py-0.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-200 text-slate-600 text-[11px] inline-flex items-center gap-1"
            >
              <Plus className="w-3 h-3" /> 追加一行
            </button>
          </div>
        </div>

        {tapMode && (
          <div className="text-[11px] text-pink-700 bg-pink-50 border border-pink-200 rounded-lg px-2.5 py-1.5">
            空格打轴已开启：点击列表空白处确保光标不在输入框内，边听边按 <b>Space（空格）</b> 为当前高亮行打上时间戳并自动跳下一行，<b>↑ / ↓</b> 可手动切换行。
          </div>
        )}
      </div>

      {/* 逐行校对 / 填词列表 */}
      <div className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-slate-200 bg-white divide-y divide-slate-100">
        {rows.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400">
            暂无歌词行。请先在右侧载入原曲歌词、粘贴纯文本，或点击「只打声音时间」生成空白时间轴骨架。
          </div>
        ) : (
          rows.map((row, idx) => {
            const meta = rowConfidenceMap.get(idx);
            const isLow = meta?.confidence === 'low';
            const isSelected = idx === selectedIdx;
            const isPlayingRow = activePlayingIndices.includes(idx);

            return (
              <div
                key={`${idx}_${row.id}`}
                ref={(el) => {
                  rowElRefs.current[idx] = el;
                }}
                onClick={() => setSelectedIdx(idx)}
                className={`flex items-center gap-2 px-2.5 py-1.5 transition group ${
                  isSelected
                    ? 'bg-pink-50/75'
                    : isPlayingRow
                    ? 'bg-emerald-50/60'
                    : isLow
                    ? 'bg-amber-50/50'
                    : 'hover:bg-slate-50'
                } ${isLow ? 'border-l-4 border-l-amber-400' : isPlayingRow ? 'border-l-4 border-l-emerald-500' : 'border-l-4 border-l-transparent'}`}
              >
                {/* 行号 */}
                <span className="text-[10px] font-mono text-slate-400 w-6 text-right shrink-0 select-none">
                  {idx + 1}
                </span>

                {/* 时间戳点击试听按钮 */}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelectedIdx(idx);
                    if (row.timeMs !== null) {
                      seekAndMaybePlay(row.timeMs, true);
                    }
                  }}
                  className={`px-1.5 py-0.5 rounded font-mono text-[11px] shrink-0 border transition ${
                    row.timeMs !== null
                      ? isPlayingRow
                        ? 'bg-emerald-600 text-white border-emerald-600'
                        : 'bg-slate-100 hover:bg-pink-100 text-slate-700 border-slate-200'
                      : 'bg-white text-slate-400 border-dashed border-slate-300'
                  }`}
                  title={row.timeMs !== null ? '点击跳转到此句试听' : '尚未打轴'}
                >
                  {row.timeMs !== null ? formatMsShort(row.timeMs) : '--:--.--'}
                </button>

                {/* 把握度标记 */}
                {isLow && (
                  <span
                    className="text-[10px] px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-medium shrink-0"
                    title={
                      meta?.interpolated
                        ? '该行由前后句线性插值估算，建议试听核查'
                        : `读音匹配度偏低 (${Math.round((meta?.score || 0) * 100)}%)，建议试听核查`
                    }
                  >
                    需核查
                  </span>
                )}

                {/* 歌词文本输入：改词自动暂停，按空格保存并继续播放（Shift+Space 输入空格） */}
                <input
                  ref={(el) => {
                    rowInputRefs.current[idx] = el;
                  }}
                  type="text"
                  value={row.text}
                  onFocus={() => {
                    setSelectedIdx(idx);
                    if (tapMode) return;
                    const audio = audioRef.current;
                    if (!row.text.trim()) {
                      if (autoPlayOnFocus && hasRawAudio && row.timeMs !== null) {
                        seekAndMaybePlay(row.timeMs, true);
                      }
                    } else if (audio && !audio.paused) {
                      audio.pause();
                    }
                  }}
                  onChange={(e) => {
                    const audio = audioRef.current;
                    if (audio && !audio.paused) {
                      audio.pause();
                    }
                    updateRow(idx, { text: e.target.value });
                  }}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                    if (
                      !tapMode &&
                      e.code === 'Space' &&
                      !e.shiftKey &&
                      !e.ctrlKey &&
                      !e.altKey &&
                      !e.metaKey
                    ) {
                      e.preventDefault();
                      e.currentTarget.blur();
                      audioRef.current?.play().catch(() => {});
                      return;
                    }
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      if (idx + 1 < rows.length) {
                        const nextIdx = idx + 1;
                        setSelectedIdx(nextIdx);
                        rowInputRefs.current[nextIdx]?.focus();
                      }
                    }
                  }}
                  placeholder="听这一句并输入歌词（空格暂停/继续，Shift+空格输入空格）…"
                  className="flex-1 min-w-0 bg-transparent text-xs text-slate-800 placeholder:text-slate-300 focus:outline-none focus:bg-white focus:ring-1 focus:ring-pink-400 rounded px-1.5 py-0.5"
                />

                {/* 单行时间微调与设为当前时间 */}
                <div className="flex items-center gap-0.5 opacity-70 group-hover:opacity-100 shrink-0">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      nudgeRowTime(idx, -500);
                    }}
                    className="px-1 py-0.5 text-[10px] font-mono rounded hover:bg-slate-200 text-slate-500"
                    title="提前 0.5 秒"
                  >
                    -.5
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      nudgeRowTime(idx, -100);
                    }}
                    className="px-1 py-0.5 text-[10px] font-mono rounded hover:bg-slate-200 text-slate-500"
                    title="提前 0.1 秒"
                  >
                    -.1
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      nudgeRowTime(idx, 100);
                    }}
                    className="px-1 py-0.5 text-[10px] font-mono rounded hover:bg-slate-200 text-slate-500"
                    title="延后 0.1 秒"
                  >
                    +.1
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      nudgeRowTime(idx, 500);
                    }}
                    className="px-1 py-0.5 text-[10px] font-mono rounded hover:bg-slate-200 text-slate-500"
                    title="延后 0.5 秒"
                  >
                    +.5
                  </button>
                  <button
                    type="button"
                    disabled={!hasRawAudio}
                    onClick={(e) => {
                      e.stopPropagation();
                      stampRowWithCurrentTime(idx, false);
                    }}
                    className="p-1 rounded hover:bg-pink-100 text-pink-600 disabled:opacity-35"
                    title="将当前播放时间设为该行时间"
                  >
                    <Crosshair className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      deleteRow(idx);
                    }}
                    className="p-1 rounded hover:bg-red-50 text-slate-400 hover:text-red-500"
                    title="删除此行"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
