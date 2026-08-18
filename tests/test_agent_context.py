"""Keeping a research run inside the model's context window.

Both guards here exist because of one failure: the US survey pass reached
2,237,501 tokens against a 1,000,000 limit and died at round 30, losing
forty-five tool calls' worth of work and producing no config at all. Census.gov
directory listings are large, every tool result stays in the conversation for
every later turn, and nothing bounded either fact.
"""

from __future__ import annotations

import json

from realcast.agent import tools
from realcast.agent.research import _CONTEXT_BUDGET_CHARS, _compact


class TestToolResultTruncation:
    def test_small_results_pass_through_untouched(self):
        payload = {"ok": True, "periods_found": 3}
        assert json.loads(tools._json(payload)) == payload

    def test_oversized_results_are_cut(self):
        text = tools._json({"names": [f"file_{i:05d}.zip" for i in range(20_000)]})
        assert len(text) < 30_000

    def test_truncation_is_announced_in_band(self):
        """A silently shortened list reads as a short list.

        The model would conclude the directory holds fifty files when it holds
        fifty thousand, and record that as the survey's coverage.
        """
        out = json.loads(tools._json({"names": [f"f{i}.zip" for i in range(20_000)]}))
        assert out["truncated"] is True
        assert out["original_chars"] > 24_000
        assert "narrow the request" in out["note"]


class TestConversationCompaction:
    def _transcript(self, n: int, size: int) -> list[dict]:
        return [
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": f"t{i}", "content": "x" * size}
                ],
            }
            for i in range(n)
        ]

    def test_a_short_transcript_is_left_alone(self):
        messages = self._transcript(3, 1_000)
        assert _compact(messages) == 0
        assert all(len(m["content"][0]["content"]) == 1_000 for m in messages)

    def test_an_oversized_transcript_is_brought_under_budget(self):
        messages = self._transcript(12, 300_000)
        assert _compact(messages) > 0
        size = sum(len(str(m["content"])) for m in messages)
        assert size <= _CONTEXT_BUDGET_CHARS

    def test_oldest_results_go_first(self):
        """Recent results are what the model is reasoning about; early
        enumerations have already done their job."""
        messages = self._transcript(12, 300_000)
        _compact(messages)
        kept = [len(m["content"][0]["content"]) for m in messages]
        assert kept[0] < kept[-1]

    def test_assistant_turns_are_never_touched(self):
        # Dropping an assistant turn would orphan its tool_use blocks and the
        # request would be rejected outright.
        messages = self._transcript(12, 300_000)
        messages.insert(0, {"role": "assistant", "content": "reasoning " * 20_000})
        original = messages[0]["content"]
        _compact(messages)
        assert messages[0]["content"] == original
