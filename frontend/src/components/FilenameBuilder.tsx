import React, { useMemo, useState } from 'react';
import { Check, GripVertical, Loader2, Plus, RotateCcw, Sparkles, Wand2, X } from 'lucide-react';
import type { RegexRuleItem } from '../types';
import { api } from '../api';

export interface TemplateBlock {
  uid: string;
  token: string;
  label: string;
  kind: 'field' | 'sep';
}

export interface PresetRegexMeta extends RegexRuleItem {
  example: string;
}

const FIELD_TOKENS: { token: string; label: string }[] = [
  { token: '{title}', label: '完整标题' },
  { token: '{artist}', label: '完整艺术家' },
  { token: '{original_title}', label: '原曲名' },
  { token: '{version}', label: '版本' },
  { token: '{arranger}', label: '改编者' },
  { token: '{original_artist}', label: '原作者' },
  { token: '{bvid}', label: 'BV号' },
  { token: '{uploader}', label: 'UP主' },
];

const SEP_TOKENS: { token: string; label: string }[] = [
  { token: ' - ', label: ' - ' },
  { token: '_', label: '_' },
  { token: ' ', label: '空格' },
  { token: ' (', label: ' (' },
  { token: ')', label: ')' },
  { token: ' [', label: ' [' },
  { token: ']', label: ']' },
];

const TOKEN_LABEL_MAP = new Map<string, { label: string; kind: 'field' | 'sep' }>([
  ...FIELD_TOKENS.map((f) => [f.token, { label: f.label, kind: 'field' as const }] as const),
  ...SEP_TOKENS.map((s) => [s.token, { label: s.label, kind: 'sep' as const }] as const),
]);

export const PRESET_REGEX_RULES: PresetRegexMeta[] = [
  {
    id: 'strip_brackets',
    label: '去除书名号与方括号',
    pattern: '[《》【】\\[\\]]',
    replacement: '',
    enabled: true,
    example: '《晴天》 → 晴天',
  },
  {
    id: 'feat_style',
    label: '第二位起艺术家改为 (feat. xxx)',
    pattern: ';\\s+([^;]+)$',
    replacement: ' (feat. \\1)',
    enabled: true,
    example: '折原露露; 周杰伦 → 折原露露 (feat. 周杰伦)',
  },
  {
    id: 'artist_ideographic_comma',
    label: '艺术家分号改用顿号',
    pattern: ';\\s*',
    replacement: '、',
    enabled: true,
    example: 'A; B → A、B',
  },
  {
    id: 'artist_comma',
    label: '艺术家分号改用英文逗号',
    pattern: ';\\s*',
    replacement: ', ',
    enabled: true,
    example: 'A; B → A, B',
  },
  {
    id: 'halfwidth_parens',
    label: '全角括号转为半角括号',
    pattern: '（([^）]*)）',
    replacement: '(\\1)',
    enabled: true,
    example: '（钢琴版） → (钢琴版)',
  },
  {
    id: 'strip_version_suffix',
    label: '去除版本中的「版」字',
    pattern: '([（(][^）)]*?)版([）)])',
    replacement: '\\1\\2',
    enabled: true,
    example: '（钢琴版） → （钢琴）',
  },
  {
    id: 'strip_cover_tail',
    label: '去除末尾 Cover / 翻唱字样',
    pattern: '(?i)\\s*(?:cover|翻唱)\\s*$',
    replacement: '',
    enabled: true,
    example: '晴天 Cover → 晴天',
  },
  {
    id: 'collapse_spaces',
    label: '合并连续多余空格',
    pattern: '\\s{2,}',
    replacement: ' ',
    enabled: true,
    example: '晴天  -  周杰伦 → 晴天 - 周杰伦',
  },
];

let uidSeq = 1;
function nextUid(): string {
  uidSeq += 1;
  return `blk_${Date.now()}_${uidSeq}`;
}

export function parseTemplateToBlocks(template: string): TemplateBlock[] {
  const src = template || '{title} - {artist}';
  const blocks: TemplateBlock[] = [];
  const regex = /(\{[a-z_]+\})/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = regex.exec(src)) !== null) {
    if (match.index > lastIndex) {
      const lit = src.slice(lastIndex, match.index);
      const knownSep = TOKEN_LABEL_MAP.get(lit);
      blocks.push({
        uid: nextUid(),
        token: lit,
        label: knownSep?.label ?? lit,
        kind: 'sep',
      });
    }
    const tok = match[1];
    const knownField = TOKEN_LABEL_MAP.get(tok);
    blocks.push({
      uid: nextUid(),
      token: tok,
      label: knownField?.label ?? tok,
      kind: 'field',
    });
    lastIndex = regex.lastIndex;
  }

  if (lastIndex < src.length) {
    const tail = src.slice(lastIndex);
    const knownSep = TOKEN_LABEL_MAP.get(tail);
    blocks.push({
      uid: nextUid(),
      token: tail,
      label: knownSep?.label ?? tail,
      kind: 'sep',
    });
  }

  return blocks;
}

export function serializeBlocksToTemplate(blocks: TemplateBlock[]): string {
  return blocks.map((b) => b.token).join('');
}

interface Props {
  template: string;
  regexRules: RegexRuleItem[];
  onTemplateChange: (nextTemplate: string) => void;
  onRegexRulesChange: (nextRules: RegexRuleItem[]) => void;
  previewArrangement: string;
  previewOriginal: string;
}

export const FilenameBuilder: React.FC<Props> = ({
  template,
  regexRules,
  onTemplateChange,
  onRegexRulesChange,
  previewArrangement,
  previewOriginal,
}) => {
  const blocks = useMemo(() => parseTemplateToBlocks(template), [template]);

  const [draggingTpl, setDraggingTpl] = useState<
    | { source: 'canvas'; index: number }
    | { source: 'palette'; token: string }
    | null
  >(null);

  const [draggingRule, setDraggingRule] = useState<
    | { source: 'active'; index: number }
    | { source: 'pool'; rule: PresetRegexMeta }
    | null
  >(null);

  const [aiReq, setAiReq] = useState('');
  const [aiLoading, setAiLoading] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiDraft, setAiDraft] = useState<{
    rule: RegexRuleItem;
    example: string;
    preview_arrangement_before: string;
    preview_arrangement_after: string;
    preview_original_before: string;
    preview_original_after: string;
  } | null>(null);

  const handleGenerateAiRule = async () => {
    const cleaned = aiReq.trim();
    if (!cleaned) return;
    setAiLoading(true);
    setAiError(null);
    setAiDraft(null);
    try {
      const res = await api.generateRegexRule(cleaned);
      setAiDraft(res);
    } catch (err) {
      setAiError(err instanceof Error ? err.message : 'AI 生成规则失败');
    } finally {
      setAiLoading(false);
    }
  };

  const acceptAiRule = () => {
    if (!aiDraft) return;
    onRegexRulesChange([...regexRules, aiDraft.rule]);
    setAiDraft(null);
    setAiReq('');
  };

  const updateBlocks = (next: TemplateBlock[]) => {
    onTemplateChange(serializeBlocksToTemplate(next));
  };

  const appendToken = (token: string) => {
    const meta = TOKEN_LABEL_MAP.get(token);
    updateBlocks([
      ...blocks,
      {
        uid: nextUid(),
        token,
        label: meta?.label ?? token,
        kind: meta?.kind ?? 'sep',
      },
    ]);
  };

  const removeBlockAt = (index: number) => {
    updateBlocks(blocks.filter((_, i) => i !== index));
  };

  const handleDropOnCanvasSlot = (targetIndex: number) => {
    if (!draggingTpl) return;
    const next = [...blocks];
    if (draggingTpl.source === 'canvas') {
      const from = draggingTpl.index;
      if (from === targetIndex || from < 0 || from >= next.length) {
        setDraggingTpl(null);
        return;
      }
      const [moved] = next.splice(from, 1);
      const insertAt = from < targetIndex ? targetIndex - 1 : targetIndex;
      next.splice(Math.max(0, Math.min(next.length, insertAt)), 0, moved);
      updateBlocks(next);
    } else {
      const meta = TOKEN_LABEL_MAP.get(draggingTpl.token);
      next.splice(targetIndex, 0, {
        uid: nextUid(),
        token: draggingTpl.token,
        label: meta?.label ?? draggingTpl.token,
        kind: meta?.kind ?? 'sep',
      });
      updateBlocks(next);
    }
    setDraggingTpl(null);
  };

  const enabledRuleIds = useMemo(() => new Set(regexRules.map((r) => r.id)), [regexRules]);
  const availablePresetRules = useMemo(
    () => PRESET_REGEX_RULES.filter((r) => !enabledRuleIds.has(r.id)),
    [enabledRuleIds],
  );

  const addPresetRule = (rule: PresetRegexMeta, insertIndex?: number) => {
    if (enabledRuleIds.has(rule.id)) return;
    const next = [...regexRules];
    const item: RegexRuleItem = {
      id: rule.id,
      label: rule.label,
      pattern: rule.pattern,
      replacement: rule.replacement,
      enabled: true,
    };
    if (typeof insertIndex === 'number') {
      next.splice(insertIndex, 0, item);
    } else {
      next.push(item);
    }
    onRegexRulesChange(next);
  };

  const removeActiveRule = (id: string) => {
    onRegexRulesChange(regexRules.filter((r) => r.id !== id));
  };

  const handleDropOnRuleIndex = (targetIndex: number) => {
    if (!draggingRule) return;
    if (draggingRule.source === 'active') {
      const from = draggingRule.index;
      if (from === targetIndex || from < 0 || from >= regexRules.length) {
        setDraggingRule(null);
        return;
      }
      const next = [...regexRules];
      const [moved] = next.splice(from, 1);
      const insertAt = from < targetIndex ? targetIndex - 1 : targetIndex;
      next.splice(Math.max(0, Math.min(next.length, insertAt)), 0, moved);
      onRegexRulesChange(next);
    } else {
      addPresetRule(draggingRule.rule, targetIndex);
    }
    setDraggingRule(null);
  };

  return (
    <div className="space-y-5">
      {/* 1. 拖拽拼接文件名结构 */}
      <div className="space-y-2.5">
        <div className="flex items-center justify-between">
          <div>
            <div className="text-xs font-semibold text-slate-800">文件名结构（拖拽积木拼接与排序）</div>
            <div className="text-[11px] text-slate-400">
              从下方积木池拖入或点击字段、分隔符；拖动上方积木可调整前后顺序。
            </div>
          </div>
          <button
            type="button"
            onClick={() => onTemplateChange('{title} - {artist}')}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs text-slate-600 bg-slate-100 hover:bg-slate-200/70 transition"
          >
            <RotateCcw className="w-3 h-3" /> 恢复默认
          </button>
        </div>

        {/* 积木放置画布 */}
        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            handleDropOnCanvasSlot(blocks.length);
          }}
          className="min-h-[54px] p-2.5 rounded-xl border-2 border-dashed border-pink-200 bg-pink-50/25 flex flex-wrap items-center gap-1.5"
        >
          {blocks.length === 0 ? (
            <span className="text-xs text-slate-400 px-2">
              请从下方拖入或点击字段积木组成文件名…
            </span>
          ) : (
            blocks.map((blk, idx) => (
              <div
                key={blk.uid}
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData('text/plain', blk.token);
                  setDraggingTpl({ source: 'canvas', index: idx });
                }}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  handleDropOnCanvasSlot(idx);
                }}
                onDragEnd={() => setDraggingTpl(null)}
                className={`group inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium cursor-grab active:cursor-grabbing select-none border shadow-2xs transition ${
                  blk.kind === 'field'
                    ? 'bg-white border-pink-300 text-pink-800'
                    : 'bg-slate-100 border-slate-300 text-slate-700 font-mono'
                }`}
              >
                <GripVertical className="w-3 h-3 opacity-45 shrink-0" />
                <span>{blk.label}</span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    removeBlockAt(idx);
                  }}
                  className="ml-0.5 text-slate-400 hover:text-red-600 rounded"
                  title="移除"
                >
                  <X className="w-3 h-3" />
                </button>
              </div>
            ))
          )}
        </div>

        {/* 可用积木池 */}
        <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-medium text-slate-500 mr-1">信息字段：</span>
            {FIELD_TOKENS.map((f) => (
              <button
                key={f.token}
                type="button"
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData('text/plain', f.token);
                  setDraggingTpl({ source: 'palette', token: f.token });
                }}
                onDragEnd={() => setDraggingTpl(null)}
                onClick={() => appendToken(f.token)}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white border border-slate-200 hover:border-pink-300 hover:text-pink-700 text-xs text-slate-700 cursor-grab active:cursor-grabbing transition"
                title={`拖拽到上方或点击添加 ${f.token}`}
              >
                <Plus className="w-3 h-3 text-pink-500" />
                {f.label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-medium text-slate-500 mr-1">连接符号：</span>
            {SEP_TOKENS.map((s) => (
              <button
                key={s.token}
                type="button"
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData('text/plain', s.token);
                  setDraggingTpl({ source: 'palette', token: s.token });
                }}
                onDragEnd={() => setDraggingTpl(null)}
                onClick={() => appendToken(s.token)}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white border border-slate-200 hover:border-pink-300 text-xs font-mono text-slate-700 cursor-grab active:cursor-grabbing transition"
                title="拖拽到上方或点击添加分隔符"
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* 2. 拖拽启用 & 排序预设正则清洗规则 + AI 帮写 */}
      <div className="space-y-2.5">
        <div>
          <div className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-pink-500" />
            文件名自动清洗规则（拖拽启用与排序，无需手写正则）
          </div>
          <div className="text-[11px] text-slate-400">
            将左侧需要的清洗规则拖到右侧「已启用规则链」（或点击添加），或直接用下方「AI 帮写」生成专属规则。
          </div>
        </div>

        {/* AI 帮写规则输入栏 */}
        <div className="p-3 rounded-xl bg-gradient-to-r from-pink-50/60 to-indigo-50/50 border border-pink-200/70 space-y-2.5">
          <div className="flex items-center gap-2">
            <Wand2 className="w-4 h-4 text-pink-600 shrink-0" />
            <input
              type="text"
              value={aiReq}
              onChange={(e) => setAiReq(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  handleGenerateAiRule();
                }
              }}
              placeholder="AI 帮写规则：用白话描述需求，例如「把【纯享版】删掉」「把全角括号换成方括号」..."
              className="flex-1 px-3 py-1.5 text-xs rounded-lg border border-pink-200 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/25 focus:border-pink-500"
            />
            <button
              type="button"
              disabled={aiLoading || !aiReq.trim()}
              onClick={handleGenerateAiRule}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-700 disabled:opacity-50 text-white text-xs font-semibold shrink-0 transition"
            >
              {aiLoading ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" /> 生成中…
                </>
              ) : (
                <>
                  <Wand2 className="w-3.5 h-3.5" /> AI 帮写
                </>
              )}
            </button>
          </div>

          {aiError && (
            <div className="text-xs text-red-600 bg-white/80 border border-red-200 rounded-lg px-2.5 py-1.5">
              {aiError}
            </div>
          )}

          {aiDraft && (
            <div className="p-3 rounded-lg bg-white border border-pink-300 shadow-2xs space-y-2 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-indigo-100 text-indigo-700 shrink-0">
                    AI 生成预览
                  </span>
                  <span className="font-semibold text-slate-900 truncate">{aiDraft.rule.label}</span>
                  {aiDraft.example && (
                    <span className="text-slate-400 truncate">（{aiDraft.example}）</span>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => setAiDraft(null)}
                    className="px-2.5 py-1 rounded-md text-slate-500 hover:bg-slate-100 transition"
                  >
                    放弃
                  </button>
                  <button
                    type="button"
                    onClick={acceptAiRule}
                    className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white font-medium transition"
                  >
                    <Check className="w-3.5 h-3.5" /> 确认加入处理链
                  </button>
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1 text-[11px] bg-slate-50 rounded-md p-2">
                <div className="truncate">
                  <span className="text-slate-500">改编曲实测：</span>
                  <span className="text-slate-400 line-through mr-1">
                    {aiDraft.preview_arrangement_before}
                  </span>
                  <span className="text-emerald-700 font-mono font-medium">
                    → {aiDraft.preview_arrangement_after}
                  </span>
                </div>
                <div className="truncate">
                  <span className="text-slate-500">原曲实测：</span>
                  <span className="text-slate-400 line-through mr-1">
                    {aiDraft.preview_original_before}
                  </span>
                  <span className="text-emerald-700 font-mono font-medium">
                    → {aiDraft.preview_original_after}
                  </span>
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {/* 左侧：可用规则池 */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 space-y-2">
            <div className="text-[11px] font-semibold text-slate-600">
              可用规则库 ({availablePresetRules.length})
            </div>
            {availablePresetRules.length === 0 ? (
              <p className="text-xs text-slate-400 py-4 text-center">全部内置规则均已启用</p>
            ) : (
              <div className="space-y-1.5 max-h-52 overflow-y-auto pr-1">
                {availablePresetRules.map((rule) => (
                  <div
                    key={rule.id}
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.setData('text/plain', rule.id);
                      setDraggingRule({ source: 'pool', rule });
                    }}
                    onDragEnd={() => setDraggingRule(null)}
                    onClick={() => addPresetRule(rule)}
                    className="p-2 rounded-lg bg-white border border-slate-200 hover:border-pink-300 cursor-grab active:cursor-grabbing flex items-center justify-between gap-2 transition"
                    title="拖到右侧启用，或点击直接添加"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-slate-800 truncate">
                        {rule.label}
                      </div>
                      <div className="text-[11px] text-slate-400 truncate mt-0.5">
                        {rule.example}
                      </div>
                    </div>
                    <Plus className="w-4 h-4 text-pink-500 shrink-0" />
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 右侧：已启用规则链 */}
          <div
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              handleDropOnRuleIndex(regexRules.length);
            }}
            className="rounded-xl border-2 border-dashed border-pink-200 bg-pink-50/20 p-3 space-y-2 min-h-[140px]"
          >
            <div className="text-[11px] font-semibold text-pink-800">
              已启用处理链（按顺序执行，{regexRules.length} 条）
            </div>
            {regexRules.length === 0 ? (
              <p className="text-xs text-slate-400 py-6 text-center">
                把左侧规则拖到这里即可生效（当前不做额外正则替换）
              </p>
            ) : (
              <div className="space-y-1.5 max-h-52 overflow-y-auto pr-1">
                {regexRules.map((rule, idx) => {
                  const preset = PRESET_REGEX_RULES.find((p) => p.id === rule.id);
                  return (
                    <div
                      key={rule.id}
                      draggable
                      onDragStart={(e) => {
                        e.dataTransfer.setData('text/plain', rule.id);
                        setDraggingRule({ source: 'active', index: idx });
                      }}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        handleDropOnRuleIndex(idx);
                      }}
                      onDragEnd={() => setDraggingRule(null)}
                      className="p-2 rounded-lg bg-white border border-pink-300 shadow-2xs cursor-grab active:cursor-grabbing flex items-center justify-between gap-2"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <GripVertical className="w-3.5 h-3.5 text-pink-400 shrink-0" />
                        <span className="text-[10px] font-bold w-4 h-4 rounded-full bg-pink-100 text-pink-700 flex items-center justify-center shrink-0">
                          {idx + 1}
                        </span>
                        <div className="min-w-0">
                          <div className="text-xs font-medium text-slate-800 truncate flex items-center gap-1.5">
                            {rule.id.startsWith('ai_') && (
                              <span className="text-[10px] px-1 py-0.2 rounded bg-indigo-100 text-indigo-700 font-semibold shrink-0">
                                AI
                              </span>
                            )}
                            <span className="truncate">{rule.label}</span>
                          </div>
                          {preset?.example && (
                            <div className="text-[11px] text-slate-400 truncate">
                              {preset.example}
                            </div>
                          )}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => removeActiveRule(rule.id)}
                        className="p-1 text-slate-400 hover:text-red-600 rounded transition shrink-0"
                        title="移除此规则"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 3. 双模式实时预览（改编曲 vs 原曲） */}
      <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-1.5 text-xs">
        <div className="flex items-center justify-between gap-2">
          <span className="shrink-0 font-medium text-slate-500">改编曲预览：</span>
          <span className="font-mono text-slate-800 truncate">{previewArrangement}</span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="shrink-0 font-medium text-slate-500">原曲预览：</span>
          <span className="font-mono text-pink-700 truncate">{previewOriginal}</span>
        </div>
      </div>
    </div>
  );
};
