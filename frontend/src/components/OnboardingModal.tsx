import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Disc3,
  FolderHeart,
  Sparkles,
  Subtitles,
  X,
} from 'lucide-react';
import type { SettingsTab } from './SettingsModal';

interface Props {
  open: boolean;
  apiKeyConfigured: boolean;
  alignerInstalled: boolean;
  onComplete: () => void;
  onJumpToSettings: (tab: SettingsTab) => void;
}

const TOTAL_STEPS = 5;

export const OnboardingModal: React.FC<Props> = ({
  open,
  apiKeyConfigured,
  alignerInstalled,
  onComplete,
  onJumpToSettings,
}) => {
  const [step, setStep] = useState(0);

  useEffect(() => {
    if (open) {
      setStep(0);
    }
  }, [open]);

  if (!open) return null;

  const isLast = step === TOTAL_STEPS - 1;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/55 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-2xl flex flex-col overflow-hidden">
        {/* 顶栏 */}
        <div className="px-6 py-4 border-b border-slate-100 bg-slate-50/70 flex items-center justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-pink-500 to-rose-600 text-white flex items-center justify-center">
              <Sparkles className="w-4 h-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-900">BiliTune 使用引导</h2>
              <div className="text-[11px] text-slate-500">第 {step + 1} / {TOTAL_STEPS} 步</div>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-1.5">
              {Array.from({ length: TOTAL_STEPS }).map((_, idx) => (
                <button
                  key={idx}
                  type="button"
                  onClick={() => setStep(idx)}
                  className={`h-1.5 rounded-full transition-all ${
                    idx === step
                      ? 'w-5 bg-pink-600'
                      : idx < step
                      ? 'w-2 bg-pink-300'
                      : 'w-2 bg-slate-200'
                  }`}
                  aria-label={`第 ${idx + 1} 步`}
                />
              ))}
            </div>
            <button
              type="button"
              onClick={onComplete}
              className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition"
              title="跳过引导"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* 步骤主体 */}
        <div className="p-6 min-h-[290px] flex flex-col justify-between space-y-5">
          {step === 0 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900">1. 三步完成 B站 音乐规范入库</h3>
                <p className="text-xs text-slate-500 mt-1">
                  专为本地音乐库与 Salt Player（椒盐音乐）打造，兼顾改编/翻唱曲与官方原曲。
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">① 导入链接 / 收藏夹</div>
                  <p className="text-slate-500 leading-relaxed">
                    粘贴单视频、多 P、合集链接，或直接导入已登录账号的收藏夹；剪贴板复制链接也会自动提醒。
                  </p>
                </div>
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">② AI 提取与低置信高亮</div>
                  <p className="text-slate-500 leading-relaxed">
                    自动结合标题、简介与热门评论识别信息；<span className="text-amber-700 font-medium">琥珀色高亮框</span>表示把握较低，悬停「依据」可看来源。
                  </p>
                </div>
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">③ 预览并写入入库</div>
                  <p className="text-slate-500 leading-relaxed">
                    预览封面裁剪与双语歌词，确认后零转码封装音轨并写入规范标签，支持记忆 UP 主规律。
                  </p>
                </div>
              </div>
            </div>
          )}

          {step === 1 && (
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-semibold text-slate-900">2. 配置 AI 识别引擎</h3>
                  <p className="text-xs text-slate-500 mt-1">
                    兼容 DeepSeek、SiliconFlow 及任意 OpenAI 接口格式模型，Key 仅保存在本地。
                  </p>
                </div>
                {apiKeyConfigured ? (
                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-medium shrink-0">
                    <CheckCircle2 className="w-3.5 h-3.5" /> 已配置 Key
                  </span>
                ) : (
                  <span className="px-2.5 py-1 rounded-full bg-amber-50 text-amber-700 border border-amber-200 text-xs font-medium shrink-0">
                    未配置 Key
                  </span>
                )}
              </div>
              <ul className="space-y-2 text-xs text-slate-600 bg-slate-50 border border-slate-200/80 rounded-xl p-4 leading-relaxed">
                <li>• AI 仅分析页面标题、简介与置顶/热门评论来拆解歌名、版本与作者，<strong>不联网瞎编</strong>。</li>
                <li>• 同一 Key 同时驱动<strong>「AI 帮写文件名正则」</strong>、<strong>「简介/热评提取歌词」</strong>与<strong>「AI 校对错别字」</strong>。</li>
              </ul>
              <button
                type="button"
                onClick={() => onJumpToSettings('llm')}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-pink-50 hover:bg-pink-100 text-pink-700 border border-pink-200 text-xs font-semibold transition"
              >
                <Sparkles className="w-3.5 h-3.5" /> 前往「AI 识别引擎」填写 Key
              </button>
            </div>
          )}

          {step === 2 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                  <Disc3 className="w-4 h-4 text-pink-600" />
                  3. Salt Player 标签规范与原音质策略
                </h3>
              </div>
              <div className="space-y-2.5 text-xs text-slate-600 bg-slate-50 border border-slate-200/80 rounded-xl p-4 leading-relaxed">
                <div>
                  • <strong>多艺术家分隔符（重要）</strong>：本工具将艺术家写为{' '}
                  <code className="bg-white px-1.5 py-0.5 rounded border border-slate-200">改编者; 原作者</code>。请在{' '}
                  <strong>Salt Player「设置 → 音乐库 → 自定义艺术家分隔符」</strong> 中添加{' '}
                  <code className="bg-white px-1.5 py-0.5 rounded border border-slate-200">;</code>，即可自动拆分并保持改编者在前。
                </div>
                <div>
                  • <strong>改编曲 vs 原曲</strong>：改编曲写入 <code className="bg-white px-1 rounded">改编者; 原作者</code>，切换到「原曲」模式则仅保留原唱/作曲者。
                </div>
                <div>
                  • <strong>音质默认零转码</strong>：自动保留最高音质流（大会员 Hi-Res 无损脱壳为原生 <code className="bg-white px-1 rounded">.flac</code>，其余封装为 <code className="bg-white px-1 rounded">.m4a</code>）；普通 AAC 强制转 FLAC 只会增大体积，不建议开启。
                </div>
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                  <FolderHeart className="w-4 h-4 text-pink-600" />
                  4. 扫码登录、去重模式与可视化命名
                </h3>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">B站 扫码与去重二选一</div>
                  <p className="text-slate-500 leading-relaxed">
                    右上角扫码可解锁大会员 Hi-Res 音质与私密收藏夹。去重支持<strong>模式 A（本地记录跳过）</strong>或<strong>模式 B（待入库 → 出库收藏夹自动转移）</strong>，两者互斥。
                  </p>
                </div>
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">拖拽命名与正则清洗</div>
                  <p className="text-slate-500 leading-relaxed">
                    在「设置 → 输出与命名」中通过拖拽字段积木与预设清洗规则自定义文件名，也可用「AI 帮写规则」用白话自动生成并实时预览效果。
                  </p>
                </div>
              </div>
            </div>
          )}

          {step === 4 && (
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                    <Subtitles className="w-4 h-4 text-pink-600" />
                    5. 三档歌词机制与本地对齐组件
                  </h3>
                </div>
                {alignerInstalled ? (
                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-medium shrink-0">
                    <CheckCircle2 className="w-3.5 h-3.5" /> 对齐组件已安装
                  </span>
                ) : (
                  <span className="px-2.5 py-1 rounded-full bg-slate-100 text-slate-600 border border-slate-200 text-xs font-medium shrink-0">
                    可选组件未安装
                  </span>
                )}
              </div>
              <div className="space-y-2 text-xs text-slate-600 bg-slate-50 border border-slate-200/80 rounded-xl p-4 leading-relaxed">
                <div>• <strong>第 1 档（自动）</strong>：优先读取 UP 主人工 CC 字幕；外语歌自动拼装同时间戳双语 LRC。</div>
                <div>• <strong>第 2 档（需本地对齐组件）</strong>：利用原曲双语歌词（或简介/热评提取纯文本）按翻唱干声重新打轴，保留译文。</div>
                <div>• <strong>第 3 档（无歌词兜底）</strong>：支持 <strong>SenseVoice（中文/方言专项）</strong> 与 <strong>Whisper</strong> 盲听识别，并可配合 <strong>AI 校对错别字（锁时间轴）</strong> 精修；运行时会显示实时进度条。</div>
              </div>
              <button
                type="button"
                onClick={() => onJumpToSettings('aligner')}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-slate-100 hover:bg-pink-50 text-slate-700 hover:text-pink-700 border border-slate-200 hover:border-pink-200 text-xs font-semibold transition"
              >
                <Cpu className="w-3.5 h-3.5" /> 前往「本地对齐组件」设置
              </button>
            </div>
          )}

          <div className="text-[11px] text-slate-400">
            随时可在右上角「设置」左侧边栏底部重新打开本引导。
          </div>
        </div>

        {/* 底部操作栏 */}
        <div className="px-6 py-3.5 border-t border-slate-100 bg-slate-50/70 flex items-center justify-between">
          <button
            type="button"
            onClick={onComplete}
            className="text-xs text-slate-500 hover:text-slate-800 transition"
          >
            跳过引导
          </button>
          <div className="flex items-center gap-2">
            {step > 0 && (
              <button
                type="button"
                onClick={() => setStep((s) => Math.max(0, s - 1))}
                className="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 transition"
              >
                <ChevronLeft className="w-3.5 h-3.5" /> 上一步
              </button>
            )}
            {!isLast ? (
              <button
                type="button"
                onClick={() => setStep((s) => Math.min(TOTAL_STEPS - 1, s + 1))}
                className="inline-flex items-center gap-1 px-4 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-700 text-white text-xs font-semibold transition"
              >
                下一步 <ChevronRight className="w-3.5 h-3.5" />
              </button>
            ) : (
              <button
                type="button"
                onClick={onComplete}
                className="inline-flex items-center gap-1 px-4 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-700 text-white text-xs font-semibold transition"
              >
                完成并开始使用
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
