# -*- coding: utf-8 -*-
"""验证：生图集成到新架构 MainAgent（MockProvider 不烧钱）"""
import asyncio
import sys
sys.path.insert(0, ".")

from image_assets.provider import MockProvider
from image_assets.service import AssetService
from image_assets.entry import StoryAssetGenerator

from app.core.main_agent import MainAgent
from app.core.models import (
    StoryRun, StoryNode, Ledger, IdentityAnchor, PersonRecord,
    CharacterCard, AppearanceProfile, Intent,
)


async def main():
    provider = MockProvider(delay=0.02)
    service = AssetService(provider, timeout=1)
    gen = StoryAssetGenerator(service, style_version=1)

    agent = MainAgent(image_gen=gen)

    run = StoryRun(run_id="run-test")
    run.ledger = Ledger(anchor=IdentityAnchor(protagonist_name="林舟", gender="女"))
    # 主角（role=protagonist，带结构化外貌）
    run.ledger.persons.append(PersonRecord(
        person_id="p-protagonist", name="林舟", role="protagonist", gender="女",
        appearance=AppearanceProfile(
            gender="女", age_range="28岁", hairstyle="黑色长直发",
            clothing="白色连衣裙", distinctive_features=["眼神坚定"],
        ),
    ))
    run.intent = Intent(theme="裸辞", tone="克制")

    # 节点：含一个配角卡片
    node = StoryNode(
        node_id="n1", run_id="run-test", depth=0, path_id="root",
        narrative="那天傍晚你回到家，门一关，屋里静得能听见冰箱的嗡嗡声。",
        character_cards=[CharacterCard(
            character_id="c-wang", name="王姐", role="supporting",
            appearance_hints=["短发", "职业装"],
        )],
    )

    # 触发生图
    agent._schedule_image(run, node)
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    await asyncio.gather(*pending, return_exceptions=True)

    assets = agent.get_node_assets("n1")
    print("分层资产:", "有" if assets else "无")
    if assets:
        print("  背景:", assets["background"]["url"])
        for pt in assets["portraits"]:
            print(f"  立绘: {pt.character_id} [{pt.state}]")
        print("  provider 调用:", provider.calls, "(背景1 + 2角色×2表情 = 5)")

    # 无 image_gen 静默跳过
    agent2 = MainAgent()
    agent2._schedule_image(run, node)
    print("无 image_gen 跳过生图:", agent2.get_node_assets("n1") is None)


asyncio.run(main())
