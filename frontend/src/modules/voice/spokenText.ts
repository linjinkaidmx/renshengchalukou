import type { Ledger, SpeechSegment, StoryRun } from "../../shared/types";
import {
  DEFAULT_NARRATOR_VOICE_ID,
  type CharacterVoicePersona,
  type VoiceSpeakOptions,
  type VoiceProvider,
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

/** 播放端只使用当前节点祖先链上的姓名，绑定按整局人物编号查找。 */
export type VoiceLedger = Ledger & { voicePath?: string; voiceAssignments?: StoryRun["voice_assignments"] };

export function voiceLedgerForPath(
  ledger: Ledger | null | undefined,
  path = "root",
  assignments?: StoryRun["voice_assignments"],
): VoiceLedger | null {
  return ledger ? { ...ledger, voicePath: path, voiceAssignments: assignments } : null;
}

function visibleOnPath(scope: string, scopes: string[] | undefined, path: string) {
  return (scopes?.length ? scopes : [scope || "shared"]).some((s) =>
    s === "shared" || s === path || path.startsWith(s + "/"),
  );
}

function isProtagonist(role?: string) {
  return role?.toLowerCase() === "protagonist" || role === "主角";
}

function findMatchedCharacter(seg: SpeechSegment, ledger?: VoiceLedger | null) {
  const persons = ledger?.persons ?? [];
  const profiles = ledger?.characterProfiles ?? [];
  const rawId = seg.character_id?.trim();
  const protagonistAlias = rawId === "__protagonist__" || rawId === "pronoun:你" || rawId === "pronoun:我";
  if (rawId === "__unknown__" || (rawId?.startsWith("pronoun:") && !protagonistAlias)) return null;
  let id = protagonistAlias || rawId?.startsWith("speaker:") ? undefined : rawId;
  if (!id) {
    const name = protagonistAlias ? "你" : seg.speaker_name?.trim();
    if (!name || name === "???" || name === "？？？") return null;
    const matches = new Set<string>();
    const path = ledger?.voicePath ?? "root";
    for (const p of persons) {
      if (!visibleOnPath(p.path_scope, p.path_scopes, path)) continue;
      if (p.name === name || p.aliases?.includes(name) || (name === "你" && isProtagonist(p.role))) {
        matches.add(p.person_id);
      }
    }
    for (const p of profiles) {
      if (!visibleOnPath(p.pathScope, p.pathScopes, path)) continue;
      if (p.name === name || (name === "你" && isProtagonist(p.role))) matches.add(p.characterId);
    }
    if (matches.size !== 1) return null;
    [id] = matches;
  }
  const matchedPerson = persons.find((p) => p.person_id === id);
  const matchedProfile = profiles.find((p) => p.characterId === id);
  return { id, matchedPerson, matchedProfile, isProtag: isProtagonist(matchedPerson?.role ?? matchedProfile?.role) };
}

export function characterLabel(seg: SpeechSegment, ledger?: VoiceLedger | null): string {
  const match = findMatchedCharacter(seg, ledger);
  if (match?.isProtag) return "你";
  if (seg.character_id === "__unknown__") return "???";
  return match?.matchedPerson?.name || match?.matchedProfile?.name || seg.speaker_name?.trim() || "???";
}

/** 角色档案为 TTS 提供性别、年龄及人物信息。 */
function buildCharacterVoicePersona(
  seg: SpeechSegment,
  { isProtag, matchedPerson, matchedProfile }: NonNullable<ReturnType<typeof findMatchedCharacter>>,
  ledger?: Ledger | null,
): CharacterVoicePersona | null {
  const name = (
    matchedPerson?.name ||
    matchedProfile?.name ||
    (isProtag ? ledger?.anchor?.protagonist_name : "") ||
    (seg.speaker_name && seg.speaker_name !== "你" ? seg.speaker_name : "") ||
    ""
  ).trim();

  const role = (matchedPerson?.role || matchedProfile?.role || (isProtag ? "protagonist" : "")).trim();
  const gender = [
    matchedPerson?.gender, matchedPerson?.appearance?.gender, matchedProfile?.appearance?.gender,
    isProtag ? ledger?.anchor?.gender : "", seg.speaker_gender === "female" ? "女" : seg.speaker_gender === "male" ? "男" : "",
  ].find((g) => classifyGender(g) !== "neutral");
  const age = [matchedPerson?.age, matchedPerson?.appearance?.age_range, matchedProfile?.appearance?.age_range,
    isProtag ? ledger?.anchor?.age : ""]
    .map((a) => a?.trim()).find((a) => a && !/^(未知|不详|不指定|未设定|未指定|unknown)$/i.test(a));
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

export interface DialogueSpeakTask {
  spokenSegment: SpeechSegment;
  chosenVoice: string;
  speakOptions?: VoiceSpeakOptions;
}

/** 身份不唯一或没有已绑定的音色时，保留字幕并跳过这一句。 */
export function buildDialogueSpeakTask(
  seg: SpeechSegment,
  ledger?: VoiceLedger | null,
): DialogueSpeakTask | null {
  const spoken = extractSpokenDialogueText(seg.text).replace(/[。，,；;：:、]+$/u, "").trim();
  if (!spoken || !isDialogueSegment(seg)) return null;
  const match = findMatchedCharacter(seg, ledger);
  if (!match) return null;
  const { id, matchedPerson, matchedProfile } = match;
  const bindings = ledger?.voiceAssignments;
  if (!matchedPerson && !matchedProfile && !Object.hasOwn(bindings ?? {}, id)) return null;
  const voice = bindings && Object.hasOwn(bindings, id)
    ? bindings[id]
    : matchedPerson?.voice_id ?? matchedProfile?.voiceId ?? (seg.character_id === id ? seg.voice_id : null);
  const chosenVoice = voice?.trim();
  if (!chosenVoice || chosenVoice === DEFAULT_NARRATOR_VOICE_ID || chosenVoice.startsWith("auto:")) return null;

  const persona = buildCharacterVoicePersona(seg, match, ledger);
  const gender = [persona?.gender, persona?.identity, persona?.name]
    .map(classifyGender).find((g) => g !== "neutral");
  const age = persona?.age || seg.speaker_age;
  const spokenSegment = { ...seg, text: spoken, character_id: id, speaker_type: "character" as const, voice_id: chosenVoice };
  return {
    spokenSegment, chosenVoice,
    speakOptions: { ...(persona && { persona }), ...(gender && { gender }), ...(age && { age }) },
  };
}

export async function speakDialogue(
  provider: VoiceProvider,
  task: DialogueSpeakTask,
  isCurrent: () => boolean,
): Promise<void> {
  const { spokenSegment, chosenVoice, speakOptions } = task;
  try {
    await provider.speak(spokenSegment, chosenVoice, speakOptions);
  } catch (error) {
    if (!isCurrent() || (error instanceof Error && (
      error.name === "AbortError" || error.name === "NotAllowedError" ||
      /not allowed|user didn't interact/i.test(error.message)
    ))) throw error;
    // 两次都先查原声缓存。流式失败后的这一次取完整音频。
    await provider.speak(spokenSegment, chosenVoice, { ...speakOptions, buffered: true });
  }
}
