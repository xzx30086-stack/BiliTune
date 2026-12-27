import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Crosshair,
  Pause,
  Play,
  Plus,
  RotateCcw,
  RotateCw,
  Trash2,
  Video,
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
  showVideo?: boolean;
  onToggleShowVideo?: () => void;
  videoRef?: React.RefObject<HTMLVideoElement | null>;
  onChangeLrc: (nextLrc: string) => void;
}

const SINGLE_LINE_TS_RE = /^\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\](.*)$/;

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

function parseLrcToRows(raw: string): ParsedRow[] {
  if (!raw) return [];
  const lines = raw.split(/\r?\n/);
  const rows: ParsedRow[] = [];
  lines.forEach((line, idx) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    const m = SINGLE_LINE_TS_RE.exec(trimmed);
    if (m) {
      const mins = parseInt(m[1], 10);
      const secs = parseInt(m[2], 10);
      let frac = 0;
      if (m[3]) {
        if (m[3].length === 1) frac = parseInt(m[3], 10) * 100;
        else if (m[3].length === 2) frac = parseInt(m[3], 10) * 10;
        else frac = parseInt(m[3].slice(0, 3), 10);
      }
      rows.push({
        id: idx,
        timeMs: Math.max(0, mins * 60000 + secs * 1000 + frac),
        text: m[4].trim(),
      });
    } else {
      rows.push({
        id: idx,
        timeMs: null,
        text: trimmed,
      });
    }
  });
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
  showVideo = false,
  onToggleShowVideo,
  videoRef,
  onChangeLrc,
}) => {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const rowInputRefs = useRef<Record<number, HTMLInputElement | null>>({});
  const rowElRefs = useRef<Record<number, HTMLDivElement | null>>({});
  // Tab 单句重听截止时间（到达下一句时间点时自动暂停）
  const replayEndMsRef = useRef<number | null>(null);

  const [playing, setPlaying] = useState(false);
  const [currentMs, setCurrentMs] = useState(0);
  const [durationMs, setDurationMs] = useState(0);
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [selectedIdx, setSelectedIdx] = useState<number>(0);
  const [autoPlayOnFocus, setAutoPlayOnFocus] = useState(true);
  const [followScroll, setFollowScroll] = useState(true);
  const [audioError, setAudioError] = useState<string | null>(null);

  const rows = useMemo(() => parseLrcToRows(lrcText), [lrcText]);

  const rowConfidenceMap = useMemo(() => {
    const map = new Map<number, { confidence: ConfidenceLevel; score: number; interpolated: boolean }>();
    if (!lineMeta || lineMeta.length === 0) return map;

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

  useEffect(() => {
    if (selectedIdx >= rows.length && rows.length > 0) {
      setSelectedIdx(rows.length - 1);
    }
  }, [rows.length, selectedIdx]);

  const syncVideoWithAudio = useCallback(
    (action?: 'play' | 'pause' | 'seek', overrideSec?: number) => {
      const video = videoRef?.current;
      const audio = audioRef.current;
      if (!video || !audio) return;
      const targetSec = overrideSec !== undefined ? overrideSec : audio.currentTime;
      video.playbackRate = audio.playbackRate || playbackRate;

      if (action === 'pause') {
        video.pause();
        if (video.readyState >= 1 && Number.isFinite(targetSec)) {
          try {
            video.currentTime = targetSec;
          } catch {
            // ignore seek error before metadata
          }
        }
        return;
      }

      if (video.readyState >= 1 && Number.isFinite(targetSec)) {
        if (action === 'seek' || Math.abs(video.currentTime - targetSec) > 0.12) {
          try {
            video.currentTime = targetSec;
          } catch {
            // ignore seek error
          }
        }
      }

      if (action === 'play' || (!audio.paused && video.paused)) {
        video.play().catch(() => {});
      }
    },
    [videoRef, playbackRate],
  );

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.playbackRate = playbackRate;
    if (videoRef?.current) {
      videoRef.current.playbackRate = playbackRate;
    }
  }, [playbackRate, videoRef]);

  // 开启同步视频或视频元数据就绪时自动与当前音频时间与播放态对齐
  useEffect(() => {
    if (!showVideo || !videoRef?.current) return;
    const video = videoRef.current;
    const handleReady = () => {
      const audio = audioRef.current;
      if (!audio) return;
      syncVideoWithAudio(audio.paused ? 'pause' : 'play', audio.currentTime);
    };
    if (video.readyState >= 1) {
      handleReady();
    }
    video.addEventListener('loadedmetadata', handleReady);
    video.addEventListener('canplay', handleReady);
    return () => {
      video.removeEventListener('loadedmetadata', handleReady);
      video.removeEventListener('canplay', handleReady);
    };
  }, [showVideo, videoRef, syncVideoWithAudio]);

  // 播放时平滑更新毫秒时间，检查 Tab 单句重听截止点，并在漂移 > 120ms 时微调同步视频画面
  useEffect(() => {
    if (!playing) return;
    let rafId = 0;
    const tick = () => {
      const audio = audioRef.current;
      if (audio) {
        const nowMs = Math.round(audio.currentTime * 1000);
        setCurrentMs(nowMs);
        if (replayEndMsRef.current !== null && nowMs >= replayEndMsRef.current) {
          replayEndMsRef.current = null;
          audio.pause();
          syncVideoWithAudio('pause', audio.currentTime);
          return;
        }
        const video = videoRef?.current;
        if (video && !video.seeking && video.readyState >= 2) {
          if (Math.abs(video.currentTime - audio.currentTime) > 0.12) {
            try {
              video.currentTime = audio.currentTime;
            } catch {
              // ignore
            }
          }
          if (video.paused && !audio.paused) {
            video.play().catch(() => {});
          }
        }
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [playing, videoRef, syncVideoWithAudio]);

  const seekAndMaybePlay = useCallback(
    (targetMs: number, shouldPlay = true) => {
      const audio = audioRef.current;
      if (!audio) return;
      replayEndMsRef.current = null;
      const clampedSec = Math.max(0, targetMs / 1000);
      audio.currentTime = clampedSec;
      setCurrentMs(Math.round(clampedSec * 1000));
      syncVideoWithAudio(shouldPlay ? 'play' : 'seek', clampedSec);
      if (shouldPlay) {
        audio.play().catch(() => {});
      }
    },
    [syncVideoWithAudio],
  );

  const togglePlay = useCallback(() => {
    const audio = audioRef.current;
    if (!audio) return;
    replayEndMsRef.current = null;
    if (audio.paused) {
      audio.play().catch(() => {});
      syncVideoWithAudio('play', audio.currentTime);
    } else {
      audio.pause();
      syncVideoWithAudio('pause', audio.currentTime);
    }
  }, [syncVideoWithAudio]);

  // Tab 重听指定行（播到下一行时间戳自动暂停，光标保留在输入框内）
  const replayRowSegment = useCallback(
    (idx: number) => {
      const audio = audioRef.current;
      if (!audio || !hasRawAudio || idx < 0 || idx >= rows.length) return;

      let startMs = rows[idx].timeMs;
      if (startMs === null) {
        for (let i = idx - 1; i >= 0; i--) {
          if (rows[i].timeMs !== null) {
            startMs = rows[i].timeMs;
            break;
          }
        }
      }
      const safeStart = Math.max(0, startMs ?? 0);

      let endMs: number | null = null;
      for (let i = idx + 1; i < rows.length; i++) {
        const t = rows[i].timeMs;
        if (t !== null && t > safeStart + 120) {
          endMs = t;
          break;
        }
      }
      if (endMs === null) {
        endMs = durationMs > safeStart ? Math.min(durationMs, safeStart + 5000) : safeStart + 5000;
      }

      replayEndMsRef.current = endMs;
      const startSec = safeStart / 1000;
      audio.currentTime = startSec;
      setCurrentMs(safeStart);
      syncVideoWithAudio('play', startSec);
      audio.play().catch(() => {});
    },
    [rows, hasRawAudio, durationMs, syncVideoWithAudio],
  );

  const focusRow = useCallback(
    (idx: number) => {
      if (idx < 0 || idx >= rows.length) return;
      setSelectedIdx(idx);
      rowElRefs.current[idx]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      setTimeout(() => {
        const el = rowInputRefs.current[idx];
        if (el) {
          el.focus();
          const len = el.value.length;
          el.setSelectionRange(len, len);
        }
      }, 10);
    },
    [rows.length],
  );

  const updateRow = useCallback(
    (idx: number, patch: Partial<ParsedRow>) => {
      const next = rows.map((r, i) => (i === idx ? { ...r, ...patch } : r));
      onChangeLrc(serializeRowsToLrc(next));
    },
    [rows, onChangeLrc],
  );

  const stampRowWithCurrentTime = useCallback(
    (idx: number) => {
      const audio = audioRef.current;
      const nowMs = audio ? Math.round(audio.currentTime * 1000) : currentMs;
      const curRow = rows[idx];
      if (!curRow) return;

      const next = [...rows];
      next[idx] = { ...curRow, timeMs: nowMs };
      if (
        idx + 1 < next.length &&
        curRow.timeMs !== null &&
        next[idx + 1].timeMs !== null &&
        Math.abs((next[idx + 1].timeMs as number) - curRow.timeMs) <= 50 &&
        next[idx + 1].text &&
        curRow.text
      ) {
        next[idx + 1] = { ...next[idx + 1], timeMs: nowMs };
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

  // 在当前播放进度的下一句位置插入新行（时间戳默认当前播放时间）
  const insertRowAtCurrentProgress = useCallback(() => {
    const audio = audioRef.current;
    const nowMs = audio ? Math.round(audio.currentTime * 1000) : currentMs;

    let insertIdx = rows.length;
    if (rows.length > 0) {
      let lastBefore = -1;
      for (let i = 0; i < rows.length; i++) {
        const t = rows[i].timeMs;
        if (t !== null && t <= nowMs + 80) {
          lastBefore = i;
        }
      }
      if (lastBefore >= 0) {
        insertIdx = lastBefore + 1;
      } else {
        insertIdx = Math.min(rows.length, Math.max(0, selectedIdx + 1));
      }
    }

    const next = [...rows];
    next.splice(insertIdx, 0, { id: Date.now(), timeMs: nowMs, text: '' });
    onChangeLrc(serializeRowsToLrc(next));
    setSelectedIdx(insertIdx);
    setTimeout(() => {
      rowElRefs.current[insertIdx]?.scrollIntoView({ block: 'center', behavior: 'smooth' });
      rowInputRefs.current[insertIdx]?.focus();
    }, 30);
  }, [rows, currentMs, selectedIdx, onChangeLrc]);

  const deleteRow = useCallback(
    (idx: number) => {
      const next = rows.filter((_, i) => i !== idx);
      onChangeLrc(serializeRowsToLrc(next));
    },
    [rows, onChangeLrc],
  );

  // 全局键盘快捷键（非输入框状态）：
  // - Space：播放时暂停并自动聚焦当前唱到的行；暂停时继续播放
  // - ↑ / ↓：上下切换歌词行并聚焦
  // - Tab：重听当前选中行区间
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229) return;
      const target = e.target as HTMLElement | null;
      const isEditingText =
        target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT');
      if (isEditingText) return;

      if (e.code === 'ArrowDown' && rows.length > 0) {
        e.preventDefault();
        focusRow(Math.min(rows.length - 1, selectedIdx + 1));
        return;
      }
      if (e.code === 'ArrowUp' && rows.length > 0) {
        e.preventDefault();
        focusRow(Math.max(0, selectedIdx - 1));
        return;
      }
      if (e.code === 'Tab' && hasRawAudio && rows.length > 0) {
        e.preventDefault();
        const targetIdx = activePlayingIdx >= 0 ? activePlayingIdx : Math.min(selectedIdx, rows.length - 1);
        replayRowSegment(targetIdx);
        return;
      }

      if (!hasRawAudio) return;
      if (e.code === 'Space' && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey) {
        e.preventDefault();
        const audio = audioRef.current;
        if (!audio) return;
        replayEndMsRef.current = null;
        if (!audio.paused) {
          audio.pause();
          const targetIdx =
            activePlayingIdx >= 0
              ? activePlayingIdx
              : rows.length > 0
              ? Math.min(selectedIdx, rows.length - 1)
              : -1;
          if (targetIdx >= 0) {
            focusRow(targetIdx);
          }
        } else {
          audio.play().catch(() => {});
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [hasRawAudio, activePlayingIdx, selectedIdx, rows.length, focusRow, replayRowSegment]);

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
      {/* 紧凑内置音频播放器 */}
      <div className="rounded-xl border border-slate-200 bg-slate-50/90 p-3 space-y-2 shrink-0">
        {hasRawAudio ? (
          <>
            <audio
              ref={audioRef}
              src={audioUrl}
              preload="metadata"
              onPlay={() => {
                setPlaying(true);
                syncVideoWithAudio('play');
              }}
              onPause={() => {
                setPlaying(false);
                syncVideoWithAudio('pause');
              }}
              onEnded={() => {
                replayEndMsRef.current = null;
                setPlaying(false);
                syncVideoWithAudio('pause');
              }}
              onLoadedMetadata={(e) => {
                setDurationMs(Math.round(e.currentTarget.duration * 1000) || 0);
                setAudioError(null);
              }}
              onTimeUpdate={(e) => {
                setCurrentMs(Math.round(e.currentTarget.currentTime * 1000));
              }}
              onError={() => setAudioError('音频加载失败')}
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={togglePlay}
                className="w-8 h-8 rounded-full bg-pink-600 hover:bg-pink-700 text-white flex items-center justify-center shrink-0 shadow-sm transition"
                title={playing ? '暂停 (Space)' : '播放 (Space)'}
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

            {audioError && <div className="text-[11px] text-red-600">{audioError}</div>}
          </>
        ) : (
          <div className="text-xs text-slate-400 flex items-center gap-1.5">
            <Volume2 className="w-3.5 h-3.5" /> 音频未就绪
          </div>
        )}

        {/* 极简工具条 */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-200/70">
          <div className="flex items-center gap-3 flex-wrap">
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
              空行自动跳听
            </label>

            {onToggleShowVideo && (
              <button
                type="button"
                onClick={onToggleShowVideo}
                className={`px-2 py-0.5 rounded-lg text-[11px] font-medium inline-flex items-center gap-1 border transition ${
                  showVideo
                    ? 'bg-pink-50 text-pink-700 border-pink-300'
                    : 'bg-white text-slate-600 border-slate-200 hover:border-pink-300 hover:text-pink-700'
                }`}
                title="在右侧展开 720P 无声视频画面与音频同步播放"
              >
                <Video className="w-3 h-3" />
                同步视频
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            {lowConfidenceIndices.length > 0 && (
              <button
                type="button"
                onClick={jumpToNextLowConfidence}
                className="px-2 py-0.5 rounded-lg bg-amber-50 hover:bg-amber-100 border border-amber-300 text-amber-800 text-[11px] font-medium inline-flex items-center gap-1 transition"
              >
                <AlertTriangle className="w-3 h-3 text-amber-600" />
                {lowConfidenceIndices.length} 行需核查
              </button>
            )}
            <button
              type="button"
              onClick={insertRowAtCurrentProgress}
              className="px-2.5 py-0.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 text-[11px] font-medium inline-flex items-center gap-1 transition"
              title="在当前播放进度的下一句位置插入一行新歌词"
            >
              <Plus className="w-3 h-3" /> 插入下一句
            </button>
          </div>
        </div>
      </div>

      {/* 逐行校对 / 填词列表 */}
      <div className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-slate-200 bg-white divide-y divide-slate-100">
        {rows.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400">
            暂无歌词行，可在右侧载入歌词、粘贴纯文本或点击「只打声音时间」。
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
                <span className="text-[10px] font-mono text-slate-400 w-6 text-right shrink-0 select-none">
                  {idx + 1}
                </span>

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

                {isLow && (
                  <span
                    className="text-[10px] px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-medium shrink-0"
                    title={
                      meta?.interpolated
                        ? '插值估算行'
                        : `匹配度 ${Math.round((meta?.score || 0) * 100)}%`
                    }
                  >
                    需核查
                  </span>
                )}

                <input
                  ref={(el) => {
                    rowInputRefs.current[idx] = el;
                  }}
                  type="text"
                  value={row.text}
                  onFocus={() => {
                    setSelectedIdx(idx);
                    const audio = audioRef.current;
                    if (!row.text.trim()) {
                      if (autoPlayOnFocus && hasRawAudio && row.timeMs !== null) {
                        seekAndMaybePlay(row.timeMs, true);
                      }
                    } else if (audio && !audio.paused && replayEndMsRef.current === null) {
                      audio.pause();
                    }
                  }}
                  onChange={(e) => {
                    const audio = audioRef.current;
                    if (audio && !audio.paused && replayEndMsRef.current === null) {
                      audio.pause();
                    }
                    updateRow(idx, { text: e.target.value });
                  }}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                    if (e.code === 'Tab') {
                      e.preventDefault();
                      replayRowSegment(idx);
                      return;
                    }
                    if (e.code === 'ArrowUp') {
                      e.preventDefault();
                      if (idx > 0) focusRow(idx - 1);
                      return;
                    }
                    if (e.code === 'ArrowDown') {
                      e.preventDefault();
                      if (idx + 1 < rows.length) focusRow(idx + 1);
                      return;
                    }
                    if (
                      e.code === 'Space' &&
                      !e.shiftKey &&
                      !e.ctrlKey &&
                      !e.altKey &&
                      !e.metaKey
                    ) {
                      e.preventDefault();
                      replayEndMsRef.current = null;
                      e.currentTarget.blur();
                      audioRef.current?.play().catch(() => {});
                      return;
                    }
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      if (idx + 1 < rows.length) {
                        focusRow(idx + 1);
                      }
                    }
                  }}
                  placeholder="输入歌词…"
                  className="flex-1 min-w-0 bg-transparent text-xs text-slate-800 placeholder:text-slate-300 focus:outline-none focus:bg-white focus:ring-1 focus:ring-pink-400 rounded px-1.5 py-0.5"
                />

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
                      stampRowWithCurrentTime(idx);
                    }}
                    className="p-1 rounded hover:bg-pink-100 text-pink-600 disabled:opacity-35"
                    title="设为当前播放时间"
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
