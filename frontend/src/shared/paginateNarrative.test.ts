import { describe, expect, it } from "vitest";
import { paginateNarrative, splitNarrativeParagraphs } from "./paginateNarrative";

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
