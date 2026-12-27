import copy
import json
import re
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import chess
import play


def request(number, title, user="Alice"):
    return {"number": number, "title": title, "user": {"login": user, "type": "User"}, "labels": []}


class ChessTests(unittest.TestCase):
    def setUp(self):
        self.game = dict(moves=["e2e4", "e7e5"], last_player="Bob",
                         scores={"Alice": 3, "Bob": 1}, last_issue=20, last_batch={})

    def test_queue(self):
        queue = [request(1, "Chess: Start new game"), request(21, "Chess: Move A2 to A3"),
                 request(22, "Chess: Move A2 to A3"), request(23, "Fix my project"),
                 request(24, "Chess: Move A7 to A6; echo other"),
                 dict(request(25, "Chess: Move A7 to A6"), pull_request={})]
        results = play.process(self.game, reversed(queue))
        self.assertEqual(results, {"21": "White", "22": "duplicate"})
        self.assertEqual(self.game["moves"], ["e2e4", "e7e5", "a2a3"])
        self.assertEqual(self.game["scores"], {"Alice": 4, "Bob": 1})
        saved = copy.deepcopy(self.game)
        self.assertEqual(play.process(self.game, queue), {})
        self.assertEqual(saved, self.game)
        with patch.object(play, "api") as api:
            play.close_requests(self.game["last_batch"], queue)
            self.assertEqual(api.call_count, 2)
            self.assertEqual(api.call_args_list[0].args[1]["state_reason"], "completed")
            self.assertEqual(api.call_args_list[1].args[1]["labels"], ["duplicate"])

    def test_invalid_and_restart(self):
        board = play.position(self.game)
        saved = copy.deepcopy(self.game)
        for title, user in [("Chess: Move A2 to A3", "bob"), ("Chess: Move E4 to E6", "Alice"),
                            ("Chess: Start new game", "Alice"), ("Chess: Move A2 to A2", "Alice")]:
            self.assertEqual(play.play(self.game, board, title, user), "invalid")
        self.assertEqual(saved, self.game)
        self.assertEqual(play.play(self.game, board, "Chess: Start new game", "DANYALAQEEL"), "restart")
        self.assertEqual(board, chess.Board())
        self.assertEqual(saved["scores"], self.game["scores"])

    def test_terminal_and_promotion(self):
        board = chess.Board("4k3/P7/8/8/8/8/8/4K3 w - - 0 1")
        self.assertIn("A8 (Knight)", play.move_table(board))
        self.assertEqual(play.play(self.game, board, "Chess: Move A7 to A8 (Knight)", "Alice"), "White")
        self.assertEqual(board.piece_at(chess.A8).symbol(), "N")
        self.assertIn("Game over", play.move_table(board))
        self.assertEqual(play.play(self.game, board, "Chess: Start new game", "Carol"), "restart")

    def test_next_turn(self):
        play.process(self.game, [request(21, "Chess: Move A2 to A3")])
        board = play.position(self.game)
        self.assertFalse(board.turn)
        self.assertIn("Black to move", play.move_table(board))
        self.assertEqual(play.play(self.game, board, "Chess: Move A7 to A6", "Carol"), "Black")
        self.assertTrue(board.turn)

    def test_profile(self):
        game = json.loads(play.STATE.read_bytes())
        board = play.position(game)
        for path in play.PROFILES:
            original = path.read_bytes()
            new = play.render(original, game)
            self.assertEqual(play.render(new, game), new)
            def outside(raw):
                return re.sub(rb"<!-- BEGIN (CHESS BOARD|MOVES LIST|TOP MOVES) -->.*?<!-- END \1 -->",
                              b"", raw, flags=re.S)
            self.assertEqual(outside(original), outside(new))
            self.assertEqual(new.count(b"/main/img/"), 64)
            links = re.findall(r"\]\((https://github.com/DANYALAQEEL/DANYALAQEEL/issues/new\?[^)]+)\)", new.decode())
            titles = [parse_qs(urlsplit(link).query)["title"][0] for link in links]
            options = [title for title in titles if title.startswith("Chess: Move ")]
            self.assertEqual(len(options), 0 if board.is_game_over() else board.legal_moves.count())
            for title in options:
                trial = copy.deepcopy(game)
                trial["last_player"] = None
                self.assertIn(play.play(trial, board.copy(), title, "Test"), ("White", "Black"))
