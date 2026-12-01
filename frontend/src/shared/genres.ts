// v2 题材规范单源模块：优先消费后端 /api/v2/genres 并在模块级缓存；网络异常时回退与后端一致的 8 套基准定义。

import { useEffect, useState } from "react";
import { v2Api } from "./api";
import type { GenreOption } from "./types";

export const FALLBACK_GENRES: GenreOption[] = [
  { genre_id: "realistic", label: "现实·克制", tone_hint: "克制、真实", description: "克制白描、真实数字与职场/生活质感，用细节推动选择" },
  { genre_id: "romance", label: "言情·温情", tone_hint: "温情、心动、细腻", description: "言情细腻推拉、心动细节与对白潜台词，情感按台阶升温" },
  { genre_id: "healing", label: "治愈·释然", tone_hint: "温暖、释然", description: "温情治愈慢镜头、小事件大温度，人与人的真实靠近与释然" },
  { genre_id: "angst", label: "虐心·纠结", tone_hint: "压抑、纠结", description: "克制钝痛与真实两难，没有纯坏人，每个选择都有重量" },
  { genre_id: "uplift", label: "爽文·逆袭", tone_hint: "痛快、逆风翻盘", description: "先抑后扬、有现实逻辑的痛快反击与逆风翻盘" },
  { genre_id: "suspense", label: "悬疑·推理", tone_hint: "悬疑、烧脑、步步紧逼", description: "公平线索、信息控制与步步紧逼的反转钩子" },
  { genre_id: "horror", label: "恐怖·惊悚", tone_hint: "恐怖、惊悚、细思极恐", description: "日常中渗入异常、感官惊悚与留白恐惧，细思极恐" },
  { genre_id: "fantasy", label: "奇幻·科幻", tone_hint: "奇幻、想象力、超现实", description: "规则先行、代价驱动的奇幻/科幻/冒险求生体验" },
];

let cachedGenres: GenreOption[] | null = null;
let inflightGenres: Promise<GenreOption[]> | null = null;

export async function loadGenres(): Promise<GenreOption[]> {
  if (cachedGenres) return cachedGenres;
  if (inflightGenres) return inflightGenres;

  inflightGenres = v2Api
    .listGenres()
    .then((res) => {
      if (Array.isArray(res?.genres) && res.genres.length > 0) {
        cachedGenres = res.genres;
        return cachedGenres;
      }
      return FALLBACK_GENRES;
    })
    .catch(() => FALLBACK_GENRES)
    .finally(() => {
      inflightGenres = null;
    });

  return inflightGenres;
}

export function getGenreLabel(genres: GenreOption[], genreId?: string | null): string {
  const key = (genreId ?? "").trim();
  if (!key) return genres[0]?.label ?? FALLBACK_GENRES[0].label;
  const hit = genres.find((g) => g.genre_id === key) ?? FALLBACK_GENRES.find((g) => g.genre_id === key);
  return hit?.label ?? key;
}

export function resetGenresCacheForTest(): void {
  cachedGenres = null;
  inflightGenres = null;
}

export function useV2Genres() {
  const [genres, setGenres] = useState<GenreOption[]>(() => cachedGenres ?? FALLBACK_GENRES);

  useEffect(() => {
    let cancelled = false;
    void loadGenres().then((loaded) => {
      if (!cancelled) setGenres(loaded);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return {
    genres,
    labelOf: (genreId?: string | null) => getGenreLabel(genres, genreId),
  };
}
