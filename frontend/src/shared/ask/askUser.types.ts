// Ask User 工具 —— 类型定义
// 对齐 Anthropic Claude Code「AskUserQuestion」工具协议。
// 用途：让 Story Weaver Agent 在编织故事的过程中，反过来向用户提问、澄清意图。

/** 单个选项：label 供快速扫读，description 承载真正的取舍说明 */
export interface AskOption {
  label: string;
  description: string;
}

/** 一个问题块 */
export interface AskQuestion {
  /** 完整问句，直接展示给用户 */
  question: string;
  /** 短标签（chip/tag 样式，建议 ≤ 12 字） */
  header: string;
  /** 选项（2-4 个） */
  options: AskOption[];
  /** 是否允许多选 */
  multiSelect?: boolean;
  /** 是否显示底部自由输入（默认 true） */
  allowCustom?: boolean;
}

/** 一次提问：一个 Agent 决策点，可含 1-4 个问题 */
export interface AskUserRequest {
  /** 本次请求唯一 id，用于关联答案 */
  requestId: string;
  questions: AskQuestion[];
}

/** 用户对单个问题的回答：值为选中的 label（多选为数组），或 Other 自由文本 */
export type AskAnswerValue = string | string[];

/** 完整回答：answers 以 question 原文为 key（与官方协议一致） */
export interface AskUserResponse {
  requestId: string;
  answers: Record<string, AskAnswerValue>;
  /** 用户直接输入的整体自由回复 */
  response?: string;
  /** 用户是否主动放弃回答 */
  dismissed: boolean;
}
