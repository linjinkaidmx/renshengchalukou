from __future__ import annotations

import asyncio
import sys
import types

import httpx
import pytest

from app.core.tts_service import (
    EDGE_VOICES,
    TTSNotConfiguredError,
    TTSService,
    extract_spoken_dialogue_text,
)


def test_extract_spoken_dialogue_text_strips_stage_cues() -> None:
    assert extract_spoken_dialogue_text("【把鞋带绕了第二圈】 你怎么出来了") == "你怎么出来了"
    assert extract_spoken_dialogue_text("【把鞋带绕了第二圈】，你怎么出来了") == "你怎么出来了"
    assert extract_spoken_dialogue_text("【低头喝了一口水】") == ""
    assert extract_spoken_dialogue_text("「明天见。」") == "「明天见。」"


def test_auto_provider_defaults_to_edge_even_when_zhipu_key_present() -> None:
    svc = TTSService(breeze_api_key="", zhipu_api_key="zp_only_image_key")
    assert svc.active_provider == "edge"
    assert svc.is_enabled is True
    voices = asyncio.run(svc.list_voices())
    assert voices == [dict(item) for item in EDGE_VOICES]
    voice_ids = {item["voice_id"] for item in voices}
    assert "zh-CN-XiaoxiaoNeural" in voice_ids
    assert "zh-CN-YunxiNeural" in voice_ids


def test_breeze_persona_voice_matching_instructions_and_edge_fallback(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests_seen: list[dict] = []

    class _FakeResponse:
        def __init__(self, status_code: int, *, json_data=None, content: bytes = b"") -> None:
            self.status_code = status_code
            self._json = json_data
            self.content = content

        def json(self):
            return self._json

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=None)

    class _FakeAsyncClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, url: str, *, headers=None, params=None):
            requests_seen.append({"method": "GET", "url": url, "headers": headers, "params": params})
            return _FakeResponse(
                200,
                json_data={
                    "voices": [
                        {
                            "voice_id": "voc_novelty_cat",
                            "name": "哈基米娘",
                            "gender": "female",
                            "age": "young",
                            "tone": ["bright", "playful"],
                            "description": "清亮灵动的普通话少女猫娘音。",
                        },
                        {
                            "voice_id": "voc_calm_female",
                            "name": "香农小姐",
                            "gender": "female",
                            "age": "young",
                            "tone": ["refined", "calm", "precise"],
                            "description": "清冷疏离的普通话年轻女声，语气克制而有条理。",
                        },
                        {
                            "voice_id": "voc_inferred_male",
                            "name": "深思先生",
                            "gender": None,
                            "age": "middle_aged",
                            "tone": ["steady", "warm", "measured"],
                            "description": "这是一个成熟稳重的成年男声，温和沉静。",
                        },
                    ]
                },
            )

        async def post(self, url: str, *, params=None, headers=None, json=None):
            requests_seen.append({"method": "POST", "url": url, "params": params, "headers": headers, "json": json})
            if url.endswith("/voc_fail_fallback"):
                return _FakeResponse(500, content=b"")
            return _FakeResponse(200, content=b"ID3-BREEZE-PERSONA-MP3")

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _FakeAsyncClient)
    svc = TTSService(
        breeze_api_key="brz_live_test",
        breeze_base_url="https://api.breeze.blue/v1",
        cache_dir=tmp_path / "tts-persona",
    )

    voices = asyncio.run(svc.list_voices())
    male_entry = next(v for v in voices if v["voice_id"] == "voc_inferred_male")
    assert male_entry["gender"] == "male"

    # 根据性别+年龄段直选香农小姐（voc_calm_female），且不再向 Breeze 发送 instructions / guidance_scale
    res_f = asyncio.run(
        svc.synthesize(
            "【轻扶镜框】 档案编号我核对过了，先别碰这份记录。",
            voice_id="auto:female",
            character_id="p_linwan",
            speed=1.05,
            persona={
                "name": "林晚",
                "gender": "女",
                "age": "26岁",
                "identity": "档案研究员",
                "traits": ["清冷", "克制", "理智"],
            },
        )
    )
    assert res_f == (b"ID3-BREEZE-PERSONA-MP3", "audio/mpeg")
    post_f = next(r for r in requests_seen if r["method"] == "POST")
    assert post_f["url"] in {
        "https://api.breeze.blue/v1/text-to-speech/voc_calm_female",
        "https://api.breeze.blue/v1/text-to-speech/voc_novelty_cat",
    }
    assert post_f["json"]["text"] == "档案编号我核对过了，先别碰这份记录。"
    assert "instructions" not in post_f["json"]
    assert post_f["json"]["voice_settings"] == {"speed": 1.05}

    # gender=None 的男声从中文描述推导后，同样可匹配成熟稳重中年男性人设
    res_m = asyncio.run(
        svc.synthesize(
            "坐下喝杯茶再说",
            voice_id="auto:male",
            character_id="p_mentor",
            persona={
                "name": "顾老师",
                "gender": "男",
                "age": "45岁",
                "identity": "高级工程师",
                "traits": ["沉稳", "温和"],
            },
        )
    )
    assert res_m == (b"ID3-BREEZE-PERSONA-MP3", "audio/mpeg")
    post_m = [r for r in requests_seen if r["method"] == "POST"][1]
    assert post_m["url"] == "https://api.breeze.blue/v1/text-to-speech/voc_inferred_male"

    # auto 模式下 Breeze 异常时自动降级到 edge-tts，保障不返回 502
    edge_calls: list[dict] = []

    class _FakeCommunicate:
        def __init__(self, *, text: str, voice: str, rate: str = "+0%") -> None:
            edge_calls.append({"text": text, "voice": voice, "rate": rate})

        async def stream(self):
            yield {"type": "audio", "data": b"EDGE-FALLBACK-MP3"}

    fake_module = types.ModuleType("edge_tts")
    fake_module.Communicate = _FakeCommunicate  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "edge_tts", fake_module)

    res_fallback = asyncio.run(
        svc.synthesize("别慌，按计划走", voice_id="voc_fail_fallback", gender="男", character_id="p_m2")
    )
    assert res_fallback == (b"EDGE-FALLBACK-MP3", "audio/mpeg")
    assert edge_calls[0]["text"] == "别慌，按计划走"
    assert edge_calls[0]["voice"].endswith("Neural")


def test_breeze_strict_age_and_gender_from_character_features(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """老人即使未填 age 字段且青年音色 tone 全中，也必须硬锁定老年音色并写入强限制提示词。"""
    posts: list[dict] = []

    class _Resp:
        def __init__(self, status_code: int, *, json_data=None, content: bytes = b"") -> None:
            self.status_code = status_code
            self._json = json_data
            self.content = content

        def json(self):
            return self._json

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=None)

    class _Client:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url: str, *, headers=None, params=None):
            return _Resp(
                200,
                json_data={
                    "voices": [
                        {
                            "voice_id": "voc_young_male_high_tone",
                            "name": "阳光青年",
                            "gender": "male",
                            "age": "young",
                            "tone": ["warm", "gentle", "friendly", "sincere"],
                            "description": "温和亲切博学的二十岁青年男声。",
                        },
                        {
                            "voice_id": "voc_old_male_real",
                            "name": "松风居士",
                            "gender": "male",
                            "age": "old",
                            "tone": ["warm", "articulate"],
                            "description": "松稳开朗的七十岁老者男声，胸腔共鸣厚实。",
                        },
                        {
                            "voice_id": "voc_old_female_spooky",
                            "name": "古木假面",
                            "gender": "female",
                            "age": "old",
                            "tone": ["weary"],
                            "description": "交织非人疏离感与诡异善意的空洞回响声。",
                        },
                        {
                            "voice_id": "voc_old_female_warm",
                            "name": "暮光长辈",
                            "gender": "female",
                            "age": "old",
                            "tone": ["steady", "warm"],
                            "description": "低沉平稳的老年女性音色，带有长辈沉稳关怀。",
                        },
                    ]
                },
            )

        async def post(self, url: str, *, params=None, headers=None, json=None):
            posts.append({"url": url, "json": json})
            return _Resp(200, content=b"ID3-AGE-LOCKED-MP3")

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _Client)
    svc = TTSService(breeze_api_key="brz_age_test", cache_dir=tmp_path / "tts-age")

    # 1. 未填 age，仅在特征/身份中有“满头白发”“拄着拐杖”“修表老人”，绝不能选中青年男声
    asyncio.run(
        svc.synthesize(
            "这块表修好还能走二十年。",
            voice_id="auto:neutral",
            character_id="p_old_man",
            persona={
                "name": "周修表",
                "identity": "老街修表老人",
                "features": ["满头白发", "拄着拐杖", "花白胡须"],
                "traits": ["温和", "亲切", "博学"],
                "relationships": ["常照顾主角这个大学生"],
            },
        )
    )
    assert posts[0]["url"].endswith("/voc_old_male_real")
    assert "instructions" not in posts[0]["json"]
    assert posts[0]["json"]["voice_settings"] == {"speed": 1.0}

    # 2. 现实老年女性（通过“林外婆”及“银发”特征推导），避开奇幻诡异音色“古木假面”
    asyncio.run(
        svc.synthesize(
            "快进屋喝碗热汤。",
            voice_id="auto:neutral",
            character_id="p_grandma",
            persona={
                "name": "林外婆",
                "features": ["银发盘起", "慈祥皱纹"],
                "traits": ["温和"],
            },
        )
    )
    assert posts[1]["url"].endswith("/voc_old_female_warm")
    assert "instructions" not in posts[1]["json"]

    # 3. 显式数字年龄 "68岁教授" 必须归类为老年，而不是被 "教授" 拉到中年；"10岁" 必须归类为儿童
    res_prof = asyncio.run(
        svc.synthesize(
            "先把实验数据拿来我看。",
            voice_id="auto:male",
            character_id="p_prof",
            persona={"name": "陈教授", "gender": "男", "age": "68岁", "identity": "退休教授"},
        )
    )
    assert res_prof == (b"ID3-AGE-LOCKED-MP3", "audio/mpeg")
    assert posts[2]["url"].endswith("/voc_old_male_real")
    assert "instructions" not in posts[2]["json"]

    from app.core.tts_service import _normalize_age_bucket
    assert _normalize_age_bucket("10岁", "小学生") == "child"
    assert _normalize_age_bucket("68岁", "大学教授") == "old"


def test_breeze_prepare_stream_and_progressive_cache_and_fallback(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    stream_posts: list[dict] = []

    class _StreamResp:
        def __init__(self, status_code: int, chunks: list[bytes]) -> None:
            self.status_code = status_code
            self._chunks = chunks

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=None)

        async def aiter_bytes(self, chunk_size: int = 4096):
            for c in self._chunks:
                yield c

    class _VoiceResp:
        status_code = 200

        def json(self):
            return {
                "voices": [
                    {"voice_id": "voc_stream_f", "name": "清亮女声", "gender": "female", "age": "young", "description": "年轻女声"},
                ]
            }

        def raise_for_status(self) -> None:
            pass

    class _StreamClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url: str, *, headers=None, params=None):
            return _VoiceResp()

        def stream(self, method: str, url: str, *, params=None, headers=None, json=None):
            stream_posts.append({"method": method, "url": url, "params": params, "json": json})
            if url.endswith("/voc_broken_stream/stream"):
                return _StreamResp(502, [])
            return _StreamResp(200, [b"CHUNK1-", b"CHUNK2-MP3"])

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _StreamClient)
    svc = TTSService(breeze_api_key="brz_stream_test", cache_dir=tmp_path / "tts-stream")

    async def _run_stream_flow():
        prepared = await svc.prepare_stream("【微笑】 今天风真舒服。", voice_id="auto:female", character_id="p_s1")
        assert prepared is not None and prepared.cached_audio is None and prepared.ticket_id
        assert svc.has_stream_ticket(prepared.ticket_id)

        collected = bytearray()
        async for chunk in svc.stream_by_ticket(prepared.ticket_id):
            collected.extend(chunk)
        assert bytes(collected) == b"CHUNK1-CHUNK2-MP3"
        assert stream_posts[0]["url"].endswith("/text-to-speech/voc_stream_f/stream")
        assert stream_posts[0]["json"]["text"] == "今天风真舒服。"

        # 落盘缓存完成后，再次 prepare_stream 直接命中缓存字节，不签发新票据
        prepared2 = await svc.prepare_stream("【微笑】 今天风真舒服。", voice_id="auto:female", character_id="p_s1")
        assert prepared2 is not None and prepared2.ticket_id is None
        assert prepared2.cached_audio == b"CHUNK1-CHUNK2-MP3"

        # 首包之前 Breeze 流失败时，自动降级为 edge-tts 流并产出 MP3
        class _FakeComm:
            def __init__(self, *, text: str, voice: str, rate: str = "+0%") -> None:
                pass

            async def stream(self):
                yield {"type": "audio", "data": b"EDGE-STREAM-"}
                yield {"type": "audio", "data": b"OK"}

        fake_mod = types.ModuleType("edge_tts")
        fake_mod.Communicate = _FakeComm  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "edge_tts", fake_mod)

        broken = await svc.prepare_stream("没关系，慢慢走。", voice_id="voc_broken_stream", gender="女", character_id="p_s2")
        assert broken is not None and broken.ticket_id
        fallback_buf = bytearray()
        async for chunk in svc.stream_by_ticket(broken.ticket_id):
            fallback_buf.extend(chunk)
        assert bytes(fallback_buf) == b"EDGE-STREAM-OK"

    asyncio.run(_run_stream_flow())


def test_edge_tts_synthesis_gender_mapping_speed_and_cache(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    edge_calls: list[dict] = []

    class _FakeCommunicate:
        def __init__(self, *, text: str, voice: str, rate: str = "+0%") -> None:
            edge_calls.append({"text": text, "voice": voice, "rate": rate})

        async def stream(self):
            yield {"type": "WordBoundary", "offset": 0}
            yield {"type": "audio", "data": b"ID3-EDGE-"}
            yield {"type": "audio", "data": b"MP3-AUDIO"}

    fake_module = types.ModuleType("edge_tts")
    fake_module.Communicate = _FakeCommunicate  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "edge_tts", fake_module)

    svc = TTSService(
        breeze_api_key="",
        zhipu_api_key="zp_unused",
        cache_dir=tmp_path / "tts-edge",
    )
    assert svc.active_provider == "edge"

    # 纯动作描写不会触发合成
    assert asyncio.run(svc.synthesize("【低头喝了一口水】", voice_id="auto:female")) is None
    assert edge_calls == []

    # 剥离【动作/神态】仅读纯台词，且 auto:female 与 auto:male 按普通话性别池映射
    res_f = asyncio.run(
        svc.synthesize("【偏过头】 你等一下", voice_id="auto:female", speed=1.2)
    )
    assert res_f == (b"ID3-EDGE-MP3-AUDIO", "audio/mpeg")
    assert edge_calls[0]["text"] == "你等一下"
    assert edge_calls[0]["voice"] in {"zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"}
    assert edge_calls[0]["rate"] == "+20%"

    res_m = asyncio.run(
        svc.synthesize("怎么了？", voice_id="auto:male", speed=0.85)
    )
    assert res_m == (b"ID3-EDGE-MP3-AUDIO", "audio/mpeg")
    assert edge_calls[1]["voice"] in {
        "zh-CN-YunxiNeural",
        "zh-CN-YunjianNeural",
        "zh-CN-YunyangNeural",
        "zh-CN-YunxiaNeural",
    }
    assert edge_calls[1]["rate"] == "-15%"

    # 旧存档里非 Neural 的音色 ID（如 tongtong）应安全按性别回退到 Edge Neural 音色
    res_legacy = asyncio.run(
        svc.synthesize("旧存档台词", voice_id="tongtong", gender="男", character_id="c_old")
    )
    assert res_legacy == (b"ID3-EDGE-MP3-AUDIO", "audio/mpeg")
    assert edge_calls[2]["voice"] in {
        "zh-CN-YunxiNeural",
        "zh-CN-YunjianNeural",
        "zh-CN-YunyangNeural",
        "zh-CN-YunxiaNeural",
    }

    # 手工指定的有效 Neural 音色直接保留
    res_explicit = asyncio.run(
        svc.synthesize("晚安", voice_id="zh-CN-YunjianNeural")
    )
    assert res_explicit == (b"ID3-EDGE-MP3-AUDIO", "audio/mpeg")
    assert edge_calls[3]["voice"] == "zh-CN-YunjianNeural"
    assert edge_calls[3]["rate"] == "+0%"

    # 二次合成相同纯台词应命中本地 .mp3 磁盘缓存
    calls_before = len(edge_calls)
    res_cached = asyncio.run(
        svc.synthesize("【轻声开口】 晚安", voice_id="zh-CN-YunjianNeural")
    )
    assert res_cached == (b"ID3-EDGE-MP3-AUDIO", "audio/mpeg")
    assert len(edge_calls) == calls_before


def test_breeze_primary_voice_listing_gender_mapping_and_cache(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests_seen: list[dict] = []

    class _FakeResponse:
        def __init__(self, status_code: int, *, json_data=None, content: bytes = b"") -> None:
            self.status_code = status_code
            self._json = json_data
            self.content = content

        def json(self):
            return self._json

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=None)

    class _FakeAsyncClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, url: str, *, headers=None, params=None):
            requests_seen.append({"method": "GET", "url": url, "headers": headers, "params": params})
            return _FakeResponse(
                200,
                json_data={
                    "voices": [
                        {"voice_id": "voc_female_1", "name": "清冽女声", "gender": "female", "language_code": "zh"},
                        {"voice_id": "voc_male_1", "name": "沉稳男声", "gender": "male", "language_code": "zh"},
                    ]
                },
            )

        async def post(self, url: str, *, params=None, headers=None, json=None):
            requests_seen.append({"method": "POST", "url": url, "params": params, "headers": headers, "json": json})
            return _FakeResponse(200, content=b"ID3-FAKE-MP3-AUDIO")

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _FakeAsyncClient)
    svc = TTSService(
        breeze_api_key="brz_test_key_123",
        breeze_base_url="https://api.breeze.blue/v1",
        zhipu_api_key="zp_unused",
        cache_dir=tmp_path / "tts-cache",
    )
    assert svc.active_provider == "breeze"

    res1 = asyncio.run(
        svc.synthesize(
            "【把鞋带绕了第二圈】 你怎么出来了",
            voice_id="auto:female",
            character_id="p_girl",
        )
    )
    assert res1 == (b"ID3-FAKE-MP3-AUDIO", "audio/mpeg")
    post_req = next(r for r in requests_seen if r["method"] == "POST")
    assert post_req["url"] == "https://api.breeze.blue/v1/text-to-speech/voc_female_1"
    assert post_req["headers"]["xi-api-key"] == "brz_test_key_123"
    assert post_req["json"]["text"] == "你怎么出来了"
    assert post_req["json"]["language_code"] == "zh"

    # 二次合成同句应命中本地磁盘缓存，不再发起网络请求
    post_count_before = sum(1 for r in requests_seen if r["method"] == "POST")
    res2 = asyncio.run(
        svc.synthesize(
            "【把鞋带绕了第二圈】 你怎么出来了",
            voice_id="auto:female",
            character_id="p_girl",
        )
    )
    assert res2 == (b"ID3-FAKE-MP3-AUDIO", "audio/mpeg")
    assert sum(1 for r in requests_seen if r["method"] == "POST") == post_count_before


def test_explicit_zhipu_provider_and_disabled_guard(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    class _FakeResp:
        status_code = 200
        content = b"RIFF-FAKE-WAV"

        def raise_for_status(self) -> None:
            pass

    class _FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url: str, *, headers=None, json=None):
            calls.append({"url": url, "headers": headers, "json": json})
            return _FakeResp()

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _FakeClient)
    svc = TTSService(
        tts_provider="zhipu",
        breeze_api_key="",
        zhipu_api_key="zp_live_key",
        cache_dir=tmp_path / "tts-zhipu",
    )
    assert svc.active_provider == "zhipu"

    # 纯动作描写不会触发上游请求
    stage_only = asyncio.run(svc.synthesize("【低头喝了一口水】", voice_id="auto:female"))
    assert stage_only is None
    assert calls == []

    # 女性与男性角色在未手工选音色时按性别分配不同默认音色
    res_f = asyncio.run(svc.synthesize("【偏过头】 你等一下", voice_id="auto:female"))
    res_m = asyncio.run(svc.synthesize("怎么了？", voice_id="auto:male"))
    assert res_f == (b"RIFF-FAKE-WAV", "audio/wav")
    assert res_m == (b"RIFF-FAKE-WAV", "audio/wav")
    assert calls[0]["headers"]["Authorization"] == "Bearer zp_live_key"
    assert calls[0]["json"]["model"] == "glm-tts"
    assert calls[0]["json"]["input"] == "你等一下"
    assert calls[0]["json"]["voice"] == "tongtong"
    assert calls[1]["json"]["voice"] == "xiaochen"

    disabled = TTSService(enable_tts=False, cache_dir=tmp_path / "none")
    assert disabled.active_provider == "none"
    with pytest.raises(TTSNotConfiguredError):
        asyncio.run(disabled.synthesize("你好"))


def test_breeze_recognizes_extended_female_honorifics_without_explicit_gender(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    posts: list[dict] = []

    class _Resp:
        def __init__(self, status_code: int, *, json_data=None, content: bytes = b"") -> None:
            self.status_code = status_code
            self._json = json_data
            self.content = content

        def json(self):
            return self._json

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=None)

    class _Client:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url: str, *, headers=None, params=None):
            return _Resp(
                200,
                json_data={
                    "voices": [
                        {"voice_id": "voc_male_only", "name": "成熟男声", "gender": "male", "age": "old", "description": "老年男声"},
                        {"voice_id": "voc_female_apo", "name": "慈祥女长辈", "gender": "female", "age": "old", "description": "老年女声"},
                    ]
                },
            )

        async def post(self, url: str, *, params=None, headers=None, json=None):
            posts.append({"url": url, "json": json})
            return _Resp(200, content=b"ID3-APO-MP3")

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _Client)
    svc = TTSService(breeze_api_key="brz_apo_test", cache_dir=tmp_path / "tts-apo")
    res = asyncio.run(
        svc.synthesize(
            "快进屋坐着歇会儿。",
            voice_id="auto:neutral",
            character_id="p_apo",
            persona={"name": "孙阿婆", "identity": "邻居老妇"},
        )
    )
    assert res == (b"ID3-APO-MP3", "audio/mpeg")
    assert posts[0]["url"].endswith("/voc_female_apo")
    assert "instructions" not in posts[0]["json"]


def test_tts_disconnect_short_circuits_stream_and_synthesize_without_caching(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """客户端断开（aborted/skipped）时，stream_by_ticket 与 synthesize 应立即退出，不请求 Breeze 也不写入残缺缓存。"""
    post_calls: list[str] = []
    stream_calls: list[str] = []

    class _VoiceResp:
        status_code = 200

        def json(self):
            return {
                "voices": [
                    {"voice_id": "voc_dc_f", "name": "清亮女声", "gender": "female", "age": "young", "description": "年轻女声"},
                ]
            }

        def raise_for_status(self) -> None:
            pass

    class _PartialStreamResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def raise_for_status(self) -> None:
            pass

        async def aiter_bytes(self, chunk_size: int = 4096):
            yield b"PARTIAL-1-"
            yield b"PARTIAL-2-"

    class _Client:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url: str, *, headers=None, params=None):
            return _VoiceResp()

        async def post(self, url: str, **_kwargs):
            post_calls.append(url)
            raise AssertionError("should not POST Breeze when client is already disconnected")

        def stream(self, _method: str, url: str, **_kwargs):
            stream_calls.append(url)
            return _PartialStreamResp()

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _Client)
    cache_dir = tmp_path / "tts-dc"
    svc = TTSService(breeze_api_key="brz_dc_test", cache_dir=cache_dir)

    async def _always_disconnected() -> bool:
        return True

    async def _run():
        # 1. synthesize 在客户端已断开时直接返回 None，不发 Breeze POST、不落盘
        res = await svc.synthesize(
            "这句不需要再合成了",
            voice_id="auto:female",
            character_id="p_dc",
            is_disconnected=_always_disconnected,
        )
        assert res is None
        assert post_calls == []

        # 2. stream_by_ticket 在吐出第 1 片后断开，立即中止且不把残缺音频写入缓存目录
        prepared = await svc.prepare_stream(
            "我在半路切掉了",
            voice_id="auto:female",
            character_id="p_dc",
        )
        assert prepared is not None and prepared.ticket_id

        checks = 0

        async def _disconnect_after_first_chunk() -> bool:
            nonlocal checks
            checks += 1
            return checks >= 4  # 前两次进入检查与首片前放行，收到首片前/后即断开

        chunks: list[bytes] = []
        async for chunk in svc.stream_by_ticket(
            prepared.ticket_id,
            is_disconnected=_disconnect_after_first_chunk,
        ):
            chunks.append(chunk)

        assert len(stream_calls) == 1
        assert len(chunks) <= 1
        assert list(cache_dir.glob("*.mp3")) == []

    asyncio.run(_run())


def test_tts_live_request_preempts_queued_low_priority_prewarm(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """当后台预热正在等待 Breeze 槽位时，用户实时点击播放（low_priority=False）必须优先抢占执行。"""
    order: list[str] = []
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    class _VoiceResp:
        status_code = 200

        def json(self):
            return {
                "voices": [
                    {"voice_id": "voc_prio_f", "name": "清亮女声", "gender": "female", "age": "young", "description": "年轻女声"},
                ]
            }

        def raise_for_status(self) -> None:
            pass

    class _PostResp:
        status_code = 200

        def __init__(self, content: bytes) -> None:
            self.content = content

        def raise_for_status(self) -> None:
            pass

    class _Client:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url: str, *, headers=None, params=None):
            return _VoiceResp()

        async def post(self, _url: str, *, params=None, headers=None, json=None):
            text = str((json or {}).get("text") or "")
            order.append(text)
            if text == "占位第一句":
                first_started.set()
                await release_first.wait()
            return _PostResp(content=f"MP3:{text}".encode("utf-8"))

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _Client)
    svc = TTSService(breeze_api_key="brz_prio_test", cache_dir=tmp_path / "tts-prio")

    async def _run():
        t_first = asyncio.create_task(
            svc.synthesize("占位第一句", voice_id="voc_prio_f", low_priority=True)
        )
        await first_started.wait()

        t_prewarm_1 = asyncio.create_task(
            svc.synthesize("后台预热A", voice_id="voc_prio_f", low_priority=True)
        )
        t_prewarm_2 = asyncio.create_task(
            svc.synthesize("后台预热B", voice_id="voc_prio_f", low_priority=True)
        )
        await asyncio.sleep(0)

        t_live = asyncio.create_task(
            svc.synthesize("实时插队句", voice_id="voc_prio_f", low_priority=False)
        )
        await asyncio.sleep(0)

        release_first.set()
        await asyncio.gather(t_first, t_prewarm_1, t_prewarm_2, t_live)
        assert order[0] == "占位第一句"
        assert order[1] == "实时插队句"
        assert set(order[2:]) == {"后台预热A", "后台预热B"}

    asyncio.run(_run())


def test_resolve_voice_id_deduplicates_per_story_without_crossing_gender(tmp_path) -> None:
    """exclude_voice_ids 应保证同故事多人物不撞音色，池耗尽时也严禁跨性别借用。"""
    svc = TTSService(breeze_api_key="", zhipu_api_key="", cache_dir=tmp_path / "tts-dedup")
    assert svc.active_provider == "edge"

    used_f: set[str] = set()
    assigned_f: list[str] = []
    for idx in range(4):
        vid = svc.resolve_voice_id(
            None,
            gender="female",
            character_id=f"p_f_{idx}",
            exclude_voice_ids=used_f,
        )
        assert svc.get_voice_gender(vid) == "female"
        assert vid not in used_f
        assert svc.is_voice_compatible(vid) is True
        used_f.add(vid)
        assigned_f.append(vid)
    assert len(set(assigned_f)) == 4

    # 第 5 位女性只能复用女声池，绝不能借用男声
    extra_f = svc.resolve_voice_id(
        None,
        gender="female",
        character_id="p_f_4",
        exclude_voice_ids=used_f,
    )
    assert svc.get_voice_gender(extra_f) == "female"

    used_m: set[str] = set()
    assigned_m: list[str] = []
    for idx in range(4):
        vid = svc.resolve_voice_id(
            None,
            gender="male",
            character_id=f"p_m_{idx}",
            exclude_voice_ids=used_m,
        )
        assert svc.get_voice_gender(vid) == "male"
        assert vid not in used_m
        used_m.add(vid)
        assigned_m.append(vid)
    assert len(set(assigned_m)) == 4

    # Breeze 目录下同样遵循同性别去重
    breeze = TTSService(breeze_api_key="brz_dedup_test", cache_dir=tmp_path / "tts-dedup-breeze")
    catalog = [
        {"voice_id": "voc_f1", "name": "女声1", "gender": "female", "age": "young", "tone": ["warm"], "description": "年轻女声"},
        {"voice_id": "voc_f2", "name": "女声2", "gender": "female", "age": "middle_aged", "tone": ["warm"], "description": "成熟女声"},
        {"voice_id": "voc_m1", "name": "男声1", "gender": "male", "age": "young", "tone": ["steady"], "description": "青年男声"},
    ]
    v1 = breeze.resolve_voice_id(
        None,
        gender="female",
        character_id="p_a",
        voices=catalog,
        persona={"name": "甲", "gender": "女", "age": "22岁", "traits": ["温暖"]},
    )
    v2 = breeze.resolve_voice_id(
        None,
        gender="female",
        character_id="p_b",
        voices=catalog,
        persona={"name": "乙", "gender": "女", "age": "22岁", "traits": ["温暖"]},
        exclude_voice_ids={v1},
    )
    assert v1 in {"voc_f1", "voc_f2"}
    assert v2 in {"voc_f1", "voc_f2"}
    assert v1 != v2
    assert breeze.get_voice_gender(v1, voices=catalog) == "female"
    assert breeze.get_voice_gender(v2, voices=catalog) == "female"
    assert breeze.is_voice_compatible("zh-CN-XiaoxiaoNeural", voices=catalog) is False


def test_six_archetype_voice_selection_and_strict_age_thresholds(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """严格六类音色直选：60+ 才允许老者音，<35 用青年音，且停用 Breeze 提示词并共享音频缓存。"""
    from app.core.tts_service import classify_voice_archetype, resolve_voice_age_group

    # 1. 年龄段硬阈值校验
    assert resolve_voice_age_group("60岁") == "old"
    assert resolve_voice_age_group("68") == "old"
    assert resolve_voice_age_group("59岁", persona={"age": "59岁", "features": ["满头白发", "退休"]}) == "middle_aged"
    assert resolve_voice_age_group("35岁") == "middle_aged"
    assert resolve_voice_age_group("34岁") == "young"
    assert resolve_voice_age_group("22岁") == "young"
    assert resolve_voice_age_group("") == "young"

    assert classify_voice_archetype("男", "65岁")[2] == "old_male"
    assert classify_voice_archetype("女", "62岁")[2] == "old_female"
    assert classify_voice_archetype("男", "45岁")[2] == "middle_male"
    assert classify_voice_archetype("女", "40岁")[2] == "middle_female"
    assert classify_voice_archetype("男", "24岁")[2] == "young_male"
    assert classify_voice_archetype("女", "21岁")[2] == "young_female"

    # 2. 六类标准音色库下每类一一命中，且中年池满后绝不借用老者音色
    posts: list[dict] = []

    class _Resp:
        def __init__(self, json_data=None, content: bytes = b"") -> None:
            self._json = json_data
            self.content = content
            self.status_code = 200

        def json(self):
            return self._json

        def raise_for_status(self) -> None:
            pass

    six_voices = [
        {"voice_id": "v_old_m", "name": "老者男", "gender": "male", "age": "old", "description": "老年男声"},
        {"voice_id": "v_old_f", "name": "老者女", "gender": "female", "age": "old", "description": "老年女声"},
        {"voice_id": "v_mid_m", "name": "中年男", "gender": "male", "age": "middle_aged", "description": "中年男声"},
        {"voice_id": "v_mid_f", "name": "中年女", "gender": "female", "age": "middle_aged", "description": "中年女声"},
        {"voice_id": "v_yng_m", "name": "青年男", "gender": "male", "age": "young", "description": "青年男声"},
        {"voice_id": "v_yng_f", "name": "青年女", "gender": "female", "age": "young", "description": "青年女声"},
    ]

    class _Client:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url: str, *, headers=None, params=None):
            return _Resp(json_data={"voices": six_voices})

        async def post(self, url: str, *, params=None, headers=None, json=None):
            posts.append({"url": url, "json": json})
            return _Resp(content=b"ID3-SIX-MP3")

    monkeypatch.setattr("app.core.tts_service.httpx.AsyncClient", _Client)
    svc = TTSService(breeze_api_key="brz_six_test", cache_dir=tmp_path / "tts-six")
    catalog = asyncio.run(svc.list_voices())

    assert svc.resolve_voice_id(None, gender="男", age="68岁", character_id="c1", voices=catalog) == "v_old_m"
    assert svc.resolve_voice_id(None, gender="女", age="60岁", character_id="c2", voices=catalog) == "v_old_f"
    assert svc.resolve_voice_id(None, gender="男", age="42岁", character_id="c3", voices=catalog) == "v_mid_m"
    assert svc.resolve_voice_id(None, gender="女", age="38岁", character_id="c4", voices=catalog) == "v_mid_f"
    assert svc.resolve_voice_id(None, gender="男", age="28岁", character_id="c5", voices=catalog) == "v_yng_m"
    assert svc.resolve_voice_id(None, gender="女", age="20岁", character_id="c6", voices=catalog) == "v_yng_f"

    # 当 v_mid_m 已被占满时，另一名 50 岁男性只能退回青年男音 v_yng_m，绝不允许用老者男音 v_old_m
    second_mid_m = svc.resolve_voice_id(
        None,
        gender="男",
        age="50岁",
        character_id="c7",
        voices=catalog,
        exclude_voice_ids={"v_mid_m"},
    )
    assert second_mid_m == "v_yng_m"
    assert second_mid_m != "v_old_m"

    # 停用提示词后：同一句带不同【动作】舞台提示直接命中磁盘缓存，且不发 instructions / guidance_scale
    asyncio.run(svc.synthesize("【皱眉】 先检查门锁。", gender="男", age="42岁", character_id="c3"))
    asyncio.run(svc.synthesize("【轻笑】 先检查门锁。", gender="男", age="42岁", character_id="c3"))
    assert len(posts) == 1
    assert posts[0]["url"].endswith("/v_mid_m")
    assert "instructions" not in posts[0]["json"]
    assert posts[0]["json"]["voice_settings"] == {"speed": 1.0}




