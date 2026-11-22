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

from app.core import search_agent as sa
from app.core.compose_agent import (
    _clean_choice_label,
    _critic_review,
    _diversify,
    _knowledge_fallback,
    _phase_window,
    _to_second_person,
    compose_step,
)
from app.core.main_agent import MainAgent
from app.core.models import (
    BodySlice,
    BudgetPlan,
    CompositionDirective,
    IdentityAnchor,
    Intent,
    MaterialPack,
    RetrievalDirective,
    StoryNode,
    StoryRun,
    StoryTree,
)
from app.core.search_agent import (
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
    from app.core.models import EventRecord, PersonRecord, TimelineRecord

    ledger = __import__("app.core.models", fromlist=["Ledger"]).Ledger()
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
    from app.core.models import Intent as I
    intent = I(keywords=["裸辞"], theme="想离职")
    pref = infer_preferred_themes(intent, ["裸辞后来怎么样了"], None)
    assert "quit_job" in pref


@pytest.mark.asyncio
async def test_search_returns_materials_with_capsules(monkeypatch):
    # 强制无密钥无 CLI，走本地预囤池
    from app import config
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

def test_choice_label_cleanup():
    assert _clean_choice_label("我对公司以及领导、工作环境的判断就来自大量面试") == "我对公司以及领导"
    assert _clean_choice_label("1. 先稳住局面") == "先稳住局面"


def test_second_person_conversion():
    assert _to_second_person("我以为你们会来，我也没办法") == "你以为你们会来，你也没办法"


def test_critic_rejects_premature_slice():
    body = BodySlice(slice_id="s1", source_post_id="p1", cause_action="直接步入婚姻", phase_score=0.9)
    ok, rejected = _critic_review([("bold", body)], set(), phase=0.1)
    assert ok is False and "s1" in rejected


def test_knowledge_fallback_provides_bodies():
    bodies = _knowledge_fallback(set(), 0.3)
    assert len(bodies) >= 3
    assert all(b.source_kind == "agent_knowledge" for b in bodies)


@pytest.mark.asyncio
async def test_compose_yields_second_person_and_choices(monkeypatch):
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    anchor = IdentityAnchor(protagonist_name="林舟", person="second", world="realistic")
    material = MaterialPack(
        content_id="p1", title="裸辞经历", content_text="我后来找到了工作",
        bodies=[BodySlice(slice_id="s1", source_post_id="p1", cause_action="接受外地工作",
                          turning_point="新城市重新开始", vivid_details="我投递简历，房租压力很大")],
    )
    directive = CompositionDirective(
        run_id="r", node_id="n1", intent=Intent(theme="裸辞", tone="克制"),
        ledger_slice={"anchor": anchor.model_dump(), "facts": [], "timeline": []},
        budget_slice={}, materials=[material], phase_score=0.4,
    )
    node, used = await compose_step(directive)
    assert "你" in node.narrative
    assert len(node.choices) >= 1
    assert all(c.search_hint for c in node.choices)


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
    assert ten.target_nodes == 10
    assert ten.ending_node_min == 11
    assert ten.pages_per_node == (5, 6)
    assert ten.page_chars == (150, 220)

    stages = [ten.stage_for_depth(d) for d in range(ten.target_nodes)]
    assert stages[0] == "intro"
    assert "development" in stages
    assert "turn" in stages
    assert stages[-1] == "climax"
    assert ten.stage_for_depth(10) == "ending"
    assert ten.phase_for_depth(0) == 0.1
    assert ten.phase_for_depth(10) == 0.9

    five = BudgetPlan.from_duration("5分钟")
    twenty = BudgetPlan.from_duration("20min")
    assert five.target_nodes == 5
    assert twenty.target_nodes == 20
    assert BudgetPlan.from_duration("1分钟").target_nodes == 3
    assert BudgetPlan.from_duration("99分钟").target_nodes == 30


def test_genre_selection_and_ask_taxonomy_alignment():
    from app.core.genre_prompts import (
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
    from app.core.compose_agent import _parse_model_output
    from app.core.genre_prompts import HORROR

    # 1. 标准 ---PAGE--- 分隔符 + 违禁套话剔除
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
    pages1, ntext1, kan1, labels1 = _parse_model_output(raw1, "路还长", pack=HORROR)
    assert len(pages1) == 5
    assert ntext1 == "\n\n".join(pages1)
    assert "阴风阵阵" not in ntext1
    assert "空气仿佛凝固" not in ntext1
    assert "阴风阵阵" not in kan1
    assert len(labels1) == 3

    # 2. 「第1页」标题格式切分
    raw2 = "\n".join(f"第{i}页\n一楼楼梯间传来一阵脚步声（片段{i}），你顺着线索走进楼梯间查看情况。" for i in range(1, 7))
    pages2, ntext2, _, _ = _parse_model_output(raw2, "路还长", pack=HORROR)
    assert 5 <= len(pages2) <= 6
    assert not pages2[0].startswith("第1页")
    assert "第1页" not in pages2[0]
    assert ntext2 == "\n\n".join(pages2)

    # 3. 无任何分页符但字数充裕的长文自动均衡拆成 5~6 页
    long_paras = "\n\n".join(
        f"第{i}段发生了一件细思有些不对劲的小事，你仔细检查门框、水表和信箱里的旧收据，发现时间跟物业说的不一致。" * 2
        for i in range(1, 8)
    )
    pages3, ntext3, _, _ = _parse_model_output(long_paras, "路还长", pack=HORROR)
    assert 5 <= len(pages3) <= 6
    assert ntext3 == "\n\n".join(pages3)


@pytest.mark.asyncio
async def test_compose_step_uses_genre_prompt_with_mock_llm():
    from app.core import compose_agent
    from app.core.genre_prompts import HORROR

    captured: list[dict] = []

    class FakeGateway:
        is_live = True

        async def chat_text(self, system: str, user: str, *, temperature: float = 0.85, max_tokens: int = 2600):
            captured.append({"system": system, "user": user, "temperature": temperature, "max_tokens": max_tokens})
            return (
                "第一页：深夜两点半，楼上又滚过两声弹珠。\n---PAGE---\n"
                "第二页：物业群里说顶楼空了两年，你站在阳台上抬头看。\n---PAGE---\n"
                "第三页：衣柜深处散出一股湿木头味，门缝自己开了两指。\n---PAGE---\n"
                "第四页：手机收到一条未署名短信，问你为什么还没睡。\n---PAGE---\n"
                "第五页：防盗门外轻轻响了三下，你的手搭上了门把手。\n"
                "---KANSHAN---\n"
                "门外要是真有人，就不会只敲这三下。\n"
                "---CHOICES---\n"
                "伸手拧开门锁看看走廊\n"
                "屏住呼吸退回屋里反锁\n"
                "去楼下保安室查看监控"
            )

    orig_llm = compose_agent._llm
    compose_agent._llm = lambda: FakeGateway()
    try:
        anchor = IdentityAnchor(protagonist_name="林舟", person="second", world="realistic")
        material = MaterialPack(
            content_id="h1",
            title="老屋深夜异响",
            content_text="我半夜听见楼上有弹珠声",
            bodies=[BodySlice(
                slice_id="h1-b1",
                source_post_id="h1",
                cause_action="去楼上敲门确认",
                turning_point="门上贴着两年前的封条",
                vivid_details="半夜两点半楼上总是响起弹珠声，去问物业才知道顶楼早搬空了",
            )],
        )
        directive = CompositionDirective(
            run_id="r-horror",
            node_id="n1",
            intent=Intent(theme="老屋怪谈", tone="恐怖、惊悚"),
            ledger_slice={"anchor": anchor.model_dump(), "facts": [], "timeline": []},
            budget_slice={},
            materials=[material],
            step_index=2,
            stage_kind="development",
            phase_score=0.3,
            genre="horror",
            total_rounds=10,
            pages_per_node=(5, 6),
            page_chars=(150, 220),
        )
        node, _ = await compose_step(directive)
    finally:
        compose_agent._llm = orig_llm

    assert len(captured) == 1
    assert captured[0]["temperature"] == HORROR.temperature
    assert "中式恐怖" in captured[0]["system"]
    assert "不对劲阶梯" in captured[0]["system"]
    assert "【全篇节奏】" in captured[0]["user"]
    assert node.genre == "horror"
    assert len(node.pages) == 5
    assert node.narrative == "\n\n".join(node.pages)
    assert len(node.choices) == 3
    assert node.choices[0].label == "伸手拧开门锁看看走廊"


@pytest.mark.asyncio
async def test_ten_minute_horror_run_takes_exactly_ten_choices(monkeypatch):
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
    assert run.budget.target_nodes == 10
    assert run.intent is not None and run.intent.genre == "horror"

    cur = await agent.open_story(run)
    assert cur.genre == "horror"
    assert 5 <= len(cur.pages) <= 6

    clicks = 0
    for _ in range(15):
        if run.status == "completed" or not cur.choices:
            break
        cur = await agent.choose(run, cur.node_id, cur.choices[0].choice_id)
        clicks += 1
        assert cur.genre == "horror"
        assert 5 <= len(cur.pages) <= 6
        assert "裸辞" not in cur.narrative

    assert clicks == 10
    assert run.status == "completed"
    assert cur.is_ending is True
    assert cur.choices == []
    assert cur.depth == 10
    assert len(run.tree.path_to(cur.node_id)) == 11
    assert run.ending_text == cur.narrative


@pytest.mark.asyncio
async def test_api_v2_genres_and_paginated_flow(monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.core.api import router as core_router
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
        assert create_resp.json()["run"]["budget"]["target_nodes"] == 5

        open_resp = await client.post(f"/api/v2/stories/{run_id}/opening")
        assert open_resp.status_code == 200
        cur_node = open_resp.json()["root"]
        assert cur_node["genre"] == "suspense"
        assert 5 <= len(cur_node["pages"]) <= 6
        assert len(cur_node["choices"]) == 3

        last_payload = {}
        for _ in range(5):
            resp = await client.post(
                f"/api/v2/stories/{run_id}/nodes/{cur_node['node_id']}/choose",
                json={"choice_id": cur_node["choices"][0]["choice_id"]},
            )
            assert resp.status_code == 200
            last_payload = resp.json()
            cur_node = last_payload["node"]

        assert last_payload["completed"] is True
        assert last_payload["status"] == "completed"
        assert 5 <= len(last_payload["ending_pages"]) <= 6
        assert cur_node["is_ending"] is True
        assert cur_node["choices"] == []


def test_split_pages_shorter_multi_paragraph_output():
    """验证 ~300 字的多段落正文在缺少 ---PAGE--- 时也会被拆成 5 页，不会坍缩为 1 页。"""
    from app.core.compose_agent import _split_pages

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


