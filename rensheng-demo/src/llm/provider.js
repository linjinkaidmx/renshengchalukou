// LLM 适配层：统一接口，可插拔。
// - MockProvider：无 API key 时使用，返回预置的编织结果（演示不依赖外部服务）
// - OpenAICompatProvider：兼容 DeepSeek / GLM / Gemini 兼容层等任意 OpenAI 协议服务
import { config } from '../config.js';

/**
 * @typedef {Object} LLMProvider
 * @property {(system: string, user: string, opts?: {json?: boolean, maxTokens?: number}) => Promise<string>} chat
 */

export class MockProvider {
  async chat(system, user) {
    // Mock 模式：返回一个标记，管线层据此走本地预置结果
    return `__MOCK__${user.slice(0, 200)}`;
  }
}

export class OpenAICompatProvider {
  async chat(system, user, opts = {}) {
    const res = await fetch(`${config.llm.baseUrl}/chat/completions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${config.llm.apiKey}`,
      },
      body: JSON.stringify({
        model: config.llm.model,
        messages: [
          { role: 'system', content: system },
          { role: 'user', content: user },
        ],
        temperature: 0.8,
        max_tokens: opts.maxTokens ?? 2048,
        ...(opts.json ? { response_format: { type: 'json_object' } } : {}),
      }),
    });
    if (!res.ok) {
      throw new Error(`LLM 调用失败: ${res.status} ${await res.text()}`);
    }
    const data = await res.json();
    return data.choices?.[0]?.message?.content ?? '';
  }
}

/** @returns {LLMProvider} */
export function createLLM() {
  return config.llmMock ? new MockProvider() : new OpenAICompatProvider();
}
