/**
 * 统一的 SSE（Server-Sent Events）流式响应读取工具。
 */
export async function readSseStream(
  body: ReadableStream<Uint8Array>,
  onEvent: (eventName: string, data: Record<string, unknown>) => void,
  defaultEventName = "message",
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const dispatch = (frame: string) => {
    let eventName = defaultEventName;
    const dataLines: string[] = [];
    for (const line of frame.split(/\r?\n/)) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (!dataLines.length) return false;
    const parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
    onEvent(eventName, parsed);
    return eventName === "done" || eventName === "error";
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep = /\r?\n\r?\n/.exec(buffer);
      while (sep) {
        const frame = buffer.slice(0, sep.index);
        buffer = buffer.slice(sep.index + sep[0].length);
        if (frame.trim() && dispatch(frame)) return;
        sep = /\r?\n\r?\n/.exec(buffer);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatch(buffer);
  } finally {
    // Abort the subscription, not the detached server generation task.
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
