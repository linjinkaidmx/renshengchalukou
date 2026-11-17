import catalogData from "../mocks/demo-catalog.json";
import { validateIntent, validateAnswers } from "../features/intent/intent.validation";
import { normalizeIntent } from "../features/intent/intent.normalizer";
import type { IntentAnswers, StoryIntent } from "../features/intent/intent.types";
import type { BranchTree, IntentCardsResponse, OpeningCandidate, PlayableCatalog, Playthrough, PlaythroughReport, StoryNode, StoryRun } from "../features/story/story.types";
import type { StoryAdapter } from "./StoryAdapter";

type DemoData = {
  openings: OpeningCandidate[];
  duration_targets: Record<"quick" | "standard" | "deep", number>;
  nodes: Record<string, StoryNode>;
};
const CATALOG = catalogData as PlayableCatalog;
const now = () => new Date().toISOString();
const id = (prefix: string) => `${prefix}-${globalThis.crypto?.randomUUID?.() ?? Math.random().toString(36).slice(2)}`;
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

const requiredTags = (intent: StoryIntent) => [
  ...intent.required_character_tags.map((tag) => `character:${tag}`),
  ...intent.required_event_tags.map((tag) => `event:${tag}`),
];
const excludedTags = (intent: StoryIntent) => new Set([
  ...intent.excluded_character_tags.map((tag) => `character:${tag}`),
  ...intent.excluded_event_tags.map((tag) => `event:${tag}`),
]);
const nodeTags = (node: StoryNode) => new Set([
  ...node.topic_tags.map((tag) => `topic:${tag}`),
  ...node.genre_tags.map((tag) => `genre:${tag}`),
  ...node.character_tags.map((tag) => `character:${tag}`),
  ...node.event_tags.map((tag) => `event:${tag}`),
]);

export class DemoAdapter implements StoryAdapter {
  readonly mode = "demo" as const;
  private runs = new Map<string, StoryRun>();
  private data: DemoData | null = null;
  private dataPromise: Promise<DemoData> | null = null;

  private async ensureData() {
    if (!this.dataPromise) {
      this.dataPromise = import("../mocks/demo-story.json").then((module) => module.default as DemoData);
    }
    this.data = await this.dataPromise;
    return this.data;
  }

  hydrate(runs: StoryRun[]) {
    this.runs = new Map(runs.map((run) => [run.run_id, clone(run)]));
  }

  async getCatalog(): Promise<PlayableCatalog> {
    return { ...clone(CATALOG), mode: "demo", synthetic_test: true, playable_opening_available: true,
      notice: "演示模式使用独立 synthetic_test 合成素材，不代表知乎真实帖子。" };
  }

  async getIntentCards(): Promise<IntentCardsResponse> {
    return {
      schema_version: "story-weaver.ask-cards.v1",
      mode: "demo",
      demo_only: true,
      playable_opening_available: true,
      notice: "演示模式使用 synthetic_test 合成素材，不代表知乎真实帖子。",
      cards: [
        { card_id: "topic", round: 1, type: "multiple", title: "这次想经历一个什么样的故事？", required: true, allow_skip: false, allow_custom_input: false, max_select: 2, options: [...CATALOG.topics, { id: "random", label: "完全随机" }] },
        { card_id: "duration", round: 2, type: "single", title: "这次想玩多长时间？", required: true, allow_skip: false, allow_custom_input: false, max_select: 1, options: [
          { id: "quick", label: "快速体验 · 3—4 分钟 · 2—3 次关键决策" },
          { id: "standard", label: "沉浸体验 · 10—15 分钟 · 4—5 次关键决策（默认推荐）" },
          { id: "deep", label: "深度体验 · 20—30 分钟 · 6—8 次关键决策" },
        ] },
        { card_id: "genre", round: 3, type: "multiple", title: "你想体验哪种故事类型？", required: true, allow_skip: false, allow_custom_input: false, max_select: 2, options: [...CATALOG.genres, { id: "unlimited", label: "不限类型" }] },
        {
          card_id: "restrictions", round: 4, type: "multiple", title: "故事限定人物？事件？",
          required: false, allow_skip: true, allow_custom_input: false,
          sections: [
            { id: "gender", title: "主角性别偏好", selection: "single", options: [{ id: "male", label: "男性" }, { id: "female", label: "女性" }, { id: "no_preference", label: "不限" }] },
            { id: "include_character_tags", title: "希望出现的人物 / 关系", selection: "multiple", options: CATALOG.characters },
            { id: "exclude_character_tags", title: "不希望出现的人物 / 关系", selection: "multiple", options: CATALOG.characters },
            { id: "include_event_tags", title: "希望出现的事件", selection: "multiple", options: CATALOG.events },
            { id: "exclude_event_tags", title: "不希望出现的事件", selection: "multiple", options: CATALOG.events },
          ],
        },
      ],
    };
  }

  async validateIntent(answers: IntentAnswers): Promise<StoryIntent> {
    const answerErrors = validateAnswers(answers);
    if (answerErrors.length) throw new Error(answerErrors[0]);
    const intent = normalizeIntent(answers);
    const intentErrors = validateIntent(intent);
    if (intentErrors.length) throw new Error(intentErrors[0]);
    return intent;
  }

  private violates(node: StoryNode, intent: StoryIntent) {
    const excluded = excludedTags(intent);
    return [...nodeTags(node)].some((tag) => excluded.has(tag)) ||
      (node.gender_dependency && intent.protagonist_gender_preference !== "no_preference" && node.required_gender !== intent.protagonist_gender_preference) ||
      (node.gender_dependency && intent.protagonist_gender_preference === "no_preference");
  }

  private hasValidCompletion(
    nodeId: string,
    intent: StoryIntent,
    tier: StoryIntent["duration_tier"],
    inherited = new Set<string>(),
    visited = new Set<string>(),
  ): boolean {
    if (visited.has(nodeId)) return false;
    const node = this.data?.nodes[nodeId];
    if (!node || this.violates(node, intent)) return false;
    const tags = new Set([...inherited, ...nodeTags(node)]);
    const nextVisited = new Set([...visited, nodeId]);
    if (node.status === "ending") return requiredTags(intent).every((tag) => tags.has(tag));
    return node.choices.some((choice) => {
      const nextId = (choice.next_node_ids_by_tier?.[tier] ?? choice.next_node_ids[0]);
      return Boolean(nextId) && this.hasValidCompletion(nextId, intent, tier, tags, nextVisited);
    });
  }

  private qualifyingChoiceCount(opening: OpeningCandidate, intent: StoryIntent) {
    const root = this.data?.nodes[opening.root_node_id];
    if (!root || this.violates(root, intent)) return 0;
    const inherited = nodeTags(root);
    return root.choices.filter((choice) => {
      const nextId = (choice.next_node_ids_by_tier?.[intent.duration_tier] ?? choice.next_node_ids[0]);
      return Boolean(nextId) && this.hasValidCompletion(nextId, intent, intent.duration_tier, inherited);
    }).length;
  }

  private expandTree(tree: BranchTree, rootId: string, intent: StoryIntent, data: DemoData, maxDepth: number) {
    const tier = intent.duration_tier;
    const expandedDepth = new Map<string, number>();
    const visit = (nodeId: string, remainingDepth: number) => {
      const previousDepth = expandedDepth.get(nodeId) ?? -1;
      if (previousDepth >= remainingDepth) return;
      expandedDepth.set(nodeId, remainingDepth);
      const source = data.nodes[nodeId];
      if (!source || this.violates(source, intent)) return;

      const existing = tree.nodes[nodeId];
      const node: StoryNode = existing ?? clone(source);
      if (!existing) {
        node.choices = [];
        node.state_before = null;
        node.state_after = null;
      }
      node.parent_node_id = source.parent_node_id;
      node.parent_node_ids = [...source.parent_node_ids];
      node.status = source.status;
      tree.nodes[nodeId] = node;

      if (source.status === "ending") return;
      if (remainingDepth <= 0) {
        node.status = "frontier";
        return;
      }
      node.choices = source.choices.filter((choice) => {
        const target = (choice.next_node_ids_by_tier?.[tier] ?? choice.next_node_ids[0]);
        return Boolean(target && data.nodes[target] && this.hasValidCompletion(target, intent, tier, nodeTags(source)));
      });
      for (const choice of node.choices) {
        const target = (choice.next_node_ids_by_tier?.[tier] ?? choice.next_node_ids[0]);
        if (!target) continue;
        if (!tree.edges.some((edge) => edge.from_node_id === nodeId && edge.choice_id === choice.id)) {
          tree.edges.push({ from_node_id: nodeId, choice_id: choice.id, to_node_id: target, duration_tier: tier });
        }
        visit(target, remainingDepth - 1);
      }
    };
    visit(rootId, maxDepth);
    for (const node of Object.values(tree.nodes)) {
      node.parent_node_ids = node.parent_node_ids.filter((parent) => Boolean(tree.nodes[parent]));
      node.parent_node_id = node.parent_node_id && tree.nodes[node.parent_node_id]
        ? node.parent_node_id
        : node.parent_node_ids[0] ?? null;
    }
    const pathToRoot = (nodeId: string): string[] => {
      const path: string[] = [];
      const seen = new Set<string>();
      let cursor: string | null = nodeId;
      while (cursor && !seen.has(cursor)) {
        seen.add(cursor);
        path.push(cursor);
        const parentId: string | null = tree.nodes[cursor]?.parent_node_id ?? null;
        cursor = parentId && tree.nodes[parentId] ? parentId : null;
      }
      return path.reverse();
    };
    for (const nodeId of Object.keys(tree.nodes)) {
      const path = pathToRoot(nodeId);
      tree.nodes[nodeId].state_before = this.stateForPath(tree, path.slice(0, -1), {});
      tree.nodes[nodeId].state_after = this.stateForPath(tree, path, {});
    }
  }

  async searchOpenings(intent: StoryIntent): Promise<OpeningCandidate[]> {
    const data = await this.ensureData();
    const errors = validateIntent(intent);
    if (errors.length) throw new Error(errors[0]);
    const primaryTopic = intent.entry_mode === "guided" ? intent.topic_tags[0] : null;
    return clone(data.openings
      .filter((opening) => !primaryTopic || opening.topic_tags.includes(primaryTopic))
      .filter((opening) => this.hasValidCompletion(opening.root_node_id, intent, intent.duration_tier))
      .filter((opening) => this.qualifyingChoiceCount(opening, intent) >= 2)
      .sort((a, b) => {
        const score = (item: OpeningCandidate) =>
          item.genre_tags.filter((tag) => intent.genre_tags.includes(tag)).length +
          (intent.topic_tags[1] && item.topic_tags.includes(intent.topic_tags[1]) ? 1 : 0);
        return score(b) - score(a);
      }));
  }

  async createRun(intent: StoryIntent): Promise<StoryRun> {
    const stamp = now();
    const run: StoryRun = {
      run_id: id("run"), title: "未命名岔路口", created_at: stamp, updated_at: stamp, saved_at: stamp,
      status: "intent", mode: "demo", intent: clone(intent), opening_candidates: [],
      preview_opening_id: null, selected_opening_id: null, branch_tree: null,
      current_node_id: null, active_playthrough_id: null,
    };
    this.runs.set(run.run_id, run);
    return clone(run);
  }

  async updateIntent(runId: string, intent: StoryIntent): Promise<StoryRun> {
    const run = this.mustRun(runId);
    run.intent = clone(intent);
    run.status = "intent";
    run.opening_candidates = [];
    run.preview_opening_id = null;
    run.selected_opening_id = null;
    run.branch_tree = null;
    run.current_node_id = null;
    run.active_playthrough_id = null;
    this.touch(run);
    return clone(run);
  }

  async setOpeningCandidates(runId: string, candidates: OpeningCandidate[]): Promise<StoryRun> {
    const run = this.mustRun(runId);
    run.opening_candidates = clone(candidates);
    run.preview_opening_id = candidates[0]?.opening_id ?? null;
    run.status = "opening";
    this.touch(run);
    return clone(run);
  }

  async setPreviewOpening(runId: string, openingId: string): Promise<StoryRun> {
    const run = this.mustRun(runId);
    if (!run.opening_candidates.some((item) => item.opening_id === openingId)) throw new Error("开场候选不存在。");
    run.preview_opening_id = openingId;
    this.touch(run);
    return clone(run);
  }

  async confirmOpening(runId: string, openingId: string): Promise<StoryRun> {
    const data = await this.ensureData();
    const run = this.mustRun(runId);
    const opening = run.opening_candidates.find((item) => item.opening_id === openingId);
    if (!opening) throw new Error("请先选择一个开场候选。");
    const tier = run.intent.duration_tier;
    const tree: BranchTree = {
      schema_version: "story-weaver.branch-tree.v1", root_node_id: opening.root_node_id,
      current_node_id: opening.root_node_id, nodes: {}, edges: [], playthroughs: [], active_playthrough_id: "",
      target_decisions: data.duration_targets[tier],
    };
    this.expandTree(tree, opening.root_node_id, run.intent, data, 2);
    const root = tree.nodes[opening.root_node_id];
    if (!root) throw new Error("当前预设限定下没有可玩的开场，请返回调整标签。");
    const playthrough: Playthrough = { playthrough_id: id("play"), path: [opening.root_node_id], choices: {}, status: "active", started_at: now(), completed_at: null };
    tree.playthroughs = [playthrough];
    tree.active_playthrough_id = playthrough.playthrough_id;
    run.title = opening.title;
    run.selected_opening_id = openingId;
    run.branch_tree = tree;
    run.current_node_id = opening.root_node_id;
    run.active_playthrough_id = playthrough.playthrough_id;
    run.status = "running";
    this.touch(run);
    const firstNode = await this.getNode(runId, opening.root_node_id);
    if (firstNode.choices.length < 2) throw new Error("当前预设限定下不足以形成两个可选分支，请返回调整标签。");
    return clone(run);
  }

  private stateForPath(tree: BranchTree, path: string[], choices: Record<string, string>) {
    const pathNodes = path.map((pathId) => tree.nodes[pathId]).filter(Boolean);
    const facts = pathNodes.flatMap((node) => node.protagonist_facts ?? []);
    const fragmentIds = pathNodes.map((node) => node.fragment_id);
    const ledger = pathNodes.map((node) => ({
      fragment_id: node.consistency.fragment_id ?? node.fragment_id,
      checked_against_fragment_ids: [...(node.consistency.checked_against_fragment_ids ?? [])],
      status: node.consistency.status,
      existing_fact_id: node.consistency.existing_fact_id ?? null,
      candidate_fact_id: node.consistency.candidate_fact_id ?? null,
      reason: node.consistency.reason ?? "",
      blocking: node.consistency.blocking,
    }));
    const storyBible = {
      protagonist_anchor: { narrative_person: "first_person", name: null, gender: null, age: null },
      facts: clone(facts),
      relationships: clone(facts.filter((fact) => fact.domain === "family" || fact.domain === "relationship")),
      timeline: clone(facts.map((fact) => ({ fact_id: fact.fact_id, valid_time: fact.valid_time, origin_source_fact_id: fact.origin_source_fact_id }))),
      education_history: [],
      career_history: clone(facts.filter((fact) => fact.domain === "career")),
      economic_resources: clone(facts.filter((fact) => fact.domain === "resources")),
      health_state: clone(facts.filter((fact) => fact.domain === "health")),
      stable_traits: [],
      contextual_behaviors: [],
      player_choices: { ...choices },
      used_fragment_ids: fragmentIds,
    };
    return {
      story_bible: storyBible,
      consistency_ledger: ledger,
      protagonist_anchor: storyBible.protagonist_anchor,
      facts: clone(facts),
      path_fragment_ids: fragmentIds,
      selected_choices: { ...choices },
      summary_so_far: pathNodes.map((node) => node.event_summary).join("；"),
    };
  }

  async getNode(runId: string, nodeId: string): Promise<StoryNode> {
    await this.ensureData();
    const run = this.mustRun(runId);
    const tree = run.branch_tree;
    const node = tree?.nodes[nodeId];
    if (!tree || !node) throw new Error("故事节点不存在。");
    const playthrough = tree.playthroughs.find((item) => item.playthrough_id === tree.active_playthrough_id);
    if (!playthrough) throw new Error("当前周目存档不存在。");
    const index = playthrough.path.indexOf(nodeId);
    const path = index >= 0 ? playthrough.path.slice(0, index + 1) : [...playthrough.path, nodeId];
    const beforePath = path.slice(0, -1);
    const inherited = new Set(beforePath.flatMap((pathId) => [...nodeTags(tree.nodes[pathId])]));
    const currentTags = new Set([...inherited, ...nodeTags(node)]);
    const choices = node.choices.filter((choice) => {
      const nextId = choice.next_node_ids_by_tier[run.intent.duration_tier];
      return Boolean(nextId && tree.nodes[nextId] && this.hasValidCompletion(nextId, run.intent, run.intent.duration_tier, currentTags));
    });
    const stateBefore = this.stateForPath(tree, beforePath, playthrough.choices);
    const stateAfter = this.stateForPath(tree, path, playthrough.choices);
    tree.nodes[nodeId].state_before = stateBefore;
    tree.nodes[nodeId].state_after = stateAfter;
    return { ...clone(node), choices, state_before: stateBefore, state_after: stateAfter };
  }

  async choose(runId: string, nodeId: string, choiceId: string): Promise<StoryNode> {
    const run = this.mustRun(runId);
    const tree = run.branch_tree;
    const playthrough = tree?.playthroughs.find((item) => item.playthrough_id === tree.active_playthrough_id);
    if (!tree || !playthrough || run.current_node_id !== nodeId || playthrough.path.at(-1) !== nodeId) throw new Error("故事状态已变化，请刷新后继续。");
    const currentNode = await this.getNode(runId, nodeId);
    const choice = currentNode.choices.find((item) => item.id === choiceId);
    if (!choice) throw new Error("该行动不在当前可选分支中。");
    const nextId = choice.next_node_ids_by_tier[run.intent.duration_tier];
    const nextNode = tree.nodes[nextId];
    if (!nextNode) throw new Error("分支目标不存在，无法继续。");
    playthrough.choices[nodeId] = choiceId;

    playthrough.path.push(nextId);
    run.current_node_id = nextId;
    tree.current_node_id = nextId;
    this.expandTree(tree, nextId, run.intent, await this.ensureData(), 2);
    if (nextNode.status === "ending") {
      playthrough.status = "completed";
      playthrough.completed_at = now();
      run.status = "completed";
    }
    this.touch(run);
    return this.getNode(runId, nextId);
  }

  async getBranchTree(runId: string) {
    const run = this.mustRun(runId);
    if (!run.branch_tree) throw new Error("故事分支树尚未生成。");
    return clone(run.branch_tree);
  }

  async startReplay(runId: string): Promise<Playthrough> {
    const run = this.mustRun(runId);
    const tree = run.branch_tree;
    if (!tree) throw new Error("故事分支树尚未生成。");
    const previous = tree.playthroughs.find((item) => item.playthrough_id === tree.active_playthrough_id);
    if (previous && previous.status === "active") previous.status = "archived";
    const next: Playthrough = { playthrough_id: id("play"), path: [tree.root_node_id], choices: {}, status: "active", started_at: now(), completed_at: null };
    tree.playthroughs.push(next);
    tree.active_playthrough_id = next.playthrough_id;
    tree.current_node_id = tree.root_node_id;
    run.active_playthrough_id = next.playthrough_id;
    run.current_node_id = tree.root_node_id;
    run.status = "running";
    this.touch(run);
    return clone(next);
  }

  async getPlaythroughReport(runId: string, playthroughId: string): Promise<PlaythroughReport> {
    const run = this.mustRun(runId);
    const tree = run.branch_tree;
    const playthrough = tree?.playthroughs.find((item) => item.playthrough_id === playthroughId);
    if (!tree || !playthrough) throw new Error("周目记录不存在。");
    const pathNodes = playthrough.path.map((nodeId) => tree.nodes[nodeId]).filter(Boolean);
    const decisions = pathNodes.slice(0, -1).map((node) => {
      const choiceId = playthrough.choices[node.node_id];
      const choice = node.choices.find((item) => item.id === choiceId);
      return { node_id: node.node_id, event_summary: node.event_summary, choice_id: choiceId ?? "", choice_label: choice?.label ?? "" };
    }).filter((item) => item.choice_id);
    const sources = [...new Map(pathNodes.map((node) => [node.source_ref.source_id, node.source_ref])).values()];
    const endingNode = pathNodes.at(-1)?.status === "ending" ? pathNodes.at(-1)! : null;
    return { playthrough_id: playthroughId, path: [...playthrough.path], decisions, ending_node: endingNode ? clone(endingNode) : null, sources: clone(sources), summary: `本周目经过 ${decisions.length} 次关键选择，访问 ${pathNodes.length} 个故事节点。` };
  }

  async getRun(runId: string) { const run = this.runs.get(runId); return run ? clone(run) : null; }
  async resumeRun(runId: string) {
    const run = await this.getRun(runId);
    if (!run) throw new Error("故事存档不存在。");
    return run;
  }
  async listRuns() { return clone([...this.runs.values()].sort((a,b) => b.updated_at.localeCompare(a.updated_at))); }

  private mustRun(runId: string) {
    const run = this.runs.get(runId);
    if (!run) throw new Error("故事存档不存在。");
    return run;
  }

  private touch(run: StoryRun) { run.updated_at = now(); run.saved_at = run.updated_at; }
}
