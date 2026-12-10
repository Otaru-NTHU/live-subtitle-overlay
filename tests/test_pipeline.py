import asyncio

from core.engines.mock import BYTES_PER_SECOND, MockASR, MockMT, SCRIPT
from core.models import ASREvent, Segment
from core.pipeline.pipeline import Pipeline, PipelineSettings


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(targets=("en",), mt=None, settings=None, clock=None):
    out: list[Segment] = []
    events: list[tuple[str, str, str]] = []
    p = Pipeline(
        MockASR(loop=False),
        mt or MockMT(mt_delay_ms=0),
        source_lang="zh-TW",
        target_langs=list(targets),
        settings=settings or PipelineSettings(),
        on_segment=out.append,
        on_event=lambda *e: events.append(e),
        clock=clock or FakeClock(),
    )
    return p, out, events


async def test_partial_then_final_with_increasing_rev():
    p, out, _ = make()
    await p.handle(ASREvent("partial", "大家", 0, 0.4))
    await p.handle(ASREvent("partial", "大家好", 0, 0.6))
    await p.handle(ASREvent("final", "大家好", 0, 0.6))
    await p.drain()
    assert {s.id for s in out} == {1}
    revs = [s.rev for s in out]
    assert revs == sorted(revs) and len(set(revs)) == len(revs)
    assert out[-1].status == "final"
    assert all(s.status == "partial" for s in out[:-1])
    assert out[-1].src_text == "大家好"


async def test_next_sentence_gets_new_id():
    p, out, _ = make()
    await p.handle(ASREvent("final", "一", 0, 1))
    await p.handle(ASREvent("partial", "二", 1, 2))
    await p.drain()
    assert sorted({s.id for s in out}) == [1, 2]


async def test_fan_out_and_source_lang_passthrough():
    p, out, _ = make(targets=("en", "ja", "zh-TW"))
    text = SCRIPT[0]["zh-TW"]
    await p.handle(ASREvent("final", text, 0, 2))
    await p.drain()
    final = out[-1]
    assert final.tr["en"] == SCRIPT[0]["en"]
    assert final.tr["ja"] == SCRIPT[0]["ja"]
    assert final.tr["zh-TW"] == text  # source language is not sent to MT


async def test_partial_translation_is_throttled():
    clock = FakeClock()
    mt = MockMT(mt_delay_ms=0)
    p, _, _ = make(mt=mt, clock=clock, settings=PipelineSettings(partial_tr_interval_ms=700))
    for i, t in enumerate([0.0, 0.2, 0.4, 0.8, 1.0]):
        clock.t = t
        await p.handle(ASREvent("partial", "大" * (i + 1), 0, t))
        await p.drain()
    assert len(mt.calls) == 2  # at t=0.0 and t=0.8


async def test_partial_translate_off():
    mt = MockMT(mt_delay_ms=0)
    p, _, _ = make(mt=mt, settings=PipelineSettings(partial_translate="off"))
    await p.handle(ASREvent("partial", "大家", 0, 1))
    await p.drain()
    assert mt.calls == []


async def test_stale_partial_translation_is_dropped():
    mt = MockMT(mt_delay_ms=50)
    p, out, _ = make(mt=mt)
    await p.handle(ASREvent("partial", "大家", 0, 0.4))  # slow partial tr starts
    await p.handle(ASREvent("final", SCRIPT[0]["zh-TW"], 0, 2))
    await p.drain()
    last = max(out, key=lambda s: s.rev)
    assert last.status == "final"
    assert last.tr["en"] == SCRIPT[0]["en"]
    # No partial rev was emitted after the final one.
    assert out[-1].status == "final"


async def test_mt_failure_reports_event_and_still_finalizes():
    p, out, events = make(targets=("en", "ja"), mt=MockMT(mt_delay_ms=0, fail_langs=["ja"]))
    await p.handle(ASREvent("final", SCRIPT[1]["zh-TW"], 0, 2))
    await p.drain()
    assert out[-1].status == "final"
    assert "en" in out[-1].tr and "ja" not in out[-1].tr
    assert events and events[0][0] == "mt_error"


async def test_e2e_translations_are_used_without_mt():
    mt = MockMT(mt_delay_ms=0)
    p, out, _ = make(targets=("en",), mt=mt)
    await p.handle(ASREvent("final", "你好", 0, 1, tr={"en": "Hi"}))
    await p.drain()
    assert out[-1].tr["en"] == "Hi"
    assert mt.calls == []


async def test_context_is_previous_finals():
    seen = []

    class SpyMT(MockMT):
        async def translate(self, text, src, tgt, context, glossary):
            seen.append(list(context))
            return "x"

    p, _, _ = make(mt=SpyMT(mt_delay_ms=0), settings=PipelineSettings(partial_translate="off"))
    for s in ["一", "二", "三", "四"]:
        await p.handle(ASREvent("final", s, 0, 1))
        await p.drain()
    assert seen[-1] == ["二", "三"]


async def test_pause_stops_feeding_and_mock_runs_end_to_end():
    p, out, _ = make(targets=("en",))
    await p.start()
    p.paused = True
    await p.feed(bytes(BYTES_PER_SECOND * 5))
    await asyncio.sleep(0.01)
    assert out == []
    p.paused = False
    await p.feed(bytes(BYTES_PER_SECOND * 60))
    await asyncio.sleep(0.05)
    await p.drain()
    finals = [s for s in out if s.status == "final"]
    assert [s.src_text for s in finals] == [item["zh-TW"] for item in SCRIPT]
    assert [s.tr["en"] for s in finals] == [item["en"] for item in SCRIPT]
    await p.stop()
