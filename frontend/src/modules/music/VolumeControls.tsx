import { useEffect, useId, useRef, useSyncExternalStore, type CSSProperties, type KeyboardEvent } from "react";
import { effectsVolume, musicVolume, voiceVolume } from "./audioLevels";
import "./volume-controls.css";

type SliderSetting = Pick<typeof musicVolume, "get" | "set" | "save" | "subscribe">;
const levelKeys = new Set(["ArrowLeft", "ArrowRight", "ArrowDown", "ArrowUp", "Home", "End", "PageUp", "PageDown"]);

function VolumeSlider({ label, setting, onPreview }: {
  label: string;
  setting: SliderSetting;
  onPreview?: () => void;
}) {
  const id = useId();
  const value = useSyncExternalStore(setting.subscribe, setting.get);
  const startValue = useRef<number | null>(null);
  const touch = useRef<{
    x: number;
    y: number;
    intent: "pending" | "adjust" | "scroll";
    pendingLevel: number | null;
  } | null>(null);

  useEffect(() => {
    const finish = () => {
      startValue.current = null;
      touch.current = null;
      setting.save();
    };
    const onVisibility = () => { if (document.hidden) finish(); };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", finish);
    window.addEventListener("blur", finish);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", finish);
      window.removeEventListener("blur", finish);
      finish();
    };
  }, [setting]);

  function finishGesture(preview: boolean) {
    const start = startValue.current;
    startValue.current = null;
    touch.current = null;
    setting.save();
    const end = setting.get();
    if (preview && start !== null && end !== start && end > 0) onPreview?.();
  }

  return (
    <div className="game-volume-row" data-muted={value === 0 || undefined}>
      <label htmlFor={id}>{label}</label>
      <span className="game-volume-value" aria-hidden="true">{value}<small>%</small></span>
      <div className="game-volume-fader" style={{ "--volume-position": value + "%" } as CSSProperties}>
        <input
          id={id}
          type="range"
          min="0"
          max="100"
          step="1"
          value={value}
          aria-valuetext={value === 0 ? "静音" : value + "%"}
          onPointerDown={(event) => {
            if (!event.isPrimary || event.button !== 0) return;
            startValue.current = setting.get();
            touch.current = event.pointerType === "touch"
              ? { x: event.clientX, y: event.clientY, intent: "pending", pendingLevel: null }
              : null;
          }}
          onPointerMove={(event) => {
            const gesture = touch.current;
            if (!event.isPrimary || gesture?.intent !== "pending") return;
            const dx = Math.abs(event.clientX - gesture.x);
            const dy = Math.abs(event.clientY - gesture.y);
            if (Math.max(dx, dy) < 6) return;
            gesture.intent = dx > dy ? "adjust" : "scroll";
            if (gesture.intent === "adjust" && gesture.pendingLevel !== null) {
              setting.set(gesture.pendingLevel, { deferSave: true });
            }
          }}
          onPointerUp={(event) => {
            if (!event.isPrimary) return;
            const gesture = touch.current;
            if (gesture?.intent === "pending" && gesture.pendingLevel !== null) {
              setting.set(gesture.pendingLevel, { deferSave: true });
            }
            finishGesture(gesture?.intent !== "scroll");
          }}
          onPointerCancel={() => finishGesture(false)}
          onKeyDown={(event) => {
            if (levelKeys.has(event.key)) startValue.current ??= setting.get();
          }}
          onKeyUp={(event) => {
            if (levelKeys.has(event.key)) finishGesture(true);
          }}
          onBlur={() => finishGesture(false)}
          onChange={(event) => {
            const next = event.currentTarget.valueAsNumber;
            const gesture = touch.current;
            // 手机的原生滑杆在手指刚落下时就发出 input，先分清横拖、点按和滚动。
            if (gesture && gesture.intent !== "adjust") {
              gesture.pendingLevel = next;
              return;
            }
            setting.set(next, { deferSave: startValue.current !== null });
          }}
        />
        <span className="game-volume-rail" aria-hidden="true" />
      </div>
    </div>
  );
}

function keepSliderKeys(event: KeyboardEvent) {
  if (event.key !== "Escape" && event.key !== "Tab") event.stopPropagation();
}

export function VolumeControls({ includeVoice = true, effects = effectsVolume, onEffectsPreview }: {
  includeVoice?: boolean;
  effects?: SliderSetting;
  onEffectsPreview?: () => void;
}) {
  return (
    <div className="game-volume-controls" onKeyDown={keepSliderKeys} onKeyUp={keepSliderKeys}>
      <VolumeSlider label="背景音乐" setting={musicVolume} />
      {includeVoice && <VolumeSlider label="人物配音" setting={voiceVolume} />}
      <VolumeSlider label="交互音效" setting={effects} onPreview={onEffectsPreview} />
    </div>
  );
}
