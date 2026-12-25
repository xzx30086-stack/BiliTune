import React, { useEffect, useRef, useState } from 'react';
import { Globe, Info, Loader2, Send, Sparkles, User, X } from 'lucide-react';
import type { AiCorrectScope, ConfidenceLevel } from '../types';

interface Props {
  fieldKey: string;
  fieldLabel: string;
  evidence?: string;
  confidence?: ConfidenceLevel;
  uploaderName?: string;
  disabled?: boolean;
  onSubmitCorrection: (instruction: string, scope: AiCorrectScope) => Promise<string | void>;
}

const CONF_LABEL: Record<ConfidenceLevel, { text: string; cls: string }> = {
  high: { text: '高置信', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  medium: { text: '中置信', cls: 'bg-sky-50 text-sky-700 border-sky-200' },
  low: { text: '低置信', cls: 'bg-amber-50 text-amber-700 border-amber-200' },
};

export const EvidencePopover: React.FC<Props> = ({
  fieldLabel,
  evidence,
  confidence = 'high',
  uploaderName,
  disabled = false,
  onSubmitCorrection,
}) => {
  const [open, setOpen] = useState(false);
  const [instruction, setInstruction] = useState('');
  const [scope, setScope] = useState<AiCorrectScope>('up');
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [doneMsg, setDoneMsg] = useState<string | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onClickOutside = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onClickOutside);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onClickOutside);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const clean = instruction.trim();
    if (!clean || submitting) return;
    setSubmitting(true);
    setErr(null);
    setDoneMsg(null);
    try {
      const msg = await onSubmitCorrection(clean, scope);
      setInstruction('');
      setDoneMsg(msg || 'AI 已修正');
      setTimeout(() => {
        setOpen(false);
        setDoneMsg(null);
      }, 900);
    } catch (error) {
      setErr(error instanceof Error ? error.message : 'AI 修正失败');
    } finally {
      setSubmitting(false);
    }
  };

  const badge = CONF_LABEL[confidence] || CONF_LABEL.high;

  return (
    <div ref={wrapRef} className="relative inline-flex items-center">
      <button
        type="button"
        onClick={() => {
          setOpen((v) => !v);
          setErr(null);
          setDoneMsg(null);
        }}
        className={`inline-flex items-center gap-0.5 text-[11px] rounded px-1 py-0.5 transition ${
          open
            ? 'text-pink-700 bg-pink-50 font-medium'
            : 'text-slate-400 hover:text-pink-600 hover:bg-pink-50/60'
        }`}
        title="点击查看 AI 依据或输入纠偏指令"
      >
        <Info className="w-3 h-3" /> 依据
      </button>

      {open && (
        <div className="absolute right-0 top-full mt-1.5 z-40 w-80 rounded-xl bg-white border border-slate-200 shadow-xl p-3 space-y-2.5 text-left">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 min-w-0">
              <Sparkles className="w-3.5 h-3.5 text-pink-500 shrink-0" />
              <span className="text-xs font-semibold text-slate-800 truncate">
                {fieldLabel} · AI 依据
              </span>
              <span className={`text-[10px] px-1.5 py-0.5 rounded border shrink-0 ${badge.cls}`}>
                {badge.text}
              </span>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="p-0.5 rounded text-slate-400 hover:text-slate-700"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          <p className="text-xs text-slate-600 leading-relaxed bg-slate-50 border border-slate-100 rounded-lg px-2.5 py-1.5">
            {evidence?.trim() || '暂无该字段的推理依据，可直接输入纠偏要求让 AI 调整。'}
          </p>

          {!disabled && (
            <form onSubmit={handleSubmit} className="space-y-2 pt-0.5 border-t border-slate-100">
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={instruction}
                  onChange={(e) => setInstruction(e.target.value)}
                  disabled={submitting}
                  placeholder={`让 AI 改${fieldLabel}（如：司凤版算版本，歌手写UP主）`}
                  className="flex-1 min-w-0 px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                />
                <button
                  type="submit"
                  disabled={submitting || !instruction.trim()}
                  className="px-2.5 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-700 disabled:opacity-45 text-white text-xs font-medium inline-flex items-center gap-1 shrink-0 transition"
                >
                  {submitting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3 h-3" />}
                  修正
                </button>
              </div>

              <div className="flex items-center justify-between gap-1 text-[11px]">
                <span className="text-slate-400 shrink-0">记忆范围：</span>
                <div className="inline-flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setScope('up')}
                    className={`px-2 py-0.5 rounded-md border inline-flex items-center gap-1 transition ${
                      scope === 'up'
                        ? 'bg-pink-50 text-pink-700 border-pink-300 font-medium'
                        : 'bg-white text-slate-500 border-slate-200 hover:bg-slate-50'
                    }`}
                    title={uploaderName ? `记住为 UP 主「${uploaderName}」的规律` : '记住为当前 UP 主的规律'}
                  >
                    <User className="w-2.5 h-2.5" /> 单 UP
                  </button>
                  <button
                    type="button"
                    onClick={() => setScope('global')}
                    className={`px-2 py-0.5 rounded-md border inline-flex items-center gap-1 transition ${
                      scope === 'global'
                        ? 'bg-indigo-50 text-indigo-700 border-indigo-300 font-medium'
                        : 'bg-white text-slate-500 border-slate-200 hover:bg-slate-50'
                    }`}
                    title="记住为全局规则，后续所有视频生效"
                  >
                    <Globe className="w-2.5 h-2.5" /> 全局
                  </button>
                  <button
                    type="button"
                    onClick={() => setScope('once')}
                    className={`px-2 py-0.5 rounded-md border transition ${
                      scope === 'once'
                        ? 'bg-slate-100 text-slate-800 border-slate-300 font-medium'
                        : 'bg-white text-slate-500 border-slate-200 hover:bg-slate-50'
                    }`}
                    title="仅修正当前这一首，不写入规则记忆"
                  >
                    仅本次
                  </button>
                </div>
              </div>

              {err && <div className="text-[11px] text-red-600">{err}</div>}
              {doneMsg && <div className="text-[11px] text-emerald-700 font-medium">✓ {doneMsg}</div>}
            </form>
          )}
        </div>
      )}
    </div>
  );
};
