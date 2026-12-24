import React from 'react';
import { Check, X } from 'lucide-react';
import type { CoverMode } from '../types';
import { api } from '../api';

interface Props {
  open: boolean;
  taskId: string;
  currentMode: CoverMode;
  onSelect: (mode: CoverMode) => void;
  onClose: () => void;
}

const MODES: { mode: CoverMode; title: string; desc: string }[] = [
  {
    mode: 'crop_square',
    title: '居中裁成正方形（默认）',
    desc: '取画面中央 1:1 区域，适合大多数播放器专辑封面网格',
  },
  {
    mode: 'blur_square',
    title: '模糊背景填充正方形',
    desc: '完整保留 16:9 封面文字与人物，上下空白以高斯模糊填充为 1:1',
  },
  {
    mode: 'original',
    title: '保持原始 16:9 比例',
    desc: '不裁剪不填充，原样内嵌 B站 高清横版封面',
  },
];

export const CoverModal: React.FC<Props> = ({
  open,
  taskId,
  currentMode,
  onSelect,
  onClose,
}) => {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-4xl overflow-hidden">
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-100">
          <div>
            <h3 className="text-base font-semibold text-slate-900">封面裁剪模式预览与选择</h3>
            <p className="text-xs text-slate-500">点击任意一种效果即可应用到当前曲目</p>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 grid grid-cols-1 md:grid-cols-3 gap-4">
          {MODES.map((item) => {
            const active = currentMode === item.mode;
            return (
              <button
                key={item.mode}
                type="button"
                onClick={() => {
                  onSelect(item.mode);
                  onClose();
                }}
                className={`text-left rounded-xl border-2 p-3 transition flex flex-col ${
                  active
                    ? 'border-pink-500 bg-pink-50/40 ring-2 ring-pink-500/20'
                    : 'border-slate-200 hover:border-pink-300 bg-slate-50/50'
                }`}
              >
                <div className="aspect-square w-full rounded-lg bg-slate-900/5 overflow-hidden flex items-center justify-center mb-3 border border-slate-200/70">
                  <img
                    src={api.getCoverPreviewUrl(taskId, item.mode)}
                    alt={item.title}
                    className="max-w-full max-h-full object-contain"
                  />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-slate-900">{item.title}</span>
                  {active && (
                    <span className="inline-flex items-center gap-0.5 text-xs font-medium text-pink-600 bg-pink-100 px-2 py-0.5 rounded-full">
                      <Check className="w-3.5 h-3.5" /> 当前
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-500 mt-1">{item.desc}</p>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
};
