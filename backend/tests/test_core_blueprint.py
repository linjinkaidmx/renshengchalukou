"""新内核 v2 契约与不变量测试（严格对应产品架构蓝图）。

这些测试守住架构边界：
- 契约层：Intent 兼容前半段字段、账本三表、体量折算
- 故事树：批量补层 + 兄弟冻结
- 搜索 Agent：三级降级、四道过滤、主题相关性、不传空
- 拼接 Agent：第二人称、去 AI 味、三道兜底、账本只喂料不门禁
- 端到端：建局 -> 开局铺层 -> 选择 -> 结局
"""

from __future__ import annotations

import json
import threading

import pytest

from app.modules.retrieval import service as sa
from app.modules.story.agents.compose import _to_second_person
from app.modules.story.service import MainAgent
from app.modules.story.models import (
    BudgetPlan,
    Intent,
    RetrievalDirective,
    StoryNode,
    StoryRun,
    StoryTree,
)
from app.modules.retrieval.service import (
    body_is_story,
    build_queries,
    infer_preferred_themes,
    rank_score,
    search_materials,
    story_signal,
    title_is_opinion,
)


# --------------------------------------------------------------- 契约层

def test_intent_compat_from_legacy_onboarding():
    legacy = {
        "situation": "想裸辞又怕空窗期",
        "tone": "克制",
        "takeaway": "看清方向",
        "extra_keywords": ["裸辞"],
        "duration_tier": "short",
    }
    intent = Intent.from_legacy_intent(legacy)
    assert intent.theme == "想裸辞又怕空窗期"
    assert intent.tone == "克制"
    assert intent.keywords == ["裸辞"]
    assert intent.world == "realistic"


def test_intent_world_surreal_from_mode():
    intent = Intent.from_legacy_intent({"situation": "灵异", "mode": "horror"})
    assert intent.world == "surreal"


def test_budget_from_duration_three_tiers():
    short = BudgetPlan.from_duration("short")
    medium = BudgetPlan.from_duration("medium")
    long = BudgetPlan.from_duration("long")
    assert short.target_nodes < medium.target_nodes < long.target_nodes
    assert short.ending_node_min < long.ending_node_min


def test_ledger_three_tables_and_modal_slice():
    from app.modules.story.models import EventRecord, PersonRecord, TimelineRecord

    ledger = __import__("app.modules.story.models", fromlist=["Ledger"]).Ledger()
    ledger.persons.append(PersonRecord(person_id="p1", name="林舟", role="主角", locked=True))
    ledger.timeline.append(TimelineRecord(event_id="t1", seq=1, description="裸辞"))
    ledger.events.append(EventRecord(fact_id="f1", fact="已经离职", source_ids=["post-1"]))
    modal = ledger.modal_slice("shared")
    assert modal["persons"][0]["name"] == "林舟"
    assert "已经离职" in modal["facts"]
    assert "裸辞" in " ".join(modal["timeline"])
    assert ledger.used_source_ids("shared") == {"post-1"}


# --------------------------------------------------------------- 故事树

def _node(nid, parent, depth, path="shared", choices=None):
    return StoryNode(
        node_id=nid, run_id="r", parent_id=parent, depth=depth, path_id=path,
        choices=choices or [],
    )


def test_story_tree_batch_expand_and_freeze():
    tree = StoryTree(run_id="r", depth_limit=3)
    root = _node("root", None, 0)
    tree.add(root)
    a = _node("a", "root", 1, "root/a")
    b = _node("b", "root", 1, "root/b")
    tree.add(a); tree.add(b)
    a1 = _node("a1", "a", 2, "root/a/c1")
    a2 = _node("a2", "a", 2, "root/a/c2")
    tree.add(a1); tree.add(a2)
    tree.current_node_id = "a"
    leaves = tree.deepest_leaves("a")
    assert set(leaves) == {"a1", "a2"}
    tree.freeze_siblings_of("a")
    assert tree.frozen["b"] == "frozen"
    assert tree.frozen["a"] == "current"


def test_story_tree_path_to():
    tree = StoryTree(run_id="r")
    tree.add(_node("root", None, 0))
    tree.add(_node("a", "root", 1))
    tree.add(_node("a1", "a", 2))
    assert tree.path_to("a1") == ["root", "a", "a1"]


# --------------------------------------------------------------- 搜索 Agent

def test_search_pure_functions():
    assert title_is_opinion("为什么裸辞后找不到工作？") is True
    assert title_is_opinion("裸辞三个月后我拿到了offer") is False
    assert body_is_story("我后来找到了工作，" * 40, "realistic") is True
    assert body_is_story("今天天气不错适合出游", "realistic") is False
    assert 0.0 <= story_signal("我后来终于找到了工作", 30) <= 1.0
    assert rank_score("我后来找到工作", 100, 3) > rank_score("我后来找到工作", 0, 0)


def test_build_queries_world_modes():
    real = build_queries("裸辞", "realistic")
    surreal = build_queries("恐怖", "surreal")
    assert any("后来" in q for q in real)
    assert any("经历" in q for q in surreal)
    # infer_world 把 surreal 映射成 horror， horror 也必须走超现实后缀（历史 bug 回归）
    horror = build_queries("恐怖", "horror")
    assert any("经历" in q for q in horror)


def test_cli_search_runs_queries_concurrently(monkeypatch):
    """两条 query 必须真并发：用屏障强制两者同时到达，串行会超时失败。"""
    barrier = threading.Barrier(2, timeout=5)

    fake_cli = "fake-zhihu-cli"
    monkeypatch.setattr(sa, "resolve_zhihu_cli", lambda: fake_cli)

    def fake_run(cmd, **kwargs):
        assert cmd[0] == fake_cli
        query = cmd[cmd.index("--query") + 1]
        barrier.wait()  # 串行执行时永远等不到第二个线程 -> BrokenBarrierError
        payload = {"Data": {"Items": [{"ContentID": f"id-{query}", "ContentText": "我后来放弃了"}]}}
        return type("R", (), {"stdout": json.dumps(payload)})()

    monkeypatch.setattr(sa.subprocess, "run", fake_run)
    items = sa._search_cli(["queryA", "queryB"], 5)
    assert {it["id"] for it in items} == {"id-queryA", "id-queryB"}


def test_theme_relevance_inference():
    from app.modules.story.models import Intent as I
    intent = I(keywords=["裸辞"], theme="想离职")
    pref = infer_preferred_themes(intent, ["裸辞后来怎么样了"], None)
    assert "quit_job" in pref


@pytest.mark.asyncio
async def test_search_returns_materials_with_capsules(monkeypatch):
    # 强制无密钥无 CLI，走本地预囤池
    from app.core import config
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("STRICT_LLM", "false")
    # 单测必须确定：屏蔽真实密钥，强制走本地降级链路（不能因为本机 .env 有 key 就真调模型）
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    directive = RetrievalDirective(
        run_id="r", node_id="n0", intent=Intent(theme="裸辞", keywords=["裸辞"]),
        count=5,
    )
    result = await search_materials(directive)
    assert len(result.materials) >= 1
    assert result.materials[0].content_text  # 原文全文
    assert result.materials[0].head is not None  # 开头胶囊
    assert result.breakdown["live_cli"] == 0
    assert result.degraded is True


# --------------------------------------------------------------- 拼接 Agent


def test_second_person_conversion():
    assert _to_second_person("我以为你们会来，我也没办法") == "你以为你们会来，你也没办法"


# --------------------------------------------------------------- 端到端

@pytest.mark.asyncio
async def test_full_run_via_main_agent(monkeypatch):
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    agent = MainAgent()
    intent = Intent(theme="想裸辞又怕空窗期", tone="克制", keywords=["裸辞"],
                    duration_estimate="short")
    run = agent.create_run(intent)
    root = await agent.open_story(run)
    assert root.node_id == run.tree.root_id
    assert run.ledger.anchor.person == "second"
    assert len(run.ledger.persons) >= 1  # 身份锚写进人物表

    cur = root
    for _ in range(10):
        if run.status == "completed" or not cur.choices:
            break
        cur = await agent.choose(run, cur.node_id, cur.choices[0].choice_id)

    assert run.status == "completed"
    assert run.ending_text
    assert len(run.sources) >= 1
    assert len(run.ledger.timeline) >= 1


# --------------------------------------------------------------- 新增：体量 + 8套题材 + 分页 + AskUser 对齐

def test_budget_minutes_and_stage_for_depth():
    ten = BudgetPlan.from_duration("10分钟")
    assert ten.target_minutes == 10
    assert ten.target_nodes == 7          # 中档：7 回合 + 结局 = 共 8 幕
    assert ten.ending_node_min == 8
    assert ten.pages_per_node == (8, 10)
    assert ten.page_chars == (70, 110)

    stages = [ten.stage_for_depth(d) for d in range(ten.target_nodes)]
    assert stages[0] == "intro"
    assert "development" in stages
    assert "turn" in stages
    assert stages[-1] == "climax"
    assert ten.stage_for_depth(7) == "ending"
    assert ten.phase_for_depth(0) == 0.1

    five = BudgetPlan.from_duration("5分钟")
    twenty = BudgetPlan.from_duration("20min")
    assert five.target_nodes == 4         # 短档：4 回合 + 结局 = 共 5 幕
    assert twenty.target_nodes == 11      # 长档：11 回合 + 结局 = 共 12 幕
    assert BudgetPlan.from_duration("1分钟").target_nodes == 4
    assert BudgetPlan.from_duration("15分钟").target_nodes == 9
    assert BudgetPlan.from_duration("99分钟").target_nodes == 11


def test_budget_structure_role_scheduling():
    """全局反转调度：hook 首幕 / twist 唯一一次中段反转 / 结局按局长二选一。"""
    from app.modules.story.models import rounds_for_minutes

    assert rounds_for_minutes(6) == 4
    assert rounds_for_minutes(12) == 7
    assert rounds_for_minutes(16) == 9
    assert rounds_for_minutes(17) == 11

    short = BudgetPlan.from_duration("short")     # 4 回合
    roles_short = [short.structure_role_for_depth(d) for d in range(short.target_nodes + 1)]
    assert roles_short[0] == "hook"
    assert roles_short.count("twist") == 1
    assert roles_short[-1] == "settle"            # 短局结局不做二次反转
    assert "double_twist" not in roles_short

    long = BudgetPlan.from_duration("long")       # 11 回合
    roles_long = [long.structure_role_for_depth(d) for d in range(long.target_nodes + 1)]
    assert roles_long[0] == "hook"
    assert roles_long.count("twist") == 1         # 中段全篇唯一一次
    assert roles_long[-1] == "double_twist"       # 长局结局允许二次反转
    # 反转硬性 ≤2 次
    assert roles_long.count("twist") + roles_long.count("double_twist") == 2

    medium = BudgetPlan.from_duration("medium")   # 7 回合
    roles_med = [medium.structure_role_for_depth(d) for d in range(medium.target_nodes + 1)]
    assert roles_med.count("twist") == 1 and roles_med[-1] == "settle"
    assert all(r in ("hook", "build", "twist", "settle") for r in roles_med)


def test_structure_prompt_blocks_and_opening_hook_rules():
    """首幕开场铁律注入 + 结构使命提示块生成。"""
    from app.modules.story.agents.continuation import structure_prompt_block
    from app.modules.story.agents.compose import StoryComposeAgent

    agent = StoryComposeAgent()
    intent = Intent(theme="裸辞后的选择", tone="冷静", genre="realistic")
    system, user = agent._build_opening_prompt(intent, None, [])
    assert "首幕开场铁律" in system
    assert "前 100 字" in system
    assert "背景铺垫式开场" in system
    assert "结果前置" in system  # 四种钩子模式之一

    assert "未回收伏笔" in structure_prompt_block("twist")
    assert "解读" in structure_prompt_block("twist")
    assert "二次反转" in structure_prompt_block("double_twist")
    assert "回收所有未回收伏笔" in structure_prompt_block("settle")
    assert structure_prompt_block("whatever") == structure_prompt_block("build")


def test_genre_selection_and_ask_taxonomy_alignment():
    from app.modules.guide.prompts import (
        GENRE_PACKS,
        build_system_prompt,
        list_genres,
        resolve_genre_id,
        select_genre,
        stage_guidance,
    )

    assert len(GENRE_PACKS) == 8
    listed = list_genres()
    assert len(listed) == 8
    assert all("description" in g and "ask_tags" in g for g in listed)

    # 显式与别名、中文标签、AskUser taxonomy 标签映射
    assert resolve_genre_id(explicit="realistic", tone="恐怖") == "realistic"
    assert resolve_genre_id(explicit="现实·克制", tone="恐怖") == "realistic"
    assert resolve_genre_id(explicit="现实") == "realistic"
    assert resolve_genre_id(explicit="realistic_choice") == "realistic"
    assert resolve_genre_id(explicit="healing") == "healing"
    assert resolve_genre_id(explicit="comeback") == "uplift"
    assert resolve_genre_id(explicit="mystery") == "suspense"
    assert resolve_genre_id(explicit="twists") == "suspense"
    assert resolve_genre_id(explicit="horror") == "horror"
    assert resolve_genre_id(explicit="supernatural") == "horror"
    assert resolve_genre_id(explicit="tragedy") == "angst"
    assert resolve_genre_id(explicit="adventure_survival") == "fantasy"
    assert resolve_genre_id(explicit="relationship") == "romance"
    assert resolve_genre_id(explicit="family") == "healing"

    # 从 legacy StoryIntent（AskUser 四题产物）无损转入
    legacy_ask = Intent.from_legacy_intent({
        "topic_tags": ["relationship"],
        "genre_tags": ["healing"],
        "target_minutes": [10, 15],
        "duration_tier": "standard",
    })
    assert legacy_ask.genre == "healing"
    assert legacy_ask.duration_estimate == "10"
    assert select_genre(legacy_ask).genre_id == "healing"

    # 题材差异化提示词与阶段防早熟指引
    romance_pack = select_genre(Intent(tone="温情、心动"))
    horror_pack = select_genre(Intent(tone="恐怖、惊悚"))
    assert romance_pack.genre_id == "romance"
    assert horror_pack.genre_id == "horror"

    romance_prompt = build_system_prompt(romance_pack, "step", pages=(5, 6), page_chars=(150, 220))
    horror_prompt = build_system_prompt(horror_pack, "step", pages=(5, 6), page_chars=(150, 220))
    assert "推拉节奏" in romance_prompt and "邪魅一笑" in romance_prompt
    assert "不对劲阶梯" in horror_prompt and "阴风阵阵" in horror_prompt
    assert romance_prompt != horror_prompt

    early_guide = stage_guidance(horror_pack, "intro", round_index=0, total_rounds=10)
    last_guide = stage_guidance(horror_pack, "climax", round_index=9, total_rounds=10)
    assert "不收束" in early_guide
    assert "最后一个抉择回合" in last_guide


def test_split_pages_formats_and_cliche_stripping():
    from app.modules.story.agents.compose import _parse_model_output
    from app.modules.guide.prompts import HORROR

    # 1. 标准 ---PAGE--- 分隔符 + 违禁套话剔除；模型按旧习惯补的 KANSHAN 段要被整体剥掉
    raw1 = (
        "第一页：深夜门外响起两声轻敲，阴风阵阵，你停在原地。\n"
        "---PAGE---\n"
        "第二页：手机亮了，一条陌生短信写着门锁没有拧紧。\n"
        "---PAGE---\n"
        "第三页：空气仿佛凝固，你走到玄关往猫眼外面看。\n"
        "---PAGE---\n"
        "第四页：楼道声控灯灭了，楼上又掉下一颗弹珠。\n"
        "---PAGE---\n"
        "第五页：门把手轻轻转动了一下，你必须立刻决定。\n"
        "---KANSHAN---\n"
        "别急着去拧门锁，阴风阵阵的时候先看清楚走廊。\n"
        "---CHOICES---\n"
        "伸手拧开门锁看看走廊\n"
        "屏住呼吸退回屋里反锁\n"
        "去找楼下保安调取监控"
    )
    pages1, ntext1, labels1 = _parse_model_output(raw1, pack=HORROR)
    assert len(pages1) == 5
    assert ntext1 == "\n\n".join(pages1)
    assert "阴风阵阵" not in ntext1
    assert "空气仿佛凝固" not in ntext1
    assert "看山" not in ntext1 and "别急着去拧门锁" not in ntext1
    assert len(labels1) == 3

    # 2. 「第1页」标题格式切分
    raw2 = "\n".join(f"第{i}页\n一楼楼梯间传来一阵脚步声（片段{i}），你顺着线索走进楼梯间查看情况。" for i in range(1, 7))
    pages2, ntext2, _ = _parse_model_output(raw2, pack=HORROR)
    assert 2 <= len(pages2) <= 10
    assert not pages2[0].startswith("第1页")
    assert "第1页" not in pages2[0]
    assert ntext2 == "\n\n".join(pages2)

    # 3. 无任何分页符但字数充裕的长文自动均衡拆成 5~6 页
    long_paras = "\n\n".join(
        f"第{i}段发生了一件细思有些不对劲的小事，你仔细检查门框、水表和信箱里的旧收据，发现时间跟物业说的不一致。" * 2
        for i in range(1, 8)
    )
    pages3, ntext3, _ = _parse_model_output(long_paras, pack=HORROR)
    assert 2 <= len(pages3) <= 10
    assert ntext3 == "\n\n".join(pages3)


@pytest.mark.asyncio
async def test_ten_minute_horror_run_takes_seven_choices(monkeypatch):
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")

    agent = MainAgent()
    intent = Intent(
        theme="搬进老屋后半夜总听见楼上弹珠声",
        tone="恐怖、惊悚",
        keywords=["灵异", "恐怖"],
        duration_estimate="10分钟",
        world="realistic",
    )
    run = agent.create_run(intent)
    assert run.budget.target_nodes == 7
    assert run.intent is not None and run.intent.genre == "horror"

    cur = await agent.open_story(run)
    assert cur.genre == "horror"
    assert 8 <= len(cur.pages) <= 10

    clicks = 0
    for _ in range(15):
        if run.status == "completed" or not cur.choices:
            break
        cur = await agent.choose(run, cur.node_id, cur.choices[0].choice_id)
        clicks += 1
        assert cur.genre == "horror"
        assert 2 <= len(cur.pages) <= 10
        assert "裸辞" not in cur.narrative

    assert clicks == 7
    assert run.status == "completed"
    assert cur.is_ending is True
    assert cur.choices == []
    assert cur.depth == 7
    assert len(run.tree.path_to(cur.node_id)) == 8
    assert run.ending_text == cur.narrative


@pytest.mark.asyncio
async def test_api_v2_genres_and_paginated_flow(monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.modules import api_v2_router as core_router
    from app.main import create_app

    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")

    # 校验完整主应用已挂载 /api/v2/* 路由契约
    full_paths = create_app().openapi()["paths"]
    for route in (
        "/api/v2/genres",
        "/api/v2/stories",
        "/api/v2/stories/{run_id}/opening",
        "/api/v2/stories/{run_id}/nodes/{node_id}/choose",
    ):
        assert route in full_paths

    # 挂载 core_router 到独立 FastAPI 实例运行 ASGI 请求（绕开沙箱 _ssl DLL 对 BaseHTTPMiddleware 的限制）
    app = FastAPI()
    app.include_router(core_router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        genres_resp = await client.get("/api/v2/genres")
        assert genres_resp.status_code == 200
        genres_data = genres_resp.json()["genres"]
        assert len(genres_data) == 8
        assert {g["genre_id"] for g in genres_data} == {
            "realistic", "romance", "healing", "angst", "uplift", "suspense", "horror", "fantasy"
        }

        create_resp = await client.post(
            "/api/v2/stories",
            json={
                "entry_mode": "guided",
                "intent": {
                    "situation": "收到一封匿名信要求核查旧案时间线",
                    "tone": "悬疑、烧脑",
                    "genre": "suspense",
                    "duration_estimate": "5分钟",
                },
            },
        )
        assert create_resp.status_code == 200
        run_id = create_resp.json()["run"]["run_id"]
        assert create_resp.json()["run"]["budget"]["target_nodes"] == 4

        open_resp = await client.post(f"/api/v2/stories/{run_id}/opening")
        assert open_resp.status_code == 200
        cur_node = open_resp.json()["root"]
        assert cur_node["genre"] == "suspense"
        assert 8 <= len(cur_node["pages"]) <= 10
        assert len(cur_node["choices"]) == 3

        last_payload = {}
        for _ in range(4):
            resp = await client.post(
                f"/api/v2/stories/{run_id}/nodes/{cur_node['node_id']}/choose",
                json={"choice_id": cur_node["choices"][0]["choice_id"]},
            )
            assert resp.status_code == 200
            last_payload = resp.json()
            cur_node = last_payload["node"]

        assert last_payload["completed"] is True
        assert last_payload["status"] == "completed"
        assert 2 <= len(last_payload["ending_pages"]) <= 10
        assert cur_node["is_ending"] is True
        assert cur_node["choices"] == []


def test_split_pages_shorter_multi_paragraph_output():
    """验证 ~300 字的多段落正文在缺少 ---PAGE--- 时也会被拆成 5 页，不会坍缩为 1 页。"""
    from app.modules.story.agents.compose import _split_pages

    body = "\n\n".join(
        [
            "周五晚上你刚把键盘合上，手机屏幕又弹出两条加急群消息，催着明早交出新版预算表。",
            "回到合租屋的时候客厅灯已经黑了，你拧开矿泉水蹲在冰箱旁边看了看只剩两个鸡蛋的隔层。",
            "凌晨两点你重新打开笔记本，对着上个月四千二的房租转出记录叹了口气，把辞职信草稿删掉了一半。",
            "天蒙蒙亮时门外响起快递敲门声，原来是老家寄来的一箱橘子和一张折得整整齐齐的纸条。",
            "早上八点半踏进公司电梯，工牌刚滴了一声，部门主管刚好站在对面看着你手里还没改完的表格。",
        ]
    )
    pages = _split_pages(body, (5, 6), (150, 220))
    assert len(pages) == 5
    assert all(p.strip() for p in pages)





def test_novel_paragraphs_preserved_without_punctuation_splitting():
    from app.modules.story.agents.compose import _split_pages, _normalize_paragraphs
    from app.infrastructure.llm import normalize_narrative_paragraphs
    from app.modules.guide.prompts import build_system_prompt, HORROR, NOVEL_PARAGRAPH_GUIDANCE

    long_para = "你重新检查门锁。楼道没有任何动静。" * 35
    body = long_para + "\r\n \r\n“等一下。”\r\n她握紧你的手。\r\n\r\n“明天再说。”"
    normalized = long_para + "\n\n“等一下。”\n她握紧你的手。\n\n“明天再说。”"
    assert normalize_narrative_paragraphs(body) == normalized
    assert _normalize_paragraphs(body) == normalized
    assert _split_pages(long_para) == [long_para]
    pages = _split_pages(body)
    assert len(pages) <= 3
    assert "\n\n".join(pages) == normalized
    for kind in ("opening", "step", "ending"):
        assert NOVEL_PARAGRAPH_GUIDANCE in build_system_prompt(HORROR, kind)
