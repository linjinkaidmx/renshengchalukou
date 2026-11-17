import copy
import json
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "scripts"))
import story_weaver as sw


FIXTURE = json.loads((SKILL_ROOT / "tests" / "fixtures" / "synthetic_route.json").read_text(encoding="utf-8"))
INTENT = FIXTURE["intent"]
CATALOG = FIXTURE["catalog"]


def fact(fid, domain, attribute, value, start="2025-01", end=None, transition=None,
         subject_scope="protagonist", certainty="explicit", context=None, required=False):
    result = {
        "fact_id": fid,
        "subject_scope": subject_scope,
        "origin_source_fact_id": "SF-" + fid if subject_scope == "protagonist" else None,
        "domain": domain,
        "attribute": attribute,
        "value": value,
        "certainty": certainty,
        "valid_time": {"from": start, "to": end or start},
        "required": required,
    }
    if transition:
        result["transition_evidence"] = transition
    if context:
        result["context"] = context
    return result


def bible_with(*facts, gender="no_preference"):
    return {
        "intent": {"protagonist_gender_preference": gender, "excluded_event_tags": [], "excluded_character_tags": []},
        "facts": list(facts),
        "protagonist_anchor": {"narrative_person": "first_person", "name": None, "gender": None, "age": None},
    }


class IntentTests(unittest.TestCase):
    def test_four_fixed_questions_build_intent(self):
        answers = json.loads((SKILL_ROOT / "tests" / "fixtures" / "demo-answers.json").read_text(encoding="utf-8"))
        intent = sw.build_intent_from_answers(answers)
        self.assertEqual(intent["topic_tags"], ["career_change"])
        self.assertEqual(intent["duration_tier"], "quick")
        self.assertEqual(intent["target_minutes"], [3, 4])
        self.assertEqual(intent["target_decisions"], [2, 3])
        self.assertEqual(intent["genre_tags"], ["realistic_choice"])

    def test_fourth_question_can_be_skipped_and_defaults_to_unlimited(self):
        answers = json.loads((SKILL_ROOT / "tests" / "fixtures" / "demo-answers.json").read_text(encoding="utf-8"))
        answers.pop("restrictions")
        intent = sw.build_intent_from_answers(answers)
        self.assertEqual(intent["protagonist_gender_preference"], "no_preference")
        self.assertEqual(intent["required_character_tags"], [])
        self.assertEqual(intent["excluded_character_tags"], [])
        self.assertEqual(intent["required_event_tags"], [])
        self.assertEqual(intent["excluded_event_tags"], [])

    def test_free_text_is_rejected(self):
        answers = json.loads((SKILL_ROOT / "tests" / "fixtures" / "demo-answers.json").read_text(encoding="utf-8"))
        answers["restrictions"]["custom_text"] = "我希望主角是某某"
        with self.assertRaises(ValueError):
            sw.build_intent_from_answers(answers)

    def test_unknown_option_is_rejected(self):
        bad = copy.deepcopy(INTENT)
        bad["topic_tags"] = ["我想创业"]
        with self.assertRaises(ValueError):
            sw.validate_intent(bad)

    def test_unknown_intent_field_is_rejected(self):
        bad = copy.deepcopy(INTENT)
        bad["user_notes"] = "我希望故事发生在我的现实生活里"
        with self.assertRaises(ValueError):
            sw.validate_intent(bad)

    def test_v3_intent_example_tags_are_supported(self):
        example = {
            "entry_mode":"guided", "topic_tags":["career","family"],
            "genre_tags":["comeback","realistic_choice"], "duration_tier":"standard",
            "target_minutes":[10,15], "target_decisions":[4,5],
            "protagonist_gender_preference":"no_preference",
            "required_character_tags":[], "excluded_character_tags":[],
            "required_event_tags":["career_failure"], "excluded_event_tags":["death","violence"]
        }
        self.assertEqual(sw.validate_intent(example)["required_event_tags"], ["career_failure"])

    def test_exactly_four_cards_are_required(self):
        answers = json.loads((SKILL_ROOT / "tests" / "fixtures" / "demo-answers.json").read_text(encoding="utf-8"))
        answers.pop("genre")
        with self.assertRaises(ValueError):
            sw.build_intent_from_answers(answers)

    def test_all_cards_disable_free_input(self):
        cards = sw.build_cards(demo=True)["cards"]
        self.assertEqual(len(cards), 4)
        self.assertTrue(all(card.get("allow_custom_input") is False for card in cards))
        self.assertTrue(all(card.get("required") is True for card in cards[:3]))
        self.assertFalse(cards[3].get("required"))
        self.assertTrue(cards[3].get("allow_skip"))
        self.assertTrue(all(card.get("allow_skip") is False for card in cards[:3]))
        self.assertNotIn("text", [card["type"] for card in cards])
        self.assertTrue(all(card.get("type") in {"single", "multiple"} for card in cards))


class RetrievalTests(unittest.TestCase):
    def test_search_queries_are_story_oriented(self):
        queries = sw.build_queries(INTENT)
        self.assertTrue(queries)
        self.assertTrue(all(any(x in q for x in ("真实经历", "亲身经历", "经历")) for q in queries))

    def test_secondary_topic_and_genre_are_soft_preferences(self):
        intent = copy.deepcopy(INTENT)
        intent["topic_tags"] = ["career_change", "family"]
        intent["genre_tags"] = ["mystery"]
        fragment = copy.deepcopy(CATALOG["fragments"][1])
        ok, reasons = sw.fragment_matches_intent(fragment, intent)
        self.assertTrue(ok)
        self.assertEqual(reasons, [])
        self.assertEqual(sw.fragment_preference_score(fragment, intent), 4)

    def test_summary_is_not_classified_as_full_story(self):
        result = sw.score_story("我后来辞职了。", full_text_status="summary_only")
        self.assertFalse(result["is_story"])
        self.assertEqual(result["classification"], "preliminary_only")

    def test_full_first_person_timeline_story_can_pass_signal_filter(self):
        text = (
            "我毕业后拿到一份工作，最初一直犹豫。后来我决定离开家乡，搬到外地入职。"
            "第一个月房租很高，没想到积蓄下降得很快。于是我连续三个月记录支出，调整预算。"
            "最终工作逐渐稳定，我也积累了新的项目经验。"
        ) * 4
        result = sw.score_story(text, full_text_status="full")
        self.assertTrue(result["is_story"])
        self.assertEqual(result["classification"], "story")

    def test_zhihu_candidate_is_not_playable_without_full_text_and_approval(self):
        source = {
            "source_type": "zhihu", "content_id": "123", "url": "https://www.zhihu.com/answer/123",
            "full_text_status": "summary_only", "source_verified": False,
            "author_permission_status": "pending", "human_review_status": "pending",
            "privacy_review_status": "pending", "publish_status": "draft",
            "evidence_anchors": [],
        }
        eligible, reasons = sw.source_is_eligible(source, "production")
        self.assertFalse(eligible)
        self.assertGreaterEqual(len(reasons), 5)

    def test_test_fixture_never_passes_production_gate(self):
        source = CATALOG["sources"][0]
        self.assertFalse(sw.source_is_eligible(source, "production")[0])
        self.assertTrue(sw.source_is_eligible(source, "test")[0])

    def test_fully_approved_zhihu_source_passes_gate(self):
        source = {
            "source_type":"zhihu", "content_id":"123", "url":"https://www.zhihu.com/answer/123",
            "full_text_status":"full", "full_text":"完整原文正文", "source_verified":True,
            "author_permission_status":"granted", "human_review_status":"approved",
            "privacy_review_status":"approved", "publish_status":"published",
            "authorization_evidence_ref":"AUTH-REC-123", "human_review_record_id":"REV-123",
            "privacy_review_record_id":"PRIV-123", "withdrawn":False,
            "evidence_anchors":[{"paragraph_index":1,"char_start":0,"char_end":10}]
        }
        self.assertTrue(sw.source_is_eligible(source, "production")[0])
        source["authorization_evidence_ref"] = None
        self.assertFalse(sw.source_is_eligible(source, "production")[0])

    def test_empty_approved_catalog_exposes_no_playable_topic(self):
        empty = {"sources": [], "fragments": []}
        cards = sw.build_cards(empty)
        self.assertFalse(cards["playable_opening_available"])
        self.assertEqual(cards["cards"][0]["options"], [])
        self.assertEqual(cards["cards"][2]["options"], [])

    def test_production_topics_require_two_eligible_opening_actions_and_show_random(self):
        catalog = copy.deepcopy(CATALOG)
        source_map = {}
        for index, source in enumerate(catalog["sources"], 1):
            old_id = source["source_id"]
            new_id = f"ZH:{index}"
            source_map[old_id] = new_id
            source.update({
                "source_id": new_id, "source_type": "zhihu", "test_only": False,
                "content_id": str(1000 + index), "url": f"https://www.zhihu.com/answer/{1000 + index}",
                "full_text": "完整读取的知乎原文正文" * 20, "full_text_status": "full",
                "source_verified": True, "author_permission_status": "granted",
                "authorization_evidence_ref": f"AUTH-{index}",
                "human_review_status": "approved", "human_review_record_id": f"REV-{index}",
                "privacy_review_status": "approved", "privacy_review_record_id": f"PRIV-{index}",
                "publish_status": "published", "withdrawn": False,
                "evidence_anchors": [{"paragraph_index": 0, "char_start": 0, "char_end": 20, "quote_hash": f"HASH-{index}"}],
            })
        for fragment in catalog["fragments"]:
            fragment["source_id"] = source_map[fragment["source_id"]]
            fragment["human_review_status"] = "approved"
            fragment["fragment_review_record_id"] = "FRAG-REV-" + fragment["fragment_id"]
            fragment["publish_status"] = "published"
            fragment["evidence_anchor"] = {"paragraph_index": 0, "char_start": 0, "char_end": 20, "quote_hash": "FRAG-HASH"}
        cards = sw.build_cards(catalog)
        self.assertTrue(cards["playable_opening_available"])
        self.assertIn("random", [x["id"] for x in cards["cards"][0]["options"]])
        self.assertIn("unlimited", [x["id"] for x in cards["cards"][2]["options"]])
        self.assertTrue(all("url" not in x for x in cards["cards"][0]["options"]))

        # If only one of the opening actions still has a publishable child, hide the topic.
        pending = copy.deepcopy(catalog)
        f003 = next(x for x in pending["fragments"] if x["fragment_id"] == "F003")
        f004 = next(x for x in pending["fragments"] if x["fragment_id"] == "F004")
        f003["human_review_status"] = "pending"
        f004["human_review_status"] = "pending"
        cards2 = sw.build_cards(pending)
        self.assertFalse(cards2["playable_opening_available"])
        self.assertEqual(cards2["cards"][0]["options"], [])


class ConsistencyTests(unittest.TestCase):
    def test_orphan_does_not_mean_no_other_relatives(self):
        existing = fact("P1", "family", "parents_status", "deceased")
        candidate = fact("P2", "family", "grandmother_alive", True)
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertTrue(result["compatible"])
        self.assertEqual(result["findings"], [])

    def test_same_parent_relation_same_time_is_hard_conflict(self):
        existing = fact("P1", "family", "mother_alive", True)
        candidate = fact("P2", "family", "mother_alive", False)
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "HARD_CONFLICT")
        self.assertTrue(result["blocking"])

    def test_gender_dependency_mismatch_is_hard_conflict(self):
        bible = bible_with(gender="female")
        fragment = {
            "fragment_id": "GENDER-1", "protagonist_facts": [],
            "gender_dependency": True, "source_author_gender": "male",
        }
        result = sw.check_candidate_consistency(bible, fragment)
        self.assertEqual(result["findings"][0]["status"], "HARD_CONFLICT")

    def test_gender_dependent_event_with_unspecified_protagonist_needs_review(self):
        bible = bible_with(gender="no_preference")
        fragment = {
            "fragment_id": "GENDER-2", "protagonist_facts": [],
            "gender_dependency": True, "source_author_gender": "female",
        }
        result = sw.check_candidate_consistency(bible, fragment)
        self.assertEqual(result["findings"][0]["status"], "NEEDS_REVIEW")
        self.assertTrue(result["blocking"])

    def test_intent_gender_sets_story_protagonist_not_player_identity(self):
        data = copy.deepcopy(CATALOG)
        intent = copy.deepcopy(INTENT)
        intent["protagonist_gender_preference"] = "female"
        tree = sw.build_branch_tree(data, "F001", intent, "test", 2)
        anchor = tree["nodes"][tree["root_node_id"]]["state_after"]["protagonist_anchor"]
        self.assertEqual(anchor["gender"], "female")

    def test_author_gender_is_not_copied_to_protagonist_when_not_relevant(self):
        tree = sw.build_branch_tree(CATALOG, "F001", INTENT, "test", 4)
        root = tree["nodes"][tree["root_node_id"]]
        self.assertIsNone(root["state_after"]["protagonist_anchor"]["gender"])
        female_author_node = next(n for n in tree["nodes"].values() if n["fragment_id"] == "F003")
        self.assertEqual(female_author_node["source_ref"]["author_name"], "合成作者乙")
        self.assertFalse(female_author_node["source_ref"]["source_author_is_protagonist"])
        self.assertIsNone(female_author_node["state_after"]["protagonist_anchor"]["gender"])

    def test_timeline_change_with_evidence_is_valid_transition(self):
        existing = fact("P1", "career", "employment_status", "offer_received", "2025-01")
        candidate = fact("P2", "career", "employment_status", "employed", "2025-02", transition="EV-ACCEPTED")
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "VALID_TRANSITION")
        self.assertFalse(result["blocking"])

    def test_timeline_change_without_evidence_needs_review(self):
        existing = fact("P1", "career", "employment_status", "unemployed", "2025-01")
        candidate = fact("P2", "career", "employment_status", "employed", "2025-02")
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "NEEDS_REVIEW")
        self.assertTrue(result["blocking"])

    def test_career_location_overlap_is_hard_conflict(self):
        existing = fact("P1", "career", "full_time_work_city", "Beijing", "2025-01", "2025-12")
        candidate = fact("P2", "career", "full_time_work_city", "Shanghai", "2025-06", "2025-10")
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "HARD_CONFLICT")

    def test_education_timeline_overlap_is_hard_conflict(self):
        existing = fact("P1", "education", "education_status", "new_graduate", "2025-01", "2025-12")
        candidate = fact("P2", "education", "education_status", "still_in_first_year", "2025-06", "2025-12")
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "HARD_CONFLICT")

    def test_resource_conflict_is_hard_and_unexplained_change_needs_review(self):
        existing = fact("P1", "resources", "available_funds", 0, "2025-01", "2025-01")
        simultaneous = fact("P2", "resources", "available_funds", 100000, "2025-01", "2025-01")
        hard = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [simultaneous]})
        self.assertEqual(hard["findings"][0]["status"], "HARD_CONFLICT")
        later = fact("P3", "resources", "available_funds", 100000, "2025-06", "2025-06")
        review = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [later]})
        self.assertEqual(review["findings"][0]["status"], "NEEDS_REVIEW")

    def test_health_conflict_is_hard(self):
        existing = fact("P1", "health", "condition_status", "active", "2025-01", "2025-12")
        candidate = fact("P2", "health", "condition_status", "no_condition", "2025-06", "2025-08")
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "HARD_CONFLICT")

    def test_personality_context_is_not_automatically_a_conflict(self):
        existing = fact("P1", "personality", "stable_trait", "outgoing", "2024-01", "2025-12")
        candidate = fact("P2", "personality", "situational_behavior", "withdrawn", "2025-06", "2025-06", context="grief")
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "CONTEXTUAL_DIFFERENCE")
        self.assertFalse(result["blocking"])

    def test_personality_change_with_event_is_valid_transition(self):
        existing = fact("P1", "personality", "stable_trait", "outgoing", "2023-01", "2023-12")
        candidate = fact("P2", "personality", "stable_trait", "reserved", "2025-01", "2025-12", transition="EV-LIFE-CHANGE")
        result = sw.check_candidate_consistency(bible_with(existing), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "VALID_TRANSITION")

    def test_unknown_fact_is_not_inferred(self):
        candidate = fact("P2", "health", "condition_status", None, certainty="unknown")
        result = sw.check_candidate_consistency(bible_with(), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "UNKNOWN")
        self.assertFalse(result["blocking"])

    def test_model_inference_cannot_become_an_established_fact(self):
        candidate = fact("P4", "resources", "available_funds", 50000)
        candidate["fact_origin_type"] = "model_inference"
        result = sw.check_candidate_consistency(bible_with(), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "NEEDS_REVIEW")
        self.assertTrue(result["blocking"])

    def test_source_author_fact_cannot_be_promoted_to_protagonist(self):
        candidate = fact("P2", "identity", "age", 32, subject_scope="source_author")
        result = sw.check_candidate_consistency(bible_with(), {"fragment_id": "F", "protagonist_facts": [candidate]})
        self.assertEqual(result["findings"][0]["status"], "NEEDS_REVIEW")
        self.assertTrue(result["blocking"])

    def test_protagonist_fact_without_source_fact_link_is_blocked(self):
        candidate = fact("P3", "career", "employment_status", "employed")
        candidate["origin_source_fact_id"] = "SF-NOT-IN-POST"
        fragment = copy.deepcopy(CATALOG["fragments"][0])
        fragment["protagonist_facts"] = [candidate]
        ok, reasons = sw.fragment_is_eligible(fragment, {s["source_id"]: s for s in CATALOG["sources"]}, "test")
        self.assertFalse(ok)
        self.assertTrue(any("原帖事实编号" in x for x in reasons))


class BranchTreeTests(unittest.TestCase):
    def setUp(self):
        self.tree = sw.build_branch_tree(CATALOG, "F001", INTENT, "test", max_depth=4)

    def test_every_visible_choice_has_a_real_child(self):
        for node in self.tree["nodes"].values():
            if node["status"] == "ready":
                self.assertGreaterEqual(len(node["choices"]), 2)
                self.assertLessEqual(len(node["choices"]), 3)
                for choice in node["choices"]:
                    self.assertTrue(choice["next_node_ids"])
                    for child_id in choice["next_node_ids"]:
                        self.assertIn(child_id, self.tree["nodes"])

    def test_complete_three_choice_route_and_ending(self):
        tree = self.tree
        for choice_id in ("c_relocate", "c_budget", "c_continue"):
            tree = sw.choose_branch(tree, choice_id)
        current = tree["nodes"][tree["current_node_id"]]
        self.assertEqual(current["fragment_id"], "F011")
        self.assertEqual(current["status"], "ending")
        active = next(p for p in tree["playthroughs"] if p["playthrough_id"] == tree["active_playthrough_id"])
        self.assertEqual(len(active["path"]), 4)
        self.assertEqual(active["status"], "completed")
        self.assertEqual(len(tree["nodes"][tree["current_node_id"]]["source_ref"]["evidence_anchor"].keys()) > 0, True)

    def test_unselected_branches_are_retained_and_replayable(self):
        original_ids = set(self.tree["nodes"])
        tree = self.tree
        tree = sw.choose_branch(tree, "c_relocate")
        tree = sw.choose_branch(tree, "c_budget")
        tree = sw.choose_branch(tree, "c_continue")
        replay = sw.start_replay(tree)
        self.assertEqual(set(replay["nodes"]), original_ids)
        self.assertEqual(replay["active_playthrough_id"], "playthrough-2")
        root = replay["nodes"][replay["current_node_id"]]
        stay = next(c for c in root["choices"] if c["id"] == "c_stay")
        self.assertTrue(stay["next_node_ids"])
        replay = sw.choose_branch(replay, "c_stay")
        self.assertEqual(replay["nodes"][replay["current_node_id"]]["fragment_id"], "F003")

    def test_opening_confirmation_replace_and_retune_are_preset_only(self):
        confirmed = sw.handle_opening_confirmation("confirm", ["F001", "F020"], "F001")
        self.assertEqual(confirmed["selected_opening_id"], "F001")
        replaced = sw.handle_opening_confirmation("replace", ["F001", "F020"], "F001")
        self.assertEqual(replaced["alternative_opening_ids"], ["F020"])
        retuned = sw.handle_opening_confirmation("retune", ["F001"], "F001")
        self.assertEqual(retuned["status"], "reselect_intent")
        self.assertFalse(retuned["allow_free_text"])

    def test_resume_restores_current_node_and_choices(self):
        tree = sw.choose_branch(self.tree, "c_relocate")
        state = sw.resume_playthrough(tree)
        self.assertEqual(state["current_node"]["fragment_id"], "F002")
        self.assertEqual(state["active_path"], next(p["path"] for p in tree["playthroughs"] if p["playthrough_id"] == "playthrough-1"))
        self.assertTrue(state["can_continue"])

    def test_playthrough_report_sources_only_include_visited_route(self):
        tree = self.tree
        for choice_id in ("c_relocate", "c_budget", "c_continue"):
            tree = sw.choose_branch(tree, choice_id)
        sources = sw.playthrough_sources(tree)
        self.assertEqual({x["source_id"] for x in sources}, {"SYN-A", "SYN-B"})
        self.assertEqual(len(sources), 2)

    def test_nodes_store_parent_link_and_state_delta(self):
        root_id = self.tree["root_node_id"]
        root = self.tree["nodes"][root_id]
        self.assertIsNone(root["parent_node_id"])
        self.assertIn("state_delta", root)
        child_id = root["choices"][0]["next_node_ids"][0]
        child = self.tree["nodes"][child_id]
        self.assertEqual(child["parent_node_id"], root_id)
        self.assertIn("state_delta", child)

    def test_custom_choice_is_not_available(self):
        with self.assertRaises(ValueError):
            sw.choose_branch(self.tree, "custom")

    def test_opening_must_be_explicitly_marked(self):
        with self.assertRaises(ValueError):
            sw.build_branch_tree(CATALOG, "F002", INTENT, "test", max_depth=2)

    def test_same_followup_cannot_be_used_to_fake_two_choices(self):
        altered = copy.deepcopy(CATALOG)
        root = next(f for f in altered["fragments"] if f["fragment_id"] == "F001")
        root["next_candidates"]["c_stay"] = ["F002"]
        tree = sw.build_branch_tree(altered, "F001", INTENT, "test", max_depth=4)
        root_node = tree["nodes"][tree["root_node_id"]]
        child_fragments = [tree["nodes"][c["next_node_ids"][0]]["fragment_id"] for c in root_node["choices"]]
        self.assertEqual(len(root_node["choices"]), 2)
        self.assertEqual(len(set(child_fragments)), 2)

    def test_source_author_identity_does_not_become_protagonist(self):
        node = next(n for n in self.tree["nodes"].values() if n["fragment_id"] == "F005")
        self.assertEqual(node["source_ref"]["author_name"], "合成作者乙")
        self.assertFalse(node["source_ref"]["source_author_is_protagonist"])
        self.assertIsNone(node["state_after"]["protagonist_anchor"]["gender"])
        self.assertTrue(all(n["source_ref"]["source_id"] and n["source_ref"]["evidence_anchor"] for n in self.tree["nodes"].values()))

    def test_branch_ledger_compares_against_all_prior_fragments(self):
        node = next(n for n in self.tree["nodes"].values() if n["fragment_id"] == "F005")
        prior = node["state_before"]["visited_fragment_ids"]
        self.assertIn("F001", prior)
        self.assertIn("F002", prior)
        ledger_entry = next(x for x in self.tree["consistency_ledger"] if x["fragment_id"] == "F005")
        self.assertEqual(set(ledger_entry["checked_against_fragment_ids"]), {"F001", "F002"})

    def test_story_bible_keeps_required_fact_domains(self):
        family_node = next(n for n in self.tree["nodes"].values() if n["fragment_id"] == "F003")
        family_bible = family_node["state_after"]
        self.assertEqual(len(family_bible["relationships"]), 2)
        budget_node = next(n for n in self.tree["nodes"].values() if n["fragment_id"] == "F005")
        budget_bible = budget_node["state_after"]
        self.assertGreaterEqual(len(budget_bible["education_career"]), 3)
        self.assertEqual(len(budget_bible["resources"]), 2)
        self.assertTrue(budget_bible["timeline"])
        self.assertIn("personality", budget_bible)
        self.assertIn("health", budget_bible)
        self.assertIn("locations", budget_bible)
        self.assertIn("stable_identity_fact_ids", budget_bible["protagonist_anchor"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
