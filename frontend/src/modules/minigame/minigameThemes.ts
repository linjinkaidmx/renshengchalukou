import type { BgmTrackView } from "../../shared/types";

export interface MinigameThemeMeta {
  categoryLabel: string;
  themeClass: string;
  accentColor: string;
  defaultScene: string;
  bgm: BgmTrackView;
}

const DEFAULT_MINIGAME_THEME: MinigameThemeMeta = {
  categoryLabel: "关键抉择 · 破局挑战",
  themeClass: "mg-theme-default",
  accentColor: "#f0b865",
  defaultScene: "/bg-fallback/scenes/suspense/rainy-crossing.webp",
  bgm: {
    track_id: "mg-bgm-default",
    title: "Turn Suspense",
    artist: "系统曲库",
    url: "/music/turn-suspense.wav",
    mood: "转折悬念",
    timing: "关键抉择",
    rhythm: "中",
    fade_seconds: 0.9,
    volume: 42,
    is_default: true,
  },
};

export const MINIGAME_THEMES: Record<string, MinigameThemeMeta> = {
  evidence_desk: {
    categoryLabel: "文件核对 · 对照判断",
    themeClass: "mg-theme-evidence",
    accentColor: "#f59e0b",
    defaultScene: "/bg-fallback/scenes/suspense/archive-room.webp",
    bgm: {
      track_id: "mg-bgm-evidence",
      title: "Comfortable Mystery",
      artist: "Kevin MacLeod",
      url: "/music/转折悬念-剧情推进-Comfortable Mystery.mp3",
      mood: "推理排查",
      timing: "文件核对",
      rhythm: "慢",
      fade_seconds: 0.9,
      volume: 42,
      is_default: false,
    },
  },
  dino_runner: {
    categoryLabel: "横版跑酷 · 极速跨越",
    themeClass: "mg-theme-dino",
    accentColor: "#34d399",
    defaultScene: "/bg-fallback/scenes/suspense/rainy-crossing.webp",
    bgm: {
      track_id: "mg-bgm-dino",
      title: "Strive Forward",
      artist: "系统曲库",
      url: "/music/strive-forward.wav",
      mood: "热血突围",
      timing: "极速冲刺",
      rhythm: "快",
      fade_seconds: 0.6,
      volume: 42,
      is_default: false,
    },
  },
  bullet_dodge: {
    categoryLabel: "狭路闪避 · 心志突围",
    themeClass: "mg-theme-bullet",
    accentColor: "#38bdf8",
    defaultScene: "/bg-fallback/scenes/suspense/rainy-crossing.webp",
    bgm: {
      track_id: "mg-bgm-bullet",
      title: "Tense Chase",
      artist: "系统曲库",
      url: "/music/tense-chase.wav",
      mood: "高能突围",
      timing: "危机爆发",
      rhythm: "快",
      fade_seconds: 0.6,
      volume: 44,
      is_default: false,
    },
  },
  gold_grapple: {
    categoryLabel: "限时打捞 · 机械摆钩",
    themeClass: "mg-theme-grapple",
    accentColor: "#fbbf24",
    defaultScene: "/bg-fallback/scenes/suspense/old-study.webp",
    bgm: {
      track_id: "mg-bgm-grapple",
      title: "Strive Forward",
      artist: "系统曲库",
      url: "/music/strive-forward.wav",
      mood: "争分夺秒",
      timing: "关键抢救",
      rhythm: "中",
      fade_seconds: 0.8,
      volume: 42,
      is_default: false,
    },
  },
  stealth_slide: {
    categoryLabel: "暗影滑行 · 潜入撤离",
    themeClass: "mg-theme-stealth",
    accentColor: "#2dd4bf",
    defaultScene: "/bg-fallback/scenes/suspense/alley-fog.webp",
    bgm: {
      track_id: "mg-bgm-stealth",
      title: "Darkest Child",
      artist: "Kevin MacLeod",
      url: "/music/转折悬念-冲突紧张段-Darkest Child.mp3",
      mood: "潜行压迫",
      timing: "暗夜潜入",
      rhythm: "中",
      fade_seconds: 0.8,
      volume: 42,
      is_default: false,
    },
  },
  rhythm_lanes: {
    categoryLabel: "四轨心跳 · 霓虹节拍",
    themeClass: "mg-theme-rhythm",
    accentColor: "#f472b6",
    defaultScene: "/bg-fallback/scenes/uplift/rooftop-night.webp",
    bgm: {
      track_id: "mg-bgm-rhythm",
      title: "Highlight Achieve",
      artist: "系统曲库",
      url: "/music/highlight-achieve.wav",
      mood: "高燃节奏",
      timing: "心跳高潮",
      rhythm: "快",
      fade_seconds: 0.5,
      volume: 38,
      is_default: false,
    },
  },
  memory_sequence: {
    categoryLabel: "瞬时记忆 · 线索复现",
    themeClass: "mg-theme-memory",
    accentColor: "#6ec6ff",
    defaultScene: "/bg-fallback/scenes/suspense/archive-room.webp",
    bgm: {
      track_id: "mg-bgm-memory",
      title: "Comfortable Mystery",
      artist: "Kevin MacLeod",
      url: "/music/转折悬念-剧情推进-Comfortable Mystery.mp3",
      mood: "转折悬念",
      timing: "剧情推进",
      rhythm: "慢",
      fade_seconds: 0.9,
      volume: 44,
      is_default: false,
    },
  },
  timing_strike: {
    categoryLabel: "极限反应 · 精准拍板",
    themeClass: "mg-theme-timing",
    accentColor: "#ff9d47",
    defaultScene: "/bg-fallback/scenes/uplift/boxing-gym.webp",
    bgm: {
      track_id: "mg-bgm-timing",
      title: "Tense Chase",
      artist: "系统曲库",
      url: "/music/tense-chase.wav",
      mood: "冲突紧张",
      timing: "高能对决",
      rhythm: "快",
      fade_seconds: 0.7,
      volume: 42,
      is_default: false,
    },
  },
  minefield_scan: {
    categoryLabel: "战术排雷 · 危险侦查",
    themeClass: "mg-theme-minefield",
    accentColor: "#5eead4",
    defaultScene: "/bg-fallback/scenes/suspense/alley-fog.webp",
    bgm: {
      track_id: "mg-bgm-minefield",
      title: "Turn Suspense",
      artist: "系统曲库",
      url: "/music/turn-suspense.wav",
      mood: "转折悬念",
      timing: "推理排查",
      rhythm: "中",
      fade_seconds: 0.8,
      volume: 40,
      is_default: false,
    },
  },
  stroop_calm: {
    categoryLabel: "高压抗扰 · 冷静决断",
    themeClass: "mg-theme-stroop",
    accentColor: "#f7c96e",
    defaultScene: "/bg-fallback/scenes/uplift/boardroom-view.webp",
    bgm: {
      track_id: "mg-bgm-stroop",
      title: "Darkest Child",
      artist: "Kevin MacLeod",
      url: "/music/转折悬念-冲突紧张段-Darkest Child.mp3",
      mood: "冲突紧张",
      timing: "紧迫倒计时",
      rhythm: "中",
      fade_seconds: 0.7,
      volume: 44,
      is_default: false,
    },
  },
  clue_lock: {
    categoryLabel: "密码破译 · 机密开启",
    themeClass: "mg-theme-lock",
    accentColor: "#eab308",
    defaultScene: "/bg-fallback/scenes/suspense/old-study.webp",
    bgm: {
      track_id: "mg-bgm-lock",
      title: "Comfortable Mystery",
      artist: "Kevin MacLeod",
      url: "/music/转折悬念-剧情推进-Comfortable Mystery.mp3",
      mood: "解谜推演",
      timing: "秘密档案",
      rhythm: "慢",
      fade_seconds: 0.9,
      volume: 42,
      is_default: false,
    },
  },
  crossroad_route: {
    categoryLabel: "人生岔路 · 局势贯通",
    themeClass: "mg-theme-route",
    accentColor: "#34d399",
    defaultScene: "/bg-fallback/scenes/suspense/rainy-crossing.webp",
    bgm: {
      track_id: "mg-bgm-route",
      title: "Strive Forward",
      artist: "系统曲库",
      url: "/music/strive-forward.wav",
      mood: "奋斗破局",
      timing: "抉择贯通",
      rhythm: "中",
      fade_seconds: 0.9,
      volume: 42,
      is_default: false,
    },
  },
};

const CONTEXT_SCENE_RULES: Array<[RegExp, string]> = [
  [/办公室|工位|公司|加班|老板|主管/, "/bg-fallback/scenes/realistic/office-dusk.webp"],
  [/会议|谈判|汇报|竞标|高管/, "/bg-fallback/scenes/uplift/boardroom-view.webp"],
  [/医院|病房|诊所|医生|手术/, "/bg-fallback/scenes/realistic/hospital-corridor.webp"],
  [/学校|教室|考场|同学|老师|毕业/, "/bg-fallback/scenes/realistic/classroom-afternoon.webp"],
  [/地铁|车站|高铁|站台|赶车/, "/bg-fallback/scenes/realistic/subway-night.webp"],
  [/咖啡|表白|约会|书店|告白/, "/bg-fallback/scenes/romance/cafe-warm.webp"],
  [/海边|沙滩|海岸/, "/bg-fallback/scenes/romance/seaside-boardwalk.webp"],
  [/雨夜|雨水|路口|岔路|街头/, "/bg-fallback/scenes/suspense/rainy-crossing.webp"],
  [/档案|资料|记录|密码|保险柜/, "/bg-fallback/scenes/suspense/archive-room.webp"],
  [/书房|老宅|钥匙|古宅/, "/bg-fallback/scenes/suspense/old-study.webp"],
  [/森林|村庄|山间|郊外|乡间/, "/bg-fallback/scenes/healing/forest-sunbeam.webp"],
  [/天台|夜景|城市|高楼/, "/bg-fallback/scenes/uplift/rooftop-night.webp"],
  [/拳馆|对决|比赛|擂台/, "/bg-fallback/scenes/uplift/boxing-gym.webp"],
  [/修仙|仙|剑|灵|奇幻|魔法/, "/bg-fallback/scenes/fantasy/bamboo-sword.webp"],
];

const GENRE_MAIN_SCENES: Record<string, string> = {
  realistic: "/bg-fallback/realistic.webp",
  romance: "/bg-fallback/romance.webp",
  healing: "/bg-fallback/healing.webp",
  angst: "/bg-fallback/angst.webp",
  uplift: "/bg-fallback/uplift.webp",
  suspense: "/bg-fallback/suspense.webp",
  horror: "/bg-fallback/horror.webp",
  fantasy: "/bg-fallback/fantasy.webp",
};

export function getMinigameTheme(gameType: string): MinigameThemeMeta {
  return MINIGAME_THEMES[gameType] ?? DEFAULT_MINIGAME_THEME;
}

/** 根据当前剧情实时背景、分支语境与题材，为全屏小游戏匹配最有代入感的实景背景图 */
export function resolveMinigameBackground(opts: {
  backgroundUrl?: string | null;
  genre?: string | null;
  gameType: string;
  contextHint?: string | null;
}): string {
  const direct = (opts.backgroundUrl ?? "").trim();
  if (direct && !direct.startsWith("placeholder://")) {
    return direct;
  }

  const hint = (opts.contextHint ?? "").trim();
  if (hint) {
    for (const [pattern, url] of CONTEXT_SCENE_RULES) {
      if (pattern.test(hint)) {
        return url;
      }
    }
  }

  const genreKey = (opts.genre ?? "").trim().toLowerCase();
  if (genreKey && GENRE_MAIN_SCENES[genreKey]) {
    return GENRE_MAIN_SCENES[genreKey];
  }

  return getMinigameTheme(opts.gameType).defaultScene;
}
