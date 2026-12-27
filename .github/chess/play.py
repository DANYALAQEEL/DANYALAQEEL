"""Process public profile chess requests in issue order, with one writer."""
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlencode

import chess

REPO = "DANYALAQEEL/DANYALAQEEL"
STATE = Path(".github/chess/game.json")
PROFILES = (Path("README.md"), Path("README.template"))
MOVE = re.compile(r"Chess: Move ([a-h][1-8]) to ([a-h][1-8])(?: \((Queen|Rook|Bishop|Knight)\))?", re.I | re.ASCII)
START = "chess: start new game"


def position(game):
    board = chess.Board()
    for uci in game["moves"]:
        board.push_uci(uci)
    return board


def play(game, board, title, user):
    if title.lower() == START:
        if not board.is_game_over() and user.lower() != REPO.split("/")[0].lower():
            return "invalid"
        board.reset()
        game.update(moves=[], last_player=None)
        return "restart"

    match = MOVE.fullmatch(title)
    if not match or board.is_game_over():
        return "invalid"
    src, dst, promote = match.groups()
    uci = (src + dst).lower()
    if promote:
        uci += {"queen": "q", "knight": "n", "rook": "r", "bishop": "b"}[promote.lower()]
    if user.lower() == (game["last_player"] or "").lower():
        return "duplicate" if game["moves"] and game["moves"][-1] == uci else "invalid"
    try:
        move = board.parse_uci(uci)
    except ValueError:
        return "invalid"
    if not move:
        return "invalid"
    color = "White" if board.turn else "Black"
    board.push(move)
    game["moves"].append(move.uci())
    game["last_player"] = user
    scores = game["scores"]
    name = next((n for n in scores if n.lower() == user.lower()), user)
    scores[name] = scores.get(name, 0) + 1
    return color


def board_table(board):
    files = "ABCDEFGH" if board.turn else "HGFEDCBA"
    ranks = range(8, 0, -1) if board.turn else range(1, 9)
    rows = ["|   | " + " | ".join(files) + " |   |", "|---|" + ":-:|" * 9]
    for rank in ranks:
        cells = [f"**{rank}**"]
        for file in files:
            piece = board.piece_at(chess.parse_square(file.lower() + str(rank)))
            asset = "blank.png"
            if piece:
                side = "white" if piece.color else "black"
                asset = f"{side}/{chess.piece_name(piece.piece_type)}.svg"
            cells.append(f'<img src="https://raw.githubusercontent.com/{REPO}/main/img/{asset}" width=50px>')
        rows.append("| " + " | ".join(cells + [cells[0]]) + " |")
    rows.append("|   | " + " | ".join(f"**{f}**" for f in files) + " |   |")
    return "\n".join(rows)


def move_table(board):
    if board.is_game_over():
        return f"**Game over ({board.result()}).** Use the new game link below."
    options = defaultdict(list)
    for move in board.legal_moves:
        src = chess.square_name(move.from_square).upper()
        dst = chess.square_name(move.to_square).upper()
        if move.promotion:
            dst += f" ({chess.piece_name(move.promotion).title()})"
        query = urlencode({"title": f"Chess: Move {src} to {dst}", "body": "Submit this issue without changing the title."})
        options[src].append(f"[{dst}](https://github.com/{REPO}/issues/new?{query})")
    side = "White" if board.turn else "Black"
    check = " Check!" if board.is_check() else ""
    rows = [f"**{side} to move.{check}** Please let another player take the next turn after yours.", "",
            "|  FROM  | TO (Just click a link!) |", "| :----: | :---------------------- |"]
    for src, links in sorted(options.items()):
        rows.append(f"| **{src}** | {', '.join(sorted(links))} |")
    return "\n".join(rows)


def render(raw, game):
    board = position(game)
    leaders = sorted(game["scores"].items(), key=lambda pair: -pair[1])[:10]
    scores = ["| Total moves |  User  |", "| :---------: | :----- |"]
    scores.extend(f"| {count} | [@{name}](https://github.com/{name}) |" for name, count in leaders)
    text = raw.decode("utf-8")
    nl = "\r\n" if "\r\n" in text else "\n"
    for key, body in [("CHESS BOARD", board_table(board)), ("MOVES LIST", move_table(board)),
                      ("TOP MOVES", "\n".join(scores))]:
        start, end = f"<!-- BEGIN {key} -->", f"<!-- END {key} -->"
        if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
            raise ValueError(f"Invalid profile markers for {key}")
        left, right = text.split(start)[0], text.split(end)[1]
        text = left + start + nl * 2 + body.replace("\n", nl) + nl * 2 + end + right
    return text.encode("utf-8")


def api(path, patch=None):
    cmd = ["gh", "api", f"repos/{REPO}/{path}"]
    if patch is None:
        return json.loads(subprocess.check_output(cmd + ["--paginate", "--slurp"]))
    subprocess.run(cmd + ["--method", "PATCH", "--input", "-", "--silent"],
                   input=json.dumps(patch).encode(), check=True)


def process(game, issues):
    # A later run may replace a queued run. Always drain all open requests.
    board = position(game)
    results = {}
    for issue in sorted(issues, key=lambda i: i["number"]):
        number = issue["number"]
        if number <= game["last_issue"] or "pull_request" in issue:
            continue
        title = issue["title"].strip()
        if not (title.lower() == START or MOVE.fullmatch(title)):
            continue
        user = issue["user"]["login"]
        if not re.fullmatch(r"[a-zA-Z0-9-]+", user) or issue["user"]["type"] != "User":
            continue
        result = play(game, board, title, user)
        results[str(number)] = result
        game["last_issue"] = number
    if results:
        game["last_batch"] = results
    return results


def close_requests(results, issues):
    for issue in issues:
        number = issue["number"]
        outcome = results.get(str(number))
        if not outcome:
            continue
        rejected = outcome in ("invalid", "duplicate")
        patch = {"state": "closed", "state_reason": "not_planned" if rejected else "completed"}
        if outcome != "restart":
            patch["labels"] = sorted({item["name"] for item in issue["labels"]} | {outcome})
        api(f"issues/{number}", patch)


def main():
    publish = os.environ.get("PUBLISH") == "true"
    game = json.loads(STATE.read_bytes())
    pages = api("issues?state=open&sort=created&direction=asc&per_page=100")
    issues = [item for page in pages for item in page]
    # Recover interrupted acknowledgements before advancing the saved game.
    if publish:
        close_requests(game["last_batch"], issues)
    results = process(game, issues)
    print("Chess results:", results, "publish:", publish)
    if not results:
        return
    for path in PROFILES:
        path.write_bytes(render(path.read_bytes(), game))
    STATE.write_text(json.dumps(game, indent=2) + "\n", encoding="utf-8")
    if not publish:
        return
    # Save the board, scoreboard and issue cursor together before closing issues.
    def git(*args):
        subprocess.run(["git", *args], check=True)
    git("add", "--", str(STATE), *map(str, PROFILES))
    git("-c", "user.name=github-actions[bot]", "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-m", "Update profile chess through issue " + str(game["last_issue"]))
    git("pull", "--rebase", "origin", "main")
    git("push", "origin", "HEAD:main")
    close_requests(results, issues)


if __name__ == "__main__":
    main()
