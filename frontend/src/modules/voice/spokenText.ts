import type { Ledger, SpeechSegment } from "../../shared/types";
import {
  DEFAULT_NARRATOR_VOICE_ID,
  type CharacterVoicePersona,
  type VoiceSpeakOptions,
} from "./voice.types";

const STAGE_CUE_RE = /【([^】]*)】/g;
const LEADING_PUNCT_RE = /^[\s，,、:：;；。]+/;
const HAS_SPEECH_CHARS_RE = /[\w\u4e00-\u9fff]/;

const ZH_DIGITS = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"] as const;
const DOORPLATE_MEASURE_UNIT_LOOKAHEAD =
  "(?!(?:元|块|毛|角|分|万|千|百|亿|米|厘米|毫米|公里|千米|里|尺|寸|斤|两|公斤|克|千克|吨|" +
  "岁|年|月|日|天|周|小时|分钟|秒|个|名|位|人|只|条|件|次|遍|回|页|字|句|段|章|本|张|份|套|" +
  "辆|架|艘|棵|朵|颗|粒|滴|杯|碗|瓶|盒|箱|袋|包|倍|成|折|度|%|％))";
const DOORPLATE_EXPLICIT_PREFIX_RE = new RegExp(
  "((?:门牌号|门牌|房号|房间号|室号|病房号|宿舍号|寝室号|包间号|门号|床号|柜号|工位号|座位号|车厢号|" +
    "房间|病房|宿舍|寝室|包间|套房|客房|会议室|办公室|诊室|实验室|教室|公寓)" +
    "(?:\\s*(?:是|为|叫|写着|印着|贴着|刻着))?[\\s:：#\\-“\"「『【（(]*)" +
    "(\\d{2,5})(?![\\d.])" +
    DOORPLATE_MEASURE_UNIT_LOOKAHEAD,
  "g",
);
const DOORPLATE_BUILDING_PREFIX_RE = new RegExp(
  "((?:单元|栋|幢|座|楼|层)[\\s:：#\\-“\"「『【（(]*)" +
    "(\\d{3,5})(?![\\d.])" +
    DOORPLATE_MEASURE_UNIT_LOOKAHEAD,
  "g",
);
const DOORPLATE_SUFFIX_RE =
  /(?<![\d.])(0\d|\d{3,5})(?=(?:室|号房|号室|房间|号门牌|号门|门牌|病房|宿舍|寝室|包间|客房|公寓|门口|门前|门外|门内|门里|门后|的门|那扇门|这扇门|房门|房(?!子)))/g;
const DOORPLATE_HAO_SUFFIX_RE = /(?<![\d.年月])(\d{3,5})(?=号(?!码))/g;
const DOORPLATE_STANDALONE_X0X_RE = new RegExp(
  "(?<![\\d.])([1-9]0[1-9])(?![\\d.])" + DOORPLATE_MEASURE_UNIT_LOOKAHEAD,
  "g",
);
const DOORPLATE_NON_ROOM_CTX_RE =
  /(?:第|约|大概|大约|超过|不到|将近|一共|总共|共|满|差|赚了|花了|欠了|赔了|付了|借了|存了|给了|收了|重|长|宽|高|深|距|离|海拔|公元|前|负|±|\+|￥|¥|\$|年|月)$/;

function digitsToZh(digits: string): string {
  return digits.replace(/\d/g, (d) => ZH_DIGITS[Number(d)] ?? d);
}

/** 将朗读文本中的门牌号/房间号（如 702）归一化为逐位中文读法（七零二），不改动屏幕原始展示。 */
export function normalizeSpokenDoorplateNumbers(text: string): string {
  const src = String(text || "");
  if (!src || !/\d/.test(src)) return src;

  let out = src.replace(DOORPLATE_EXPLICIT_PREFIX_RE, (_m, prefix: string, digits: string) => {
    return `${prefix}${digitsToZh(digits)}`;
  });
  out = out.replace(DOORPLATE_BUILDING_PREFIX_RE, (_m, prefix: string, digits: string) => {
    return `${prefix}${digitsToZh(digits)}`;
  });
  out = out.replace(DOORPLATE_SUFFIX_RE, (_m, digits: string) => digitsToZh(digits));
  out = out.replace(DOORPLATE_HAO_SUFFIX_RE, (_m, digits: string) => digitsToZh(digits));
  out = out.replace(DOORPLATE_STANDALONE_X0X_RE, (full: string, digits: string, offset: number) => {
    const prefixCompact = out.slice(0, offset).replace(/\s+/g, "").slice(-6);
    if (prefixCompact && DOORPLATE_NON_ROOM_CTX_RE.test(prefixCompact)) {
      return full;
    }
    return digitsToZh(digits);
  });
  return out;
}

const FEMALE_HINT_RE =
  /(?:女|female|woman|girl|她|奶奶|外婆|姥姥|阿婆|老妇|老太太|婆婆|大妈|大娘|阿姨|母亲|妈妈|姐姐|妹妹|表姐|表妹|学姐|学妹|师姐|师妹|女士|女孩|少女|姑娘|小姐|嫂子|姑姑|闺女|闺蜜|女友|前女友|老婆|妻子|媳妇|太太)/i;
const MALE_HINT_RE =
  /(?:男|male|man|boy|他|爷爷|外公|姥爷|阿公|老汉|老头|老翁|大爷|大叔|叔叔|大伯|伯伯|舅舅|父亲|爸爸|哥哥|弟弟|表哥|表弟|学长|学弟|师兄|师弟|先生|绅士|男孩|少年|小伙|男友|前男友|老公|丈夫|胡须|胡子)/i;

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
 * 剥离台词中的所有【动作/神态】舞台提示与前导连接符号，并将门牌号转为逐位中文读法，仅留实际朗读文本供 TTS 合成。
 */
export function extractSpokenDialogueText(rawText: string): string {
  const withoutCues = String(rawText || "").replace(STAGE_CUE_RE, " ");
  const collapsed = withoutCues.replace(/\s+/g, " ").trim();
  const stripped = collapsed.replace(LEADING_PUNCT_RE, "").trim();
  if (!stripped || !HAS_SPEECH_CHARS_RE.test(stripped)) {
    return "";
  }
  return normalizeSpokenDoorplateNumbers(stripped);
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
  const segCid = (seg.character_id || "").trim();
  if (segCid === "__unknown__" || seg.speaker_name === "???") {
    return { isProtag: false, matchedPerson: undefined, matchedProfile: undefined };
  }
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
  const authoritativeCandidates = [
    matchedPerson?.gender,
    matchedProfile?.appearance?.gender,
    isProtag ? ledger?.anchor?.gender : "",
  ];
  for (const cand of authoritativeCandidates) {
    const classified = classifyGender(cand);
    if (classified !== "neutral") {
      return `auto:${classified}`;
    }
  }
  if (seg.speaker_gender === "female" || seg.speaker_gender === "male") {
    return `auto:${seg.speaker_gender}`;
  }
  const segCid = (seg.character_id || "").trim();
  if (segCid.startsWith("pronoun:她")) {
    return "auto:female";
  }
  if (segCid.startsWith("pronoun:他")) {
    return "auto:male";
  }
  const candidates = [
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
    (seg.speaker_gender === "female" ? "女" : seg.speaker_gender === "male" ? "男" : "") ||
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

/** 统一解析单句对白的目标音色 ID：角色档案音色 > 账本人物音色 > 台词音色 > 性别自动分配。 */
export function resolveSegmentVoiceId(
  seg: SpeechSegment,
  ledger?: Ledger | null,
): string {
  const segCid = (seg.character_id || "").trim();
  const segVoice = (seg.voice_id ?? "").trim();
  if (segCid === "__unknown__" || seg.speaker_name === "???") {
    if (segVoice && segVoice !== DEFAULT_NARRATOR_VOICE_ID) {
      return segVoice;
    }
    return resolveAutoGenderVoiceId(seg, ledger);
  }
  const profile = seg.character_id
    ? ledger?.characterProfiles?.find((item) => item.characterId === seg.character_id)
    : undefined;
  const profileVoice = (
    (profile as unknown as { voiceId?: string } | undefined)?.voiceId ?? ""
  ).trim();
  if (profileVoice && profileVoice !== DEFAULT_NARRATOR_VOICE_ID) {
    return profileVoice;
  }
  const person = seg.character_id
    ? ledger?.persons?.find((item) => item.person_id === seg.character_id)
    : undefined;
  const personVoice = (person?.voice_id ?? "").trim();
  if (personVoice && personVoice !== DEFAULT_NARRATOR_VOICE_ID) {
    return personVoice;
  }
  if (segVoice && segVoice !== DEFAULT_NARRATOR_VOICE_ID) {
    return segVoice;
  }
  return resolveAutoGenderVoiceId(seg, ledger);
}

export interface DialogueSpeakTask {
  spokenSegment: SpeechSegment;
  chosenVoice: string;
  speakOptions?: VoiceSpeakOptions;
}

/** 统一构建对白朗读/预热任务，直接按人物性别与年龄直选对应音色，不再叠加动作提示词。 */
export function buildDialogueSpeakTask(
  targetSeg: SpeechSegment,
  ledger?: Ledger | null,
): DialogueSpeakTask | null {
  const spoken = extractSpokenDialogueText(targetSeg.text);
  if (!spoken) return null;
  const chosenVoice = resolveSegmentVoiceId(targetSeg, ledger);
  const spokenSegment: SpeechSegment = { ...targetSeg, text: spoken };
  const persona = buildCharacterVoicePersona(targetSeg, ledger);
  const { isProtag, matchedPerson, matchedProfile } = findMatchedCharacter(targetSeg, ledger);
  const authGender = [
    matchedPerson?.gender,
    matchedProfile?.appearance?.gender,
    isProtag ? ledger?.anchor?.gender : "",
  ]
    .map((g) => classifyGender(g))
    .find((g): g is "female" | "male" => g === "female" || g === "male");
  const explicitGender =
    authGender ??
    (chosenVoice === "auto:female"
      ? "female"
      : chosenVoice === "auto:male"
        ? "male"
        : targetSeg.speaker_gender === "female" || targetSeg.speaker_gender === "male"
          ? targetSeg.speaker_gender
          : undefined);
  const explicitAge = (
    matchedPerson?.age ||
    matchedProfile?.appearance?.age_range ||
    (isProtag ? ledger?.anchor?.age : "") ||
    targetSeg.speaker_age ||
    ""
  ).trim();
  const speakOptions: VoiceSpeakOptions | undefined =
    persona || explicitGender || explicitAge
      ? {
          ...(persona ? { persona } : {}),
          ...(explicitGender ? { gender: explicitGender } : {}),
          ...(explicitAge ? { age: explicitAge } : {}),
        }
      : undefined;
  return { spokenSegment, chosenVoice, speakOptions };
}
