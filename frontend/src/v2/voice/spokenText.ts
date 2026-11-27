import type { Ledger, SpeechSegment } from "../types";
import type { CharacterVoicePersona } from "./voice.types";

const STAGE_CUE_RE = /【([^】]*)】/g;
const LEADING_PUNCT_RE = /^[\s，,、:：;；。]+/;
const HAS_SPEECH_CHARS_RE = /[\w\u4e00-\u9fff]/;

const FEMALE_HINT_RE =
  /(?:女|female|woman|girl|她|奶奶|外婆|姥姥|阿姨|姐姐|妹妹|母亲|妈妈|学姐|女士|女孩|少女|闺蜜|女友|太太|大妈|婆婆|老太太)/i;
const MALE_HINT_RE =
  /(?:男|male|man|boy|他|爷爷|外公|姥爷|大爷|大叔|叔叔|哥哥|弟弟|父亲|爸爸|学长|先生|男孩|少年|男友|老头|老翁|伯伯|舅舅|胡须|胡子)/i;

/** 提取台词中的【动作/神态】提示文本，供云端 TTS 注入表演提示词。 */
export function extractStageCueText(rawText: string): string {
  const cues: string[] = [];
  const seen = new Set<string>();
  const source = String(rawText || "");
  for (const match of source.matchAll(STAGE_CUE_RE)) {
    const cleaned = (match[1] || "").replace(/\s+/g, " ").trim();
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      cues.push(cleaned);
    }
  }
  return cues.join("、");
}

/**
 * 剥离台词中的所有【动作/神态】舞台提示与前导连接符号，仅留人物实际说出的话语供 TTS 合成。
 */
export function extractSpokenDialogueText(rawText: string): string {
  const withoutCues = String(rawText || "").replace(STAGE_CUE_RE, " ");
  const collapsed = withoutCues.replace(/\s+/g, " ").trim();
  const stripped = collapsed.replace(LEADING_PUNCT_RE, "").trim();
  if (!stripped || !HAS_SPEECH_CHARS_RE.test(stripped)) {
    return "";
  }
  return stripped;
}

/** 仅语言描写（dialogue）才触发 Galgame 台词语音朗读。 */
export function isDialogueSegment(seg: SpeechSegment | undefined | null): boolean {
  if (!seg) return false;
  if (seg.beat_type !== undefined && seg.beat_type !== null) {
    return seg.beat_type === "dialogue";
  }
  return seg.speaker_type === "character";
}

function classifyGender(rawGender?: string | null): "female" | "male" | "neutral" {
  const text = (rawGender || "").trim();
  if (!text) return "neutral";
  const lower = text.toLowerCase();
  if (lower === "f" || FEMALE_HINT_RE.test(text)) {
    return lower === "m" ? "male" : "female";
  }
  if (lower === "m" || MALE_HINT_RE.test(text)) {
    return "male";
  }
  return "neutral";
}

function findMatchedCharacter(seg: SpeechSegment, ledger?: Ledger | null) {
  const persons = ledger?.persons ?? [];
  const profiles = ledger?.characterProfiles ?? [];
  const isProtag =
    seg.speaker_name === "你" ||
    persons.some((p) => {
      if (seg.character_id && p.person_id !== seg.character_id) return false;
      const role = (p.role || "").trim().toLowerCase();
      return role === "protagonist" || role === "主角";
    });

  const matchedPerson =
    (seg.character_id
      ? persons.find((p) => p.person_id === seg.character_id)
      : undefined) ??
    (isProtag
      ? persons.find((p) => {
          const role = (p.role || "").trim().toLowerCase();
          return role === "protagonist" || role === "主角";
        })
      : undefined) ??
    (seg.speaker_name
      ? persons.find((p) => p.name === seg.speaker_name)
      : undefined);

  const matchedProfile =
    (seg.character_id
      ? profiles.find((p) => p.characterId === seg.character_id)
      : undefined) ??
    (matchedPerson?.person_id
      ? profiles.find((p) => p.characterId === matchedPerson.person_id)
      : undefined) ??
    (seg.speaker_name
      ? profiles.find((p) => p.name === seg.speaker_name)
      : undefined);

  return { isProtag, matchedPerson, matchedProfile };
}

/** 为未手工选择音色的角色按性别生成确定性自动音色标记（`auto:female` / `auto:male` / `auto:neutral`）。 */
export function resolveAutoGenderVoiceId(
  seg: SpeechSegment,
  ledger?: Ledger | null,
): string {
  const { isProtag, matchedPerson, matchedProfile } = findMatchedCharacter(seg, ledger);
  const candidates = [
    matchedPerson?.gender,
    matchedProfile?.appearance?.gender,
    isProtag ? ledger?.anchor?.gender : "",
    matchedPerson?.identity,
    matchedPerson?.identity_hint,
    matchedProfile?.identityHint,
    matchedPerson?.name,
    seg.speaker_name,
    matchedPerson?.background,
    matchedPerson?.user_description,
    matchedProfile?.userDescription,
    ...(matchedProfile?.appearance?.distinctive_features ?? []),
  ];

  for (const cand of candidates) {
    const classified = classifyGender(cand);
    if (classified !== "neutral") {
      return `auto:${classified}`;
    }
  }
  return "auto:neutral";
}

/** 从因果账本汇总当前说话人物的简洁人设，供云端 Breeze 挑选匹配声线并生成演绎提示词。 */
export function buildCharacterVoicePersona(
  seg: SpeechSegment,
  ledger?: Ledger | null,
): CharacterVoicePersona | null {
  const { isProtag, matchedPerson, matchedProfile } = findMatchedCharacter(seg, ledger);

  const name = (
    matchedPerson?.name ||
    matchedProfile?.name ||
    (isProtag ? ledger?.anchor?.protagonist_name : "") ||
    (seg.speaker_name && seg.speaker_name !== "你" ? seg.speaker_name : "") ||
    ""
  ).trim();

  const role = (matchedPerson?.role || matchedProfile?.role || (isProtag ? "protagonist" : "")).trim();
  const gender = (
    matchedPerson?.gender ||
    matchedProfile?.appearance?.gender ||
    (isProtag ? ledger?.anchor?.gender : "") ||
    ""
  ).trim();
  const age = (
    matchedPerson?.age ||
    matchedProfile?.appearance?.age_range ||
    (isProtag ? ledger?.anchor?.age : "") ||
    ""
  ).trim();
  const identity = (
    matchedPerson?.identity ||
    matchedPerson?.identity_hint ||
    matchedProfile?.identityHint ||
    (isProtag ? ledger?.anchor?.identity : "") ||
    ""
  ).trim();
  const background = (
    matchedPerson?.background ||
    (isProtag ? ledger?.anchor?.background : "") ||
    ""
  ).trim();
  const traits = Array.from(
    new Set([...(matchedPerson?.traits ?? []), ...(matchedProfile?.traits ?? [])].map((x) => x.trim()).filter(Boolean)),
  );
  const temperament = Array.from(
    new Set((matchedProfile?.appearance?.temperament ?? []).map((x) => x.trim()).filter(Boolean)),
  );
  const features = Array.from(
    new Set(
      [
        ...(matchedProfile?.appearance?.distinctive_features ?? []),
        matchedProfile?.appearance?.hairstyle ?? "",
        matchedProfile?.appearance?.body_type ?? "",
        ...(matchedPerson?.observed_behaviors ?? []),
      ]
        .map((x) => x.trim())
        .filter(Boolean),
    ),
  );
  const relationships = Array.from(
    new Set(
      [
        ...Object.values(matchedPerson?.relationships ?? {}),
        ...Object.values(matchedProfile?.relationships ?? {}),
      ]
        .map((x) => String(x).trim())
        .filter(Boolean),
    ),
  );
  const userDescription = (
    matchedPerson?.user_description ||
    matchedProfile?.userDescription ||
    ""
  ).trim();

  const out: CharacterVoicePersona = {};
  if (name) out.name = name;
  if (role) out.role = role;
  if (gender) out.gender = gender;
  if (age) out.age = age;
  if (identity) out.identity = identity;
  if (background) out.background = background;
  if (traits.length > 0) out.traits = traits;
  if (temperament.length > 0) out.temperament = temperament;
  if (features.length > 0) out.features = features;
  if (relationships.length > 0) out.relationships = relationships;
  if (userDescription) out.user_description = userDescription;

  return Object.keys(out).length > 0 ? out : null;
}
