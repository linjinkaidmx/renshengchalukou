import { describe, expect, it } from "vitest";
import { compressToUTF16 } from "lz-string";
import { DEFAULT_INTENT_ANSWERS } from "../features/intent/intent.types";
import { normalizeIntent } from "../features/intent/intent.normalizer";
import { DemoAdapter } from "./DemoAdapter";

async function readyRun(adapter: DemoAdapter, intent: ReturnType<typeof normalizeIntent>) {
  const run = await adapter.createRun(intent);
  const openings = await adapter.searchOpenings(intent);
  expect(openings.length).toBeGreaterThan(0);
  await adapter.setOpeningCandidates(run.run_id, openings);
  const confirmed = await adapter.confirmOpening(run.run_id, openings[0].opening_id);
  return { runId: run.run_id, confirmed, adapter };
}

describe("DemoAdapter branch graph", () => {
  it("keeps unselected branches in the graph while advancing the active path", async () => {
    const adapter = new DemoAdapter();
    const intent = normalizeIntent({ ...DEFAULT_INTENT_ANSWERS, topicTags: ["career_change"], primaryGenre: "growth", durationTier: "standard" });
    const { runId } = await readyRun(adapter, intent);
    const root = await adapter.getNode(runId, (await adapter.getRun(runId))!.current_node_id!);
    expect(root.choices).toHaveLength(3);
    await adapter.choose(runId, root.node_id, root.choices[0].id);
    const tree = await adapter.getBranchTree(runId);
    const run = await adapter.getRun(runId);
    const playthrough = tree.playthroughs[0];
    const rootRecord = tree.nodes[tree.root_node_id];
    expect(rootRecord.source_ref.source_type).toBe("synthetic_test");
    expect(rootRecord.consistency).toBeDefined();
    expect(rootRecord.state_before).not.toBeNull();
    expect(rootRecord.state_after).not.toBeNull();
    expect(Object.values(tree.nodes).every((node) =>
      Boolean(node.source_ref?.source_id) && node.consistency &&
      node.state_before !== null && node.state_after !== null
    )).toBe(true);
    expect(Object.keys(tree.nodes).length).toBeGreaterThan(playthrough.path.length);
    expect(tree.edges.length).toBeGreaterThan(root.choices.length);
    const unselectedTargets = root.choices.slice(1).map((choice) => choice.next_node_ids_by_tier.standard);
    expect(unselectedTargets.every((target) => Boolean(tree.nodes[target]))).toBe(true);
    expect(Object.keys(tree.nodes).length).toBeLessThan(100);
    expect(playthrough.path).toHaveLength(2);
    expect(run?.current_node_id).toBe(playthrough.path.at(-1));
  });
  it("completes a quick run in three decisions and traces path sources", async () => {
    const adapter = new DemoAdapter();
    const intent = normalizeIntent({ ...DEFAULT_INTENT_ANSWERS, topicTags: ["career_change"], primaryGenre: "growth", durationTier: "quick" });
    const { runId } = await readyRun(adapter, intent);
    for (let i = 0; i < 3; i++) {
      const run = await adapter.getRun(runId);
      const node = await adapter.getNode(runId, run!.current_node_id!);
      expect(node.choices.length).toBeGreaterThanOrEqual(2);
      await adapter.choose(runId, node.node_id, node.choices[i % node.choices.length].id);
    }
    const run = await adapter.getRun(runId);
    expect(run?.status).toBe("completed");
    const report = await adapter.getPlaythroughReport(runId, run!.active_playthrough_id!);
    expect(report.decisions).toHaveLength(3);
    expect(report.ending_node?.status).toBe("ending");
    expect(report.sources).toHaveLength(4);
    expect(report.sources.every((source) => source.source_type === "synthetic_test" && source.url === null)).toBe(true);
  });
  it("supports an eight-decision deep route and preserves previous playthroughs", async () => {
    const adapter = new DemoAdapter();
    const intent = normalizeIntent({ ...DEFAULT_INTENT_ANSWERS, topicTags: ["life_decision"], primaryGenre: "growth", durationTier: "deep" });
    const { runId } = await readyRun(adapter, intent);
    for (let i = 0; i < 8; i++) {
      const run = await adapter.getRun(runId);
      const node = await adapter.getNode(runId, run!.current_node_id!);
      await adapter.choose(runId, node.node_id, node.choices[0].id);
    }
    const finished = await adapter.getRun(runId);
    const firstPlaythroughId = finished!.active_playthrough_id!;
    expect(finished?.status).toBe("completed");
    expect(Object.keys(finished!.branch_tree!.nodes).length).toBeLessThan(100);
    expect(compressToUTF16(JSON.stringify(finished)).length).toBeLessThan(100_000);
    await adapter.startReplay(runId);
    const replayed = await adapter.getRun(runId);
    expect(replayed?.status).toBe("running");
    expect(replayed?.branch_tree?.playthroughs).toHaveLength(2);
    expect(replayed?.active_playthrough_id).not.toBe(firstPlaythroughId);
    expect(replayed?.branch_tree?.playthroughs[0].path.length).toBe(9);
    expect(replayed?.branch_tree?.playthroughs[1].path).toHaveLength(1);
  });
  it("enforces hard event exclusions and required tags when finding a route", async () => {
    const adapter = new DemoAdapter();
    const validIntent = normalizeIntent({ ...DEFAULT_INTENT_ANSWERS, topicTags: ["career_change"], primaryGenre: "growth", requiredEventTags: ["career_failure"], excludedEventTags: ["debt"] });
    const openings = await adapter.searchOpenings(validIntent);
    expect(openings.length).toBeGreaterThan(0);
    const impossible = normalizeIntent({ ...DEFAULT_INTENT_ANSWERS, topicTags: ["career_change"], primaryGenre: "growth", excludedEventTags: ["job_offer"] });
    expect(await adapter.searchOpenings(impossible)).toHaveLength(0);
  });
});
