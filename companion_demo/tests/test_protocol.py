"""Tests for the incremental streaming protocol parser."""
from __future__ import annotations

import unittest

from companion.protocol import (
    StreamProtocolParser,
    make_chunks,
    parse_protocol,
    parse_protocol_chunks,
    summarize_events,
)


def feed_all(chunks):
    parser = StreamProtocolParser()
    events = []
    for chunk in chunks:
        events.extend(parser.feed(chunk))
    events.extend(parser.finish())
    return events


class ProtocolParserTests(unittest.TestCase):
    def test_trigger_and_speak_split_at_every_character(self):
        raw = (
            '<trigger type="proactive" intent="focus_support" confidence="0.86" '
            'urgency="0.42" reason="连续切页三次"/><speak tone="warm">这一页是不是有点难组织？</speak>'
        )
        events = feed_all(list(raw))
        summary = summarize_events(events)
        self.assertEqual(len(summary["triggers"]), 1)
        trigger = summary["triggers"][0]["trigger"]
        self.assertEqual(trigger["type"], "proactive")
        self.assertEqual(trigger["intent"], "focus_support")
        self.assertAlmostEqual(trigger["confidence"], 0.86)
        self.assertAlmostEqual(trigger["urgency"], 0.42)
        self.assertEqual(trigger["reason"], "连续切页三次")
        self.assertEqual(summary["speech"], "这一页是不是有点难组织？")
        self.assertEqual(summary["tone"], "warm")
        self.assertEqual([e["kind"] for e in events].count("speak_start"), 1)
        self.assertEqual([e["kind"] for e in events].count("speak_end"), 1)

    def test_listen_tag(self):
        raw = '<listen reason="用户在专注工作，暂不打扰"/>'
        for chunks in (list(raw), make_chunks(raw), [raw]):
            summary = summarize_events(feed_all(chunks))
            self.assertEqual(len(summary["listens"]), 1)
            self.assertEqual(summary["listens"][0]["reason"], "用户在专注工作，暂不打扰")
            self.assertEqual(summary["speech"], "")
            self.assertEqual(summary["triggers"], [])

    def test_plain_text_fallback(self):
        raw = "这一页先别急着全改。把现状、对比和结论排成三步，读者一眼就能跟上。"
        summary = summarize_events(feed_all(make_chunks(raw, [2, 3, 5, 1, 7])))
        self.assertEqual(summary["speech"], raw)
        self.assertEqual(summary["triggers"], [])
        self.assertFalse(summary["structured"])

    def test_speech_can_contain_angle_brackets_and_entities(self):
        raw = "<speak>如果 1 < 2 且 a > b，就保留 &amp; 原样。</speak>"
        events = feed_all([raw[i:i + 2] for i in range(0, len(raw), 2)])
        summary = summarize_events(events)
        self.assertEqual(summary["speech"], "如果 1 < 2 且 a > b，就保留 &amp; 原样。")

    def test_unclosed_speak_is_flushed_on_finish(self):
        parser = StreamProtocolParser()
        events = parser.feed("<speak>没有闭合的语言")
        events.extend(parser.finish())
        summary = summarize_events(events)
        self.assertEqual(summary["speech"], "没有闭合的语言")
        self.assertIn("speak_end", [e["kind"] for e in events])

    def test_partial_close_tag_is_held_across_chunks(self):
        parser = StreamProtocolParser()
        e1 = parser.feed("<speak>你好</sp")
        self.assertEqual("".join(e["text"] for e in e1 if e["kind"] == "speech_delta"), "你好")
        e2 = parser.feed("eak>后面是普通文本")
        e2.extend(parser.finish())
        summary = summarize_events(e1 + e2)
        self.assertEqual(summary["speech"], "你好后面是普通文本")
        self.assertEqual([e["kind"] for e in e1 + e2].count("speak_end"), 1)

    def test_multiple_triggers_and_single_quote_attrs(self):
        raw = (
            "<trigger type='proactive' intent='focus_support' confidence='0.88' urgency='0.3' reason='A'/>"
            "<trigger intent='rest_reminder' confidence='0.60' urgency='0.20' reason='B'/>"
            "<speak tone='playful'>测试<b>不是标签</b>还是文本</speak>"
        )
        # Note: unknown tags inside speak are kept as text because only </speak> closes it.
        result = parse_protocol_chunks(make_chunks(raw))
        self.assertEqual(len(result["summary"]["triggers"]), 2)
        self.assertEqual(result["summary"]["triggers"][0]["trigger"]["confidence"], 0.88)
        self.assertEqual(result["summary"]["triggers"][1]["trigger"]["intent"], "rest_reminder")
        self.assertEqual(result["summary"]["speech"], "测试<b>不是标签</b>还是文本")
        self.assertEqual(result["summary"]["tone"], "playful")
        reassembled = "".join(chunk["text"] for chunk in result["chunks"] if chunk["text"])
        self.assertEqual(reassembled, raw)

    def test_parse_protocol_summary_and_chunk_boundaries(self):
        raw = '<trigger type="reply" intent="chat_reply" confidence="1.0" urgency="0.6" reason="回应用户"/><speak tone="warm">在呢。</speak>'
        result = parse_protocol(raw)
        self.assertEqual(result["summary"]["speech"], "在呢。")
        self.assertEqual(result["summary"]["triggers"][0]["trigger"]["type"], "reply")
        self.assertTrue(all(chunk["index"] == i for i, chunk in enumerate(result["chunks"])))
        self.assertEqual("".join(chunk["text"] for chunk in result["chunks"]), raw)

    def test_attributes_are_clamped(self):
        raw = '<trigger type="proactive" intent="x" confidence="1.7" urgency="-0.3" reason="test"/>'
        summary = parse_protocol(raw)["summary"]
        trigger = summary["triggers"][0]["trigger"]
        self.assertEqual(trigger["confidence"], 1.0)
        self.assertEqual(trigger["urgency"], 0.0)


if __name__ == "__main__":
    unittest.main()
