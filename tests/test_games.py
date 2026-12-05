"""Unit tests for cube and sokoban game engines and runners."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

_ROOT_DIR = Path(__file__).resolve().parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from common.llm_client import ChatResponse, ToolCall
from cube.game import CubeGame
from cube.test import _run_puzzle as run_cube_puzzle
from sokoban.game import SokobanGame


class TestCubeGame(unittest.TestCase):
    def test_mid_batch_solve_stops_immediately(self):
        game = CubeGame(2)
        game.apply_scramble("R")
        res = game.apply_moves("R' R U")
        self.assertIsNone(res.error)
        self.assertEqual(res.moves_executed, 1)
        self.assertTrue(game.is_solved())

    def test_invalid_move_applies_zero_moves(self):
        game = CubeGame(2)
        game.apply_scramble("R U")
        before = game.render()
        res = game.apply_moves("U' INVALID R")
        self.assertIsNotNone(res.error)
        self.assertEqual(res.moves_executed, 0)
        self.assertEqual(game.render(), before)

    def test_3x3_disallows_middle_and_whole_cube_by_default(self):
        game = CubeGame(3)
        for bad in ("M", "E", "S", "x", "y", "z"):
            res = game.apply_moves(bad)
            self.assertIsNotNone(res.error, f"{bad} should be rejected by default")
            self.assertEqual(res.moves_executed, 0)

    def test_apply_scramble_rejects_invalid_token(self):
        game = CubeGame(2)
        with self.assertRaises(ValueError):
            game.apply_scramble("R BAD")

    def test_cube_total_move_cap_enforced_within_batch(self):
        # Start from a non-solved state (R F) and oscillate U U' so it never solves.
        # 2x2 has maxMoves=100. Send 5 batches of 18 moves (90), then a batch of 20 moves.
        # Only 10 moves of the final batch may execute, ending at exactly 100 moves.
        scrambled = CubeGame(2)
        scrambled.apply_scramble("R F")
        state_str = "".join("".join(scrambled.state[f]) for f in ("U", "R", "F", "D", "L", "B"))
        fake_client = MagicMock()
        seq_18 = " ".join(["U", "U'"] * 9)
        seq_20 = " ".join(["U", "U'"] * 10)
        replies = [
            ChatResponse(
                tool_calls=[ToolCall(id=f"c{i}", name="apply_moves", input={"moves": seq_18})],
                stop_reason="tool_use",
                input_tokens=10,
                output_tokens=5,
            )
            for i in range(5)
        ] + [
            ChatResponse(
                tool_calls=[ToolCall(id="c5", name="apply_moves", input={"moves": seq_20})],
                stop_reason="tool_use",
                input_tokens=10,
                output_tokens=5,
            )
        ]
        fake_client.chat.side_effect = replies
        res = run_cube_puzzle(fake_client, "2x01", "2/easy", state_str, size=2)
        self.assertEqual(res["moves"], 100)
        self.assertEqual(res["terminal"], "out_of_moves")
        self.assertFalse(res["passed"])

    def test_cube_runner_enforces_10_minute_timeout(self):
        fake_client = MagicMock()
        fake_client.chat.return_value = ChatResponse(
            tool_calls=[ToolCall(id="1", name="apply_moves", input={"moves": "R"})],
            stop_reason="tool_use",
            input_tokens=10,
            output_tokens=5,
        )
        # Simulate clock jumping past 600s after first call
        clock = iter([1000.0, 1001.0, 1002.0, 1700.0, 1701.0])
        with patch("cube.test.time.time", side_effect=lambda: next(clock, 1701.0)):
            res = run_cube_puzzle(
                fake_client, "2x01", "2/easy", "UUUU" + "RRRR" + "FFFF" + "DDDD" + "LLLL" + "BBBB", size=2
            )
        self.assertEqual(res["terminal"], "timeout")
        self.assertFalse(res["passed"])


class TestSokobanGame(unittest.TestCase):
    def test_solvable_two_box_row_not_false_positive_deadlock(self):
        # Two boxes adjacent in a row; previously false-positive deadlock because
        # box 1 blocked box 2 when treated as a fixed obstacle.
        g = SokobanGame([
            "#######",
            "#_____#",
            "#_$$..#",
            "#___@_#",
            "#######",
        ])
        self.assertFalse(g.is_deadlock())
        # Go up to row 1, walk left, push right box down/right? Even simpler:
        # From (3,4) -> U pushes nothing? Wait: (2,4) is '.', (2,3) is '$', (2,2) is '$'.
        # Push (2,3) right via (2,2)? No, push (2,3) up to (1,3), walk around, push (2,2) right to (2,5),
        # wait row 1 has no goals. Use a board where player pushes front box first to clear path:
        g2 = SokobanGame([
            "########",
            "#@__$_.#",
            "#___$_.#",
            "#______#",
            "########",
        ])
        self.assertFalse(g2.is_deadlock())
        res = g2.move("RRRR")
        self.assertFalse(res.deadlock)
        self.assertEqual(res.boxes_pushed, 2)
        res2 = g2.move("LLLDRRRR")
        self.assertFalse(res2.deadlock)
        self.assertTrue(g2.is_solved())

    def test_corner_and_2x2_deadlocks_detected(self):
        # Corner deadlock
        g1 = SokobanGame([
            "#####",
            "#$_.#",
            "#_@_#",
            "#####",
        ])
        self.assertTrue(g1.is_deadlock())

        # 2x2 freeze deadlock (2 boxes against top wall, neither on goal)
        g2 = SokobanGame([
            "######",
            "#_$$_#",
            "#____#",
            "#@.._#",
            "######",
        ])
        self.assertTrue(g2.is_deadlock())

    def test_blocked_step_counts_as_one_step(self):
        g = SokobanGame([
            "#####",
            "#@$.#",
            "#####",
        ])
        res = g.move("URR")  # U hits top wall
        self.assertEqual(res.blocked_at, 1)
        self.assertEqual(res.steps_executed, 1)

    def test_max_steps_enforced_strictly(self):
        g = SokobanGame([
            "#########",
            "#@____$.#",
            "#########",
        ])
        res = g.move("RRRRRR", max_steps=3)
        self.assertEqual(res.steps_executed, 3)

    def test_unwalled_board_does_not_go_out_of_bounds_or_loop(self):
        g = SokobanGame([
            "____",
            "_@$_",
            "___.",
        ])
        res = g.move("UUU")
        self.assertIsNotNone(res.blocked_at)
        # Ensure deadlock check terminates cleanly on unwalled board
        self.assertIsInstance(g.is_deadlock(), bool)

    def test_case_insensitive_directions(self):
        g = SokobanGame([
            "#####",
            "#@$.#",
            "#####",
        ])
        res = g.move("r")
        self.assertEqual(res.steps_executed, 1)
        self.assertTrue(g.is_solved())


if __name__ == "__main__":
    unittest.main()
