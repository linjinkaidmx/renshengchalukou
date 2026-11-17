/**
 * Shared HTTP transport for the real Story Weaver API.
 * It never switches to DemoAdapter when the server is unavailable.
 */
export class ApiAdapter {
  protected readonly baseUrl = import.meta.env.VITE_STORY_WEAVER_API_BASE_URL ?? "";
  protected activeRunId: string | null = null;

  hydrate(runs: Array<{ run_id: string; mode: string; status: string }>) {
    const active = runs.find((run) => run.mode === "api" && run.status !== "completed");
    this.activeRunId = active?.run_id ?? null;
  }

  protected setActiveRunId(runId: string | null) {
    this.activeRunId = runId;
  }

  protected getActiveRunId() {
    return this.activeRunId;
  }

  protected async request<T>(path: string, init?: RequestInit): Promise<T> {
    const url = this.baseUrl.replace(/\/$/, "") + path;
    const response = await fetch(url, {
      ...init,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });

    if (!response.ok) {
      const body = await response.json().catch(() => null) as
        | { detail?: string | { code?: string; message?: string }; message?: string; error_code?: string }
        | null;
      const detail = body?.detail;
      const message = typeof detail === "string"
        ? detail
        : detail?.message ?? body?.message ?? "FastAPI 请求失败：HTTP " + response.status;
      const code = typeof detail === "object" ? detail?.code : body?.error_code;
      throw new Error(code ? "[" + code + "] " + message : message);
    }

    return response.json() as Promise<T>;
  }

  protected get<T>(path: string): Promise<T> {
    return this.request<T>(path, { method: "GET" });
  }

  protected post<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>(path, {
      method: "POST",
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  }

  protected patch<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>(path, {
      method: "PATCH",
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  }

  protected put<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>(path, {
      method: "PUT",
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  }
}
