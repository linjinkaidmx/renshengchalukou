/**
 * BgmHost —— 全局 BGM 无界面激活宿主（挂在 App 根部，与登录弹层/AskUser 同级）。
 *
 * 全局播放器单例负责实际播放；这里仅监听首次用户交互以解锁浏览器自动播放策略，
 * 不再在右上角渲染悬浮曲名标识、音量条或独立按钮（静音/开关由 StoryControls 与 MiniGameHost 各自提供）。
 */
import { useEffect } from "react";
import { bgmPlayer } from "./bgmPlayer";

export function BgmHost() {
  useEffect(() => {
    const activate = () => bgmPlayer.activate();
    window.addEventListener("pointerdown", activate, { once: true });
    window.addEventListener("click", activate, { once: true });
    window.addEventListener("keydown", activate, { once: true });
    return () => {
      window.removeEventListener("pointerdown", activate);
      window.removeEventListener("click", activate);
      window.removeEventListener("keydown", activate);
    };
  }, []);

  return null;
}
