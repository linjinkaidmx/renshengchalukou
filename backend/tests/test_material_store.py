"""方案二素材持久化库（SQLite + JSONL 导入/导出）单元测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.modules.retrieval import service as search_agent
from app.modules.retrieval.repository import MaterialStore
from app.modules.story.models import Intent, RetrievalDirective


def _sample_post(cid: str, title: str = "裸辞三个月后的真实经历", vote: int = 88) -> dict:
    return {
        "id": cid,
        "title": title,
        "author": "测试答主",
        "url": f"https://www.zhihu.com/question/1/answer/{cid}",
        "content": (
            "去年十月我决定裸辞，当时身边所有人都劝我再等等，但我还是交了辞呈。"
            "前两周每天睡到自然醒确实很爽，到了第二个月开始投简历才发现市场比想象中冷很多，"
            "连着面试了七八家都没有下文，晚上经常焦虑到凌晨两三点才睡着，存款也肉眼可见地往下掉。"
            "后来我沉下心复盘了简历和项目经验，调整了求职方向，主动投了一家小而美的团队，"
            "经过三轮认真的业务交流后，最后拿到了比之前还满意的offer。"
            "如今入职已经半年多，工作节奏和团队氛围都比以前好太多，回头看当时的决定并不后悔。"
        ),
        "vote": vote,
        "comment": 12,
        "theme": "quit_job",
    }


def test_material_store_upsert_export_and_import_jsonl(tmp_path: Path) -> None:
    db_path = tmp_path / "materials.db"
    jsonl_path = tmp_path / "corpus_pool.jsonl"
    store = MaterialStore(db_path=db_path, jsonl_path=jsonl_path)

    # 合成兜底与过短内容应被过滤
    written = store.upsert_many(
        [
            _sample_post("post_b", vote=50),
            _sample_post("post_a", vote=120),
            {"id": "fallback-root", "title": "占位", "content": "x" * 200},
            {"id": "short-1", "title": "太短", "content": "太短了"},
        ],
        source="live_cli",
        query="裸辞后来怎么样了",
    )
    assert written == 2

    rows = store.list_all()
    assert [r["id"] for r in rows] == ["post_a", "post_b"]  # 按 vote 降序

    # 导出 JSONL 应按 id 升序
    out_file, count = store.export_jsonl()
    assert out_file == jsonl_path
    assert count == 2
    lines = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [obj["id"] for obj in lines] == ["post_a", "post_b"]

    # 导入到全新 SQLite（模拟远程冷启动导入）
    remote_store = MaterialStore(db_path=tmp_path / "remote.db", jsonl_path=jsonl_path)
    imported = remote_store.import_file(jsonl_path)
    assert imported == 2
    assert remote_store.stats()["total"] == 2


def test_material_store_import_retrieve_grouped_json(tmp_path: Path) -> None:
    retrieve_file = tmp_path / "_retrieve_裸辞_real.json"
    payload = {
        "theme": "裸辞",
        "mode": "real",
        "storylines": {
            "翻身上岸": [
                {
                    "title": "裸辞半年后我终于上岸了",
                    "author": "小明",
                    "url": "https://www.zhihu.com/question/99/answer/101",
                    "content": _sample_post("x")["content"],
                    "vote": 66,
                    "comment": 5,
                    "query": "裸辞后来怎么样了",
                }
            ]
        },
        "opinions": [],
    }
    retrieve_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    store = MaterialStore(db_path=tmp_path / "m.db")
    imported = store.import_file(retrieve_file)
    assert imported == 1
    rows = store.list_all()
    assert len(rows) == 1
    assert rows[0]["theme"] == "裸辞"
    assert rows[0]["id"].startswith("rt_")


@pytest.mark.asyncio
async def test_search_materials_persists_live_posts_for_later_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "runtime_materials.db"
    jsonl_path = tmp_path / "corpus_pool.jsonl"
    monkeypatch.setenv("MATERIAL_DB_PATH", str(db_path))
    monkeypatch.setenv("MATERIAL_JSONL_PATH", str(jsonl_path))
    monkeypatch.setenv("MATERIAL_AUTHOR", "zzk")
    monkeypatch.setenv("PERSIST_SEARCH_MATERIALS", "true")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "true")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    monkeypatch.setattr(search_agent, "_RAW_CACHE", None)

    live_item = _sample_post("live-persist-9001", title="实时搜到的裸辞亲历贴", vote=99999)
    monkeypatch.setattr(search_agent, "_search_cli", lambda queries, count: [live_item])

    intent = Intent(theme="裸辞", keywords=["裸辞", "找工作"], world="realistic")
    res = await search_agent.search_materials(
        RetrievalDirective(run_id="test-run-1", intent=intent, count=3, step_index=0)
    )
    assert res.breakdown["live_cli"] == 1
    assert any(m.content_id == "live-persist-9001" for m in res.materials)

    # 验证已落盘 SQLite，且自动追加到个人专属 contrib_zzk.jsonl（无需手动 export）
    store = MaterialStore(db_path=db_path, jsonl_path=jsonl_path)
    stored_ids = {r["id"] for r in store.list_all()}
    assert "live-persist-9001" in stored_ids

    contrib_file = tmp_path / "contrib_zzk.jsonl"
    assert contrib_file.is_file()
    contrib_lines = [json.loads(line) for line in contrib_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [row["id"] for row in contrib_lines] == ["live-persist-9001"]

    # 关闭线上检索后，本地预囤池可直接命中刚沉淀的帖子
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setattr(search_agent, "_RAW_CACHE", None)
    local_ids = {r["id"] for r in search_agent.load_local_corpus()}
    assert "live-persist-9001" in local_ids


def test_incremental_contrib_export_and_compact(tmp_path: Path) -> None:
    mat_dir = tmp_path / "material"
    mat_dir.mkdir()

    # 模拟两位成员各自在本地库搜到了不同新帖子
    alice_store = MaterialStore(
        db_path=tmp_path / "alice.db", jsonl_path=mat_dir / "corpus_pool.jsonl"
    )
    alice_store.upsert_many([_sample_post("base-1"), _sample_post("alice-new-1")], source="live_cli")
    alice_file, alice_count = alice_store.export_incremental_jsonl(
        {"base-1"}, out_dir=mat_dir, author_tag="Alice"
    )
    assert alice_file is not None
    assert alice_file.name.startswith("contrib_Alice_")
    assert alice_count == 1

    # 无新增时不生成空文件
    empty_file, empty_count = alice_store.export_incremental_jsonl(
        {"base-1", "alice-new-1"}, out_dir=mat_dir, author_tag="Alice"
    )
    assert empty_file is None
    assert empty_count == 0

    bob_store = MaterialStore(
        db_path=tmp_path / "bob.db", jsonl_path=mat_dir / "corpus_pool.jsonl"
    )
    bob_store.upsert_many([_sample_post("base-1"), _sample_post("bob-new-1")], source="live_api")
    bob_file, bob_count = bob_store.export_incremental_jsonl(
        {"base-1"}, out_dir=mat_dir, author_tag="Bob"
    )
    assert bob_file is not None
    assert bob_file.name.startswith("contrib_Bob_")
    assert bob_count == 1
    assert alice_file != bob_file

    # 合并归档到 corpus_pool.jsonl，并清理已归档分片
    merger = MaterialStore(
        db_path=tmp_path / "merge.db", jsonl_path=mat_dir / "corpus_pool.jsonl"
    )
    out_file, total, removed = merger.compact_jsonl(material_dir=mat_dir, remove_contribs=True)
    assert out_file == mat_dir / "corpus_pool.jsonl"
    assert total == 2  # alice-new-1 + bob-new-1
    assert removed == 2
    assert not alice_file.exists()
    assert not bob_file.exists()

