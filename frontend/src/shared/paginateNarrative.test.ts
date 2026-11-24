import { describe, expect, it } from "vitest";
import { formatReadingParagraphs, paginateNarrative, splitNarrativeParagraphs } from "./paginateNarrative";

describe("paginateNarrative", () => {
  it("优先沿用服务端下发的 pages（>=2 页）", () => {
    const pages = paginateNarrative("合并正文", ["第一页内容", "第二页内容", "第三页内容"]);
    expect(pages).toEqual(["第一页内容", "第二页内容", "第三页内容"]);
  });

  it("支持按 ---PAGE--- 标记拆页", () => {
    const raw = "甲段内容。\n---PAGE---\n乙段内容。\n---PAGE---\n丙段内容。";
    expect(paginateNarrative(raw)).toEqual(["甲段内容。", "乙段内容。", "丙段内容。"]);
  });

  it("当服务端仅给多段长文时按 5~6 页均衡分页", () => {
    const paras = Array.from({ length: 6 }, (_, i) =>
      `第${i + 1}段日常冲突发生在周${i + 1}晚上，你推开出租屋门翻出记账本核对这个月房租与水电，手机里还弹出两条未读催促。`,
    ).join("\n\n");
    const pages = paginateNarrative(paras);
    expect(pages.length).toBeGreaterThanOrEqual(5);
    expect(pages.length).toBeLessThanOrEqual(6);
  });

  it("单段长文本保持完整，不为了凑页数按句号切碎", () => {
    const sentences = Array.from({ length: 12 }, (_, i) =>
      `到了第${i + 1}个关键瞬间，对手把价格压低两成并催你在周五下午五点前答复，而你口袋里只剩两百块零钱。`,
    ).join("");
    expect(paginateNarrative(sentences)).toEqual([sentences]);
  });

  it("演示模式极短单句节点保持 1 页不强行切碎", () => {
    const shortDemo = "我接受了外地的工作，正式搬到新的城市。入职第一个月房租挤占预算。";
    expect(paginateNarrative(shortDemo)).toEqual([shortDemo]);
  });
  it("保留空行、单换行、长段与独立对话", () => {
    const first = "你看了眼墙上的钟。随后拿起钥匙。".repeat(18);
    const raw = first + "\r\n \r\n“等一下。”\r\n她拉住你的袖口。\r\n\r\n“明天再说。”";
    const paras = splitNarrativeParagraphs(raw);
    expect(paras).toEqual([first, "“等一下。”\n她拉住你的袖口。", "“明天再说。”"]);
    expect(paginateNarrative(raw).flatMap(splitNarrativeParagraphs)).toEqual(paras);
    expect(paginateNarrative(raw, [raw])).toEqual([raw]);
  });
});

describe("formatReadingParagraphs", () => {
  it("将电话中的完整对白与叙述分开，但保留引用词语", () => {
    const intro = "物业在电话那头听你报完，纸页翻动的声音停了半拍。";
    const speech = "「你确定是七楼？七楼整层空着，702空了半年，房主去年走了，房子还没过户。」";
    const tail = "他先说「走了」，顿了半秒才补一句「去世」，像是在挑一个更省事的词。你问七楼有没有人进出过，他说消防通道的监控坏了三个月，还没批下钱修。";
    const text = intro + speech + tail;
    expect(formatReadingParagraphs(text)).toEqual([intro, speech, tail]);
    expect(formatReadingParagraphs(text).join("")).toBe(text);
    expect(paginateNarrative(text, [text])).toEqual([text]);
  });
  it("纸条内容、时间、数字、词语和完整书面引语均留在原段", () => {
    const text = "最后一行「702，为什么只挑工作日」下面，你之前用铅笔写过一个「8:47」，现在那个「8:47」旁边多了一个点。你凑近看，那个点的位置正好在「7」和「2」中间。纸条上写着：「今晚不要开门。」你把纸条收了起来。";
    expect(formatReadingParagraphs(text)).toEqual([text]);
    expect(formatReadingParagraphs("你展开纸条。「今晚不要开门。」你把纸条收了起来。")).toEqual(["你展开纸条。「今晚不要开门。」你把纸条收了起来。"]);
  });
  it("明显的说话提示和说话归属不被拆散，普通长段保持原样", () => {
    const text = "他低声说：「别开门。」你握紧手机。";
    expect(formatReadingParagraphs(text)).toEqual(["他低声说：", "「别开门。」", "你握紧手机。"]);
    expect(formatReadingParagraphs("「别开门。」他说。你握紧手机。")).toEqual(["「别开门。」他说。", "你握紧手机。"]);
    const prose = "你看了眼墙上的钟。随后拿起钥匙。".repeat(15);
    expect(formatReadingParagraphs(prose)).toEqual([prose]);
  });
  it("保留已自然分段的对白与没有引号的间接转述", () => {
    const paras = ["你拿起手机给物业打电话。", "「你确定是七楼？」", "「确定。」", "他说来过一次，上个月中旬，之后就没动静了。"];
    expect(formatReadingParagraphs(paras.join("\n\n"))).toEqual(paras);
  });
});
