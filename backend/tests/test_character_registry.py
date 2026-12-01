from app.modules.story.characters import CharacterRegistry
from app.modules.story.models import AppearanceProfile, CharacterCard, Ledger, PersonRecord


def _card(
    name: str,
    *,
    identity: str = "",
    relation: str = "",
    features: list[str] | None = None,
    source_post: str | None = None,
    node: str = "node-1",
    path: str = "root/a",
    evidence: str | None = None,
) -> CharacterCard:
    evidence = evidence or f"{name}出现在故事里。"
    return CharacterCard(
        name=name,
        identity_hint=identity,
        age_hint="五十多岁",
        appearance_hints=features or [],
        behavior_hints=["经常出现在厨房"],
        relationship_to_protagonist=relation,
        source_node_id=node,
        path_id=path,
        source_text=evidence,
        narrative_evidence=evidence,
        source_post_id=source_post,
        source_slice_id=f"slice-{node}",
    )


def test_register_query_update_and_profile_contract():
    ledger = Ledger()
    registry = CharacterRegistry(ledger)
    person = registry.register(
        _card(
            "周宁",
            identity="主角的姐姐周宁",
            relation="姐姐",
            features=["右眉有一颗小痣"],
            source_post="post-1",
        ),
        path_id="root/a",
    )

    assert registry.query_by_id(person.person_id) is person
    assert registry.query_by_name("周宁", "root/a/next") == [person]
    assert registry.query_by_name("周宁", "root/b") == []

    updated = registry.update(
        person.person_id,
        {"appearance": {"hairstyle": "齐肩短发", "clothing": "深色外套"}},
        path_id="root/a/next",
    )
    assert updated.appearance.hairstyle == "齐肩短发"
    assert updated.style_version == 2
    profile = updated.to_character_profile()
    assert profile["characterId"] == person.person_id
    assert profile["role"] == "supporting"
    assert profile["styleVersion"] == 2
    assert profile["appearance"]["hairstyle"] == "齐肩短发"


def test_same_story_person_reuses_id_across_branches():
    ledger = Ledger()
    registry = CharacterRegistry(ledger)
    first = registry.register(
        _card(
            "周宁",
            identity="主角的姐姐周宁",
            relation="姐姐",
            features=["右眉小痣"],
            source_post="post-a",
            node="node-a",
            path="root/a",
            evidence="周宁推开门，右眉有一颗小痣。",
        ),
        path_id="root/a",
    )
    second = registry.register(
        _card(
            "周宁",
            identity="主角的姐姐周宁",
            relation="姐姐",
            features=["右眉小痣"],
            source_post="post-b",
            node="node-b",
            path="root/b",
            evidence="周宁再次出现，右眉仍有一颗小痣。",
        ),
        path_id="root/b",
    )

    assert second.person_id == first.person_id
    assert set(first.path_scopes) == {"root/a", "root/b"}
    assert registry.list_known_on_path("root/a/next") == [first]
    assert registry.list_known_on_path("root/b/next") == [first]


def test_same_role_from_different_posts_does_not_merge():
    ledger = Ledger()
    registry = CharacterRegistry(ledger)
    first = registry.register(
        _card(
            "母亲",
            identity="主角的母亲",
            relation="母亲",
            features=["短发", "手腕有玉镯"],
            source_post="post-a",
            node="node-a",
            path="root/a",
        ),
        path_id="root/a",
    )
    second = registry.register(
        _card(
            "母亲",
            identity="主角的母亲",
            relation="母亲",
            features=["短发", "手腕有玉镯"],
            source_post="post-b",
            node="node-b",
            path="root/b",
        ),
        path_id="root/b",
    )

    assert first.person_id != second.person_id
    assert len(ledger.persons) == 2
    assert registry.list_known_on_path("root/a") == [first]
    assert registry.list_known_on_path("root/b") == [second]


def test_same_node_writeback_is_idempotent_but_sibling_paths_are_isolated():
    ledger = Ledger()
    ledger.persons.append(
        PersonRecord(
            person_id="p-protagonist",
            name="林舟",
            role="protagonist",
            path_scope="shared",
            path_scopes=["shared"],
            locked=True,
        )
    )
    registry = CharacterRegistry(ledger)
    card = _card(
        "同事",
        identity="主角的同事",
        relation="同事",
        features=["戴黑框眼镜"],
        source_post="post-1",
        node="node-a",
        path="root/a/choice1",
        evidence="同事推了推黑框眼镜。",
    )
    first = registry.register(card, path_id="root/a/choice1")
    again = registry.register(
        _card(
            "同事",
            identity="主角的同事",
            relation="同事",
            features=["戴黑框眼镜"],
            source_post="post-1",
            node="node-a",
            path="root/a/choice1",
            evidence="同事推了推黑框眼镜。",
        ),
        path_id="root/a/choice1",
    )

    assert again.person_id == first.person_id
    assert len(ledger.persons) == 2
    assert [p.person_id for p in registry.list_known_on_path("root/a/choice1/next")] == [
        "p-protagonist",
        first.person_id,
    ]
    assert [p.person_id for p in registry.list_known_on_path("root/a/choice2")] == ["p-protagonist"]
    assert [p.person_id for p in registry.list_known_on_path("root/b")] == ["p-protagonist"]


def test_merge_keeps_target_id_raw_description_and_conflicts():
    ledger = Ledger()
    target = PersonRecord(
        person_id="character-target",
        name="周宁",
        role="supporting",
        user_description="原始描述：短发，灰色卫衣。",
        identity_hint="主角的姐姐",
        first_seen_node="node-a",
        path_scope="root/a",
        path_scopes=["root/a"],
        appearance=AppearanceProfile(hairstyle="短发"),
    )
    source = PersonRecord(
        person_id="character-source",
        name="阿宁",
        role="supporting",
        user_description="补充描述：她总戴着一枚旧戒指。",
        identity_hint="主角的姐姐",
        path_scope="root/b",
        path_scopes=["root/b"],
        appearance=AppearanceProfile(distinctive_features=["旧戒指"]),
    )
    ledger.persons.extend([target, source])
    merged = CharacterRegistry(ledger).merge("character-target", "character-source")

    assert merged.person_id == "character-target"
    assert merged.name == "周宁"
    assert "阿宁" in merged.aliases
    assert merged.user_description == "原始描述：短发，灰色卫衣。"
    assert "补充描述：她总戴着一枚旧戒指。" in merged.description_history
    assert merged.appearance.hairstyle == "短发"
    assert "旧戒指" in merged.appearance.distinctive_features
    assert set(merged.path_scopes) == {"root/a", "root/b"}
    assert "name" in merged.merge_conflicts
    assert len(ledger.persons) == 1


def test_query_by_name_returns_candidates_without_merging():
    ledger = Ledger()
    a = PersonRecord(person_id="p-a", name="小林", role="supporting", path_scope="root/a")
    b = PersonRecord(person_id="p-b", name="小林", role="supporting", path_scope="root/b")
    ledger.persons.extend([a, b])
    registry = CharacterRegistry(ledger)

    assert {p.person_id for p in registry.query_by_name("小林")} == {"p-a", "p-b"}
    assert registry.query_by_name("小林", "root/a") == [a]
    assert registry.query_by_name("小林", "root/b") == [b]


def test_character_profile_exposes_v2c_uncertainty_fields():
    person = PersonRecord(
        person_id="character-1",
        name="周宁",
        role="supporting",
        appearance=AppearanceProfile(
            unresolved_descriptors=["清冷"],
            inferred_fields=["clothing"],
            inference_notes={"clothing": "等待用户确认"},
        ),
    )
    profile = person.to_character_profile()

    assert profile["characterId"] == "character-1"
    assert profile["unresolvedDescriptors"] == ["清冷"]
    assert profile["inferredFields"] == ["clothing"]
    assert profile["inferenceNotes"]["clothing"] == "等待用户确认"


def test_identity_index_exposes_sibling_identity_without_leaking_relationship_or_appearance():
    ledger = Ledger()
    sibling = PersonRecord(
        person_id="character-sibling",
        name="母亲",
        role="supporting",
        identity_hint="主角的母亲",
        relationships={"protagonist": "母亲"},
        appearance=AppearanceProfile(distinctive_features=["手腕戴旧玉镯"]),
        path_scope="root/a",
        path_scopes=["root/a"],
    )
    ledger.persons.append(sibling)

    index = ledger.person_identity_index("root/b")
    assert index[0]["characterId"] == "character-sibling"
    assert index[0]["visibleOnPath"] is False
    assert index[0]["relationshipToProtagonist"] == ""
    assert index[0]["appearanceHints"] == []


def test_same_path_named_supporting_character_reuses_existing_id():
    ledger = Ledger()
    ledger.persons.append(
        PersonRecord(
            person_id="p-8693ca7934",
            name="顾屿",
            role="配角",
            gender="男",
            identity="同校学生",
            path_scope="root",
            path_scopes=["root"],
        )
    )
    registry = CharacterRegistry(ledger)
    card = _card(
        "顾屿",
        identity="同校学生，篮球队替补，打小前锋",
        relation="",
        features=[],
        source_post="post-1",
        node="node-3",
        path="root/c1/c2",
        evidence="顾屿拧开水瓶。",
    )
    registered = registry.register(card, path_id="root/c1/c2")
    assert registered.person_id == "p-8693ca7934"
    assert len([p for p in ledger.persons if p.name == "顾屿"]) == 1
