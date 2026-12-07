"""Describe a Hold'em made hand using only the visible, locally recognized cards."""
from collections import Counter
import re

RANKS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A")
VALUES = {rank: value for value, rank in enumerate(RANKS, 2)}


def rank_name(value):
    return RANKS[value - 2]


def straight_high(ranks):
    values = set(ranks)
    if 14 in values:
        values.add(1)
    return next((high for high in range(14, 4, -1)
                 if all(high - offset in values for offset in range(5))), 0)


def describe_hand(hero, board):
    cards = [*hero, *board]
    if len(hero) != 2 or len(board) not in (3, 4, 5) or len(set(cards)) != len(cards):
        return ""
    if any(card[:-1] not in VALUES or card[-1:] not in ("♠", "♥", "♦", "♣") for card in cards):
        return ""
    ranks = [VALUES[card[:-1]] for card in cards]
    suits = Counter(card[-1] for card in cards)
    flush_suit = next((suit for suit, count in suits.items() if count >= 5), None)
    flush = [rank for card, rank in zip(cards, ranks) if card[-1] == flush_suit]
    if flush and (high := straight_high(flush)):
        return f"同花顺（{rank_name(high)} 高）"
    counts = Counter(ranks)
    groups = sorted(counts, key=lambda rank: (counts[rank], rank), reverse=True)
    best, runner = groups[:2]
    if counts[best] == 4:
        return f"四条 {rank_name(best)}"
    if counts[best] == 3 and counts[runner] >= 2:
        return f"葫芦（三条 {rank_name(best)} 加一对 {rank_name(runner)}）"
    if flush:
        return f"同花（{rank_name(max(flush))} 高）"
    if high := straight_high(ranks):
        return f"顺子（{rank_name(high)} 高）"
    if counts[best] == 3:
        return f"三条 {rank_name(best)}"
    if counts[best] == counts[runner] == 2:
        return f"两对 {rank_name(best)} 和 {rank_name(runner)}"
    if counts[best] == 1:
        return f"高牌 {rank_name(best)}"
    board_ranks = sorted(set(ranks[2:]), reverse=True)
    if best not in ranks[:2]:
        detail = "公共牌成对"
    elif ranks[0] == ranks[1]:
        detail = "超对" if best > board_ranks[0] else "口袋对"
    else:
        index = board_ranks.index(best)
        labels = ("顶对", "第二对", "第三对", "第四对", "底对")
        detail = "底对" if index == len(board_ranks) - 1 else labels[index]
    return f"一对 {rank_name(best)}（{detail}，牌面最高 {rank_name(board_ranks[0])}）"


def mislabels_top_pair(made_hand, reason):
    """Catch a direct claim about the hero, while allowing discussion of an opponent's top pair."""
    if not made_hand.startswith("一对 ") or "顶对" in made_hand:
        return False
    return bool(re.search(r"(?:^|[，。；、：,:;\s])(?:你(?:目前|现在|这里|手中|手里)?"
                          r"(?:有|是|持有|拿着|握有|击中)|你的手牌是|手持|手握)顶对", reason))
