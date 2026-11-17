/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_STORY_MODE?: "demo" | "api";
  readonly VITE_STORY_WEAVER_API_BASE_URL?: string;
}
interface ImportMeta { readonly env: ImportMetaEnv; }
