import React, { useEffect, useState } from 'react';
import {
  AudioLines,
  BookOpen,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Disc3,
  FolderHeart,
  Headphones,
  Keyboard,
  Sparkles,
  Subtitles,
  X,
} from 'lucide-react';
import type { SettingsTab } from './SettingsModal';

export type OnboardingSection = 'basic' | 'lyrics';

interface Props {
  open: boolean;
  initialSection?: OnboardingSection;
  apiKeyConfigured: boolean;
  alignerInstalled: boolean;
  onComplete: () => void;
  onJumpToSettings: (tab: SettingsTab) => void;
}

const BASIC_STEPS = 4;
const LYRICS_STEPS = 4;

export const OnboardingModal: React.FC<Props> = ({
  open,
  initialSection = 'basic',
  apiKeyConfigured,
  alignerInstalled,
  onComplete,
  onJumpToSettings,
}) => {
  const [section, setSection] = useState<OnboardingSection>(initialSection);
  const [step, setStep] = useState(0);

  useEffect(() => {
    if (open) {
      setSection(initialSection);
      setStep(0);
    }
  }, [open, initialSection]);

  if (!open) return null;

  const totalSteps = section === 'basic' ? BASIC_STEPS : LYRICS_STEPS;
  const isLast = step === totalSteps - 1;

  const switchSection = (next: OnboardingSection) => {
    setSection(next);
    setStep(0);
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/55 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-2xl flex flex-col overflow-hidden">
        {/* 顶栏：双模块切换 */}
        <div className="px-6 py-4 border-b border-slate-100 bg-slate-50/70 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-pink-500 to-rose-600 text-white flex items-center justify-center shrink-0">
              <BookOpen className="w-4 h-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-900">BiliTune 使用引导</h2>
              <div className="text-[11px] text-slate-500">
                {section === 'basic' ? '基础功能引导' : '歌词功能引导'} · 第 {step + 1} / {totalSteps} 步
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="inline-flex rounded-xl bg-slate-200/70 p-0.5 border border-slate-200 text-xs">
              <button
                type="button"
                onClick={() => switchSection('basic')}
                className={`px-3 py-1 rounded-lg font-medium transition ${
                  section === 'basic'
                    ? 'bg-white text-pink-700 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                基础功能引导
              </button>
              <button
                type="button"
                onClick={() => switchSection('lyrics')}
                className={`px-3 py-1 rounded-lg font-medium transition ${
                  section === 'lyrics'
                    ? 'bg-white text-pink-700 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                歌词功能引导
              </button>
            </div>

            <button
              type="button"
              onClick={onComplete}
              className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition"
              title="关闭引导"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* 主体内容 */}
        <div className="p-6 min-h-[320px] flex flex-col justify-between space-y-5">
          {/* ==================== 一、基础功能引导 ==================== */}
          {section === 'basic' && step === 0 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900">1. 三步完成 B站 音乐规范入库</h3>
                <p className="text-xs text-slate-500 mt-1">
                  面向本地音乐库与 Salt Player（椒盐音乐），同时支持改编/翻唱曲与官方原曲。
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">① 导入链接 / 收藏夹</div>
                  <p className="text-slate-500 leading-relaxed">
                    支持单视频、多 P、合集链接及个人收藏夹批量导入；运行中复制 B站 链接会自动提醒添加。
                  </p>
                </div>
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">② AI 识别与点击「依据」纠偏</div>
                  <p className="text-slate-500 leading-relaxed">
                    点击任意字段旁的<strong>「依据」</strong>可查看理由并直接输入纠偏指令，记忆支持选择<strong>单 UP / 全局 / 仅本次</strong>。
                  </p>
                </div>
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">③ 写入入库与随时原地修改</div>
                  <p className="text-slate-500 leading-relaxed">
                    入库后仍可直接修改歌曲信息与歌词，原地无损写回音乐文件并同步重命名；若文件被移走，点「打开所在位置」会自动弹出重新定位。
                  </p>
                </div>
              </div>
            </div>
          )}

          {section === 'basic' && step === 1 && (
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-semibold text-slate-900">2. 配置 AI 识别引擎</h3>
                  <p className="text-xs text-slate-500 mt-1">
                    兼容 DeepSeek、SiliconFlow 及任意 OpenAI 接口格式模型，API Key 仅保存在本机。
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
                <li>• AI 仅依据视频标题、简介与热门评论推理字段，<strong>严禁联网臆测</strong>。</li>
                <li>• <strong>AI 翻唱 vs 虚拟歌手规则</strong>：AI 模型/声线翻唱的歌手自动写 UP 主昵称（声线归入版本）；初音未来、洛天依等正式虚拟歌手直接填虚拟歌手名。</li>
                <li>• 同一 Key 同时驱动「AI 纠偏」「AI 帮写命名正则」「简介提取歌词」与「AI 校对错字」。</li>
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

          {section === 'basic' && step === 2 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                  <Disc3 className="w-4 h-4 text-pink-600" />
                  3. Salt Player 标签规范与零转码音质
                </h3>
              </div>
              <div className="space-y-2.5 text-xs text-slate-600 bg-slate-50 border border-slate-200/80 rounded-xl p-4 leading-relaxed">
                <div>
                  • <strong>多艺术家分隔符（必配）</strong>：艺术家写入为{' '}
                  <code className="bg-white px-1.5 py-0.5 rounded border border-slate-200">改编者; 原作者</code>。请在{' '}
                  <strong>Salt Player「设置 → 音乐库 → 自定义艺术家分隔符」</strong>中添加分号{' '}
                  <code className="bg-white px-1.5 py-0.5 rounded border border-slate-200">;</code>，即可完美拆分并保持顺序。
                </div>
                <div>
                  • <strong>原音质零转码</strong>：默认拉取最高音质流直接脱壳封装（大会员 Hi-Res 无损为原生 <code className="bg-white px-1 rounded">.flac</code>，其余为 <code className="bg-white px-1 rounded">.m4a</code>），避免无意义二次转码。
                </div>
                <div>
                  • <strong>输入框编辑支持</strong>：全应用输入框均支持 <code className="bg-white px-1 rounded">Ctrl+C / V / X / A</code> 与鼠标右键菜单（复制 / 粘贴 / 剪切 / 全选）。
                </div>
              </div>
            </div>
          )}

          {section === 'basic' && step === 3 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                  <FolderHeart className="w-4 h-4 text-pink-600" />
                  4. 扫码登录、去重策略与 yt-dlp 热更新
                </h3>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">扫码与去重二选一</div>
                  <p className="text-slate-500 leading-relaxed">
                    扫码登录解锁大会员 Hi-Res 音质与私密收藏夹；去重支持<strong>模式 A（本地记录跳过）</strong>或<strong>模式 B（待入库 → 出库收藏夹自动流转）</strong>。
                  </p>
                </div>
                <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200/80 space-y-1.5">
                  <div className="font-semibold text-slate-800">应用内 yt-dlp 双槽热更新</div>
                  <p className="text-slate-500 leading-relaxed">
                    若 B站 接口变动导致下载失败，在「设置 → 组件与更新」一键热更新独立 yt-dlp（强制 SHA-256 校验），随时可一键回退基线版。
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* ==================== 二、歌词功能引导 ==================== */}
          {section === 'lyrics' && step === 0 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                  <AudioLines className="w-4 h-4 text-violet-600" />
                  1. 核心理念：用户定歌词 · 模型只打时间轴
                </h3>
                <p className="text-xs text-slate-500 mt-1">
                  本地重型模型默认不会在后台自动偷跑，完全由你进入歌词工作台后按需选择触发。
                </p>
              </div>
              <div className="space-y-2 text-xs text-slate-600 bg-slate-50 border border-slate-200/80 rounded-xl p-4 leading-relaxed">
                <div>
                  • <strong>方式 A（已有歌词文本）</strong>：从 B站 字幕载入、在线搜索网易云/QQ/LRCLIB 原曲双语歌词、从简介/热评提取，或切到「LRC 源码」直接粘贴纯文本，再点右侧<strong>「执行读音序列打轴」</strong>。
                </div>
                <div>
                  • <strong>方式 B（「只打声音时间」分流）</strong>：
                  <ul className="pl-4 mt-1 space-y-1 text-slate-500">
                    <li>- <strong>参考原曲歌词</strong>：适合变调/变速/换编曲但不改词（或少量改词）的翻唱，一步对齐并保留双语翻译。</li>
                    <li>- <strong>纯声音时间轴</strong>：适合全新填词、方言说书、鬼畜，切出干净的 <code className="bg-white px-1 rounded">[mm:ss.xx]</code> 骨架后边听边填词。</li>
                  </ul>
                </div>
              </div>
            </div>
          )}

          {section === 'lyrics' && step === 1 && (
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                    <Subtitles className="w-4 h-4 text-pink-600" />
                    2. 读音序列打轴、双语格式与云端引擎
                  </h3>
                </div>
                {alignerInstalled ? (
                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-medium shrink-0">
                    <CheckCircle2 className="w-3.5 h-3.5" /> 本地组件就绪
                  </span>
                ) : (
                  <span className="px-2.5 py-1 rounded-full bg-slate-100 text-slate-600 border border-slate-200 text-xs font-medium shrink-0">
                    本地组件未安装
                  </span>
                )}
              </div>
              <div className="space-y-2 text-xs text-slate-600 bg-slate-50 border border-slate-200/80 rounded-xl p-4 leading-relaxed">
                <div>• <strong>读音序列对齐</strong>：把参考歌词与识别时间戳统一转为无调拼音 / 日文罗马音做全局对齐，即使翻唱变调或同音听错字也能精准落点，并标出琥珀色低把握行提醒核查。</div>
                <div>• <strong>双语输入支持</strong>：粘贴纯文本时自动兼容<strong>交替双行（原文/译文）</strong>与<strong>同行分隔（原文 ｜ 译文）</strong>，仅用原文打轴，译文自动挂载同一时间戳。</div>
                <div>• <strong>本地 + 云端自由切换</strong>：本地保留 FunASR、Whisper、stable-ts 及折叠兜底盲听识别；设置中也可开启 OpenAI 兼容云端打轴引擎（上传前先在本地压为轻量单声道干声）。</div>
              </div>
              <button
                type="button"
                onClick={() => onJumpToSettings('aligner')}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-slate-100 hover:bg-pink-50 text-slate-700 hover:text-pink-700 border border-slate-200 hover:border-pink-200 text-xs font-semibold transition"
              >
                <Cpu className="w-3.5 h-3.5" /> 前往「本地与云端打轴」设置
              </button>
            </div>
          )}

          {section === 'lyrics' && step === 2 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                  <Keyboard className="w-4 h-4 text-pink-600" />
                  3. 键盘极速校对流（双手不离键盘）
                </h3>
                <p className="text-xs text-slate-500 mt-1">
                  在「播放校对 / 逐行填词」视图中，配合以下快捷键可高效精修整首歌词：
                </p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200/80">
                  <div className="font-semibold text-slate-800 mb-1">
                    <kbd className="px-1.5 py-0.5 rounded bg-white border border-slate-300 font-mono text-[11px] mr-1">Space</kbd>
                    暂停改字 / 保存继续
                  </div>
                  <p className="text-slate-500 leading-relaxed">
                    播放时按空格：立即暂停并<strong>自动聚焦到当前唱到的歌词行</strong>直接改字；改完再按空格：自动保存并继续播放。
                  </p>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200/80">
                  <div className="font-semibold text-slate-800 mb-1">
                    <kbd className="px-1.5 py-0.5 rounded bg-white border border-slate-300 font-mono text-[11px] mr-1">Tab</kbd>
                    重听当前这一句
                  </div>
                  <p className="text-slate-500 leading-relaxed">
                    修改歌词时按 Tab，仅重播<strong>当前行到下一行之间</strong>的片段，播完自动暂停，光标仍留在输入框内。
                  </p>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200/80">
                  <div className="font-semibold text-slate-800 mb-1">
                    <kbd className="px-1.5 py-0.5 rounded bg-white border border-slate-300 font-mono text-[11px] mr-1">↑</kbd>
                    <kbd className="px-1.5 py-0.5 rounded bg-white border border-slate-300 font-mono text-[11px] mr-1">↓</kbd>
                    上下切换歌词行
                  </div>
                  <p className="text-slate-500 leading-relaxed">
                    随时用上下方向键快速切换到上一句或下一句继续编辑，无需伸手点鼠标。
                  </p>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200/80">
                  <div className="font-semibold text-slate-800 mb-1">
                    <kbd className="px-1.5 py-0.5 rounded bg-white border border-slate-300 font-mono text-[11px] mr-1">Shift + Space</kbd>
                    英文空格 & 复制粘贴
                  </div>
                  <p className="text-slate-500 leading-relaxed">
                    需要输入字面空格时按 <code className="bg-white px-1 rounded">Shift+Space</code>；支持 <code className="bg-white px-1 rounded">Ctrl+C/V/X</code> 与鼠标右键菜单。
                  </p>
                </div>
              </div>
            </div>
          )}

          {section === 'lyrics' && step === 3 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2">
                  <Headphones className="w-4 h-4 text-pink-600" />
                  4. 插入新句、时间微调与入库后更新
                </h3>
              </div>
              <div className="space-y-2 text-xs text-slate-600 bg-slate-50 border border-slate-200/80 rounded-xl p-4 leading-relaxed">
                <div>• <strong>「+ 插入下一句」</strong>：按当前音频播放进度，自动把新歌词行插入到当前播放位置的下一句并填好当前时间戳。</div>
                <div>• <strong>单行与整体微调</strong>：每行右侧提供 <code className="bg-white px-1 rounded">±0.1s / ±0.5s</code> 与「设为当前时间」准星按钮；顶部支持整首歌统一平移及「AI 校对错字（锁时间轴）」。</div>
                <div>• <strong>同步视频画面（720P）</strong>：点击播放器上的<strong>「同步视频」</strong>可在右侧实时流式播放无声视频画面（0 磁盘占用），支持 <code className="bg-white px-1 rounded">Space</code> 暂停定格核对硬字幕、<code className="bg-white px-1 rounded">Tab</code> 单句重播与右上角<strong>画中画悬浮</strong>。</div>
                <div>• <strong>已入库随时重改</strong>：写入音乐库后仍可点击「编辑歌词」重新打轴或精修，保存时直接原地无损更新音频内嵌歌词及同名 <code className="bg-white px-1 rounded">.lrc</code>。</div>
              </div>
            </div>
          )}

          {/* 进度点 */}
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>随时可在「设置」左下角或歌词工作台顶栏重新打开引导</span>
            <div className="flex items-center gap-1.5">
              {Array.from({ length: totalSteps }).map((_, idx) => (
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
          </div>
        </div>

        {/* 底部操作栏 */}
        <div className="px-6 py-3.5 border-t border-slate-100 bg-slate-50/70 flex items-center justify-between">
          <button
            type="button"
            onClick={onComplete}
            className="text-xs text-slate-500 hover:text-slate-800 transition"
          >
            关闭引导
          </button>
          <div className="flex items-center gap-2">
            {step > 0 && (
              <button
                type="button"
                onClick={() => setStep((s) => Math.max(0, s - 1))}
                className="px-3.5 py-1.5 rounded-xl border border-slate-200 bg-white hover:bg-slate-100 text-xs font-medium text-slate-700 inline-flex items-center gap-1 transition"
              >
                <ChevronLeft className="w-3.5 h-3.5" /> 上一步
              </button>
            )}
            {!isLast ? (
              <button
                type="button"
                onClick={() => setStep((s) => Math.min(totalSteps - 1, s + 1))}
                className="px-4 py-1.5 rounded-xl bg-pink-600 hover:bg-pink-700 text-white text-xs font-semibold inline-flex items-center gap-1 transition"
              >
                下一步 <ChevronRight className="w-3.5 h-3.5" />
              </button>
            ) : section === 'basic' ? (
              <button
                type="button"
                onClick={() => switchSection('lyrics')}
                className="px-4 py-1.5 rounded-xl bg-pink-600 hover:bg-pink-700 text-white text-xs font-semibold inline-flex items-center gap-1 transition"
              >
                继续看歌词引导 <ChevronRight className="w-3.5 h-3.5" />
              </button>
            ) : (
              <button
                type="button"
                onClick={onComplete}
                className="px-5 py-1.5 rounded-xl bg-pink-600 hover:bg-pink-700 text-white text-xs font-semibold transition"
              >
                开始使用
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
