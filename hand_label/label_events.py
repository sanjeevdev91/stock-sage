"""
hand_label/label_events.py
---------------------------
Interactive CLI tool to hand-label classified events.
This produces the accuracy metric you cite on your resume:
"Validated classifier on 50 hand-labelled events — achieved XX% accuracy"

How it works:
  1. Shows you events that have been classified by Groq
  2. Shows Groq's prediction (sentiment + impact + reasoning)
  3. You enter your own label: b (bullish) / n (bearish) / u (neutral)
  4. Stores your label in the hand_labels table
  5. After labelling, run compute_accuracy() to get your metric

Usage:
  python hand_label/label_events.py          ← start labelling
  python hand_label/label_events.py --report ← print accuracy report
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sqlite3
import argparse
from database.db_manager import get_connection, init_db

# ── Create the hand_labels table (separate from main schema — it's an eval tool) ──

CREATE_LABELS_TABLE = """
CREATE TABLE IF NOT EXISTS hand_labels (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    classified_event_id  INTEGER NOT NULL UNIQUE,
    human_sentiment      TEXT    NOT NULL CHECK (human_sentiment IN ('bullish','bearish','neutral')),
    human_impact         TEXT    CHECK (human_impact IN ('low','medium','high')),
    labelled_at          TEXT    NOT NULL DEFAULT (datetime('now')),
    notes                TEXT
);
"""

SHORTCUT_MAP = {
    "b": "bullish",
    "n": "bearish",  # n for negative
    "u": "neutral",  # u for undecided/neutral
    "bullish":  "bullish",
    "bearish":  "bearish",
    "neutral":  "neutral",
}

IMPACT_MAP = {
    "h": "high",
    "m": "medium",
    "l": "low",
    "high": "high", "medium": "medium", "low": "low",
}


def setup_labels_table():
    with get_connection() as conn:
        conn.execute(CREATE_LABELS_TABLE)
        conn.commit()


def get_unlabelled_events(limit: int = 50) -> list[dict]:
    """Events classified by Groq but not yet hand-labelled."""
    sql = """
        SELECT
            c.id            AS classified_id,
            c.sentiment     AS groq_sentiment,
            c.impact_level  AS groq_impact,
            c.confidence_score,
            c.reasoning,
            r.symbol,
            r.title,
            r.description,
            r.source,
            r.published_at
        FROM   classified_events c
        JOIN   raw_events r ON r.id = c.raw_event_id
        LEFT JOIN hand_labels h ON h.classified_event_id = c.id
        WHERE  h.id IS NULL
        ORDER  BY c.classified_at ASC
        LIMIT  ?
    """
    with get_connection() as conn:
        rows = conn.execute(sql, (limit,)).fetchall()
    return [dict(row) for row in rows]


def save_label(classified_id: int, sentiment: str, impact: str, notes: str = ""):
    with get_connection() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO hand_labels
                (classified_event_id, human_sentiment, human_impact, notes)
            VALUES (?, ?, ?, ?)
        """, (classified_id, sentiment, impact, notes))
        conn.commit()


def run_labelling_session():
    """Interactive CLI labelling loop."""
    setup_labels_table()
    events = get_unlabelled_events(limit=60)

    if not events:
        print("✅ All classified events have been labelled! Run --report to see accuracy.")
        return

    print(f"\n🏷  Hand-labelling session — {len(events)} events to label")
    print("   Shortcuts: b=bullish  n=bearish  u=neutral  s=skip  q=quit")
    print("   Impact:    h=high  m=medium  l=low")
    print("=" * 70)

    labelled = 0
    for i, event in enumerate(events, 1):
        print(f"\n[{i}/{len(events)}] {event['symbol']} — {event['source']}")
        print(f"  TITLE:      {event['title']}")
        if event['description']:
            print(f"  DESC:       {event['description'][:100]}")
        print(f"  GROQ SAYS:  {event['groq_sentiment'].upper()} / {event['groq_impact'].upper()} "
              f"(conf={event['confidence_score']:.2f})")
        print(f"  REASONING:  {event['reasoning'][:120]}")
        print()

        # Get human sentiment
        while True:
            raw = input("  Your sentiment [b/n/u/s=skip/q=quit]: ").strip().lower()
            if raw == "q":
                print(f"\n⏸  Labelling paused. {labelled} events labelled this session.")
                return
            if raw == "s":
                break
            sentiment = SHORTCUT_MAP.get(raw)
            if sentiment:
                break
            print("  ❌ Invalid. Enter b, n, u, s, or q.")

        if raw == "s":
            continue

        # Get human impact
        while True:
            raw_impact = input("  Your impact [h/m/l]: ").strip().lower()
            impact = IMPACT_MAP.get(raw_impact)
            if impact:
                break
            print("  ❌ Invalid. Enter h, m, or l.")

        notes = input("  Notes (optional, Enter to skip): ").strip()

        save_label(event["classified_id"], sentiment, impact, notes)
        labelled += 1

        match = "✅" if sentiment == event["groq_sentiment"] else "❌"
        print(f"  {match} Saved: {sentiment} / {impact}")

    print(f"\n✅ Session complete. {labelled} events labelled.")


def compute_accuracy():
    """Print accuracy report comparing Groq predictions to human labels."""
    setup_labels_table()

    sql = """
        SELECT
            c.sentiment     AS groq_sentiment,
            c.impact_level  AS groq_impact,
            h.human_sentiment,
            h.human_impact,
            r.symbol,
            r.title
        FROM   hand_labels h
        JOIN   classified_events c ON c.id = h.classified_event_id
        JOIN   raw_events r ON r.id = c.raw_event_id
    """
    with get_connection() as conn:
        rows = [dict(r) for r in conn.execute(sql).fetchall()]

    if not rows:
        print("No hand labels found — run the labelling session first.")
        return

    n = len(rows)

    # Sentiment accuracy
    sent_correct = sum(1 for r in rows if r["groq_sentiment"] == r["human_sentiment"])
    sent_acc = sent_correct / n

    # Impact accuracy
    impact_correct = sum(1 for r in rows if r["groq_impact"] == r["human_impact"])
    impact_acc = impact_correct / n

    # Per-class breakdown
    from collections import defaultdict
    per_class = defaultdict(lambda: {"total": 0, "correct": 0})
    for r in rows:
        label = r["human_sentiment"]
        per_class[label]["total"] += 1
        if r["groq_sentiment"] == label:
            per_class[label]["correct"] += 1

    print("\n" + "=" * 60)
    print(f"📊 ACCURACY REPORT — {n} hand-labelled events")
    print("=" * 60)
    print(f"\n  Sentiment accuracy:  {sent_correct}/{n} = {sent_acc:.1%}")
    print(f"  Impact accuracy:     {impact_correct}/{n} = {impact_acc:.1%}")

    print("\n  Per-class sentiment accuracy:")
    for cls, data in sorted(per_class.items()):
        cls_acc = data["correct"] / data["total"] if data["total"] else 0
        bar = "█" * int(cls_acc * 20)
        print(f"    {cls:<10} {data['correct']:>2}/{data['total']:>2}  {cls_acc:.1%}  {bar}")

    # Confusion matrix (simple text)
    classes = ["bullish", "bearish", "neutral"]
    print("\n  Confusion matrix (rows=human, cols=Groq):")
    print(f"  {'':>10}", end="")
    for c in classes:
        print(f"  {c[:7]:>7}", end="")
    print()
    for true_cls in classes:
        print(f"  {true_cls:>10}", end="")
        for pred_cls in classes:
            count = sum(
                1 for r in rows
                if r["human_sentiment"] == true_cls and r["groq_sentiment"] == pred_cls
            )
            print(f"  {count:>7}", end="")
        print()

    print(f"\n  Resume-ready metric:")
    print(f"  \"Validated Groq LLM classifier on {n} hand-labelled Indian stock")
    print(f"   market events — achieved {sent_acc:.0%} sentiment accuracy\"")
    print("=" * 60)


if __name__ == "__main__":
    init_db()

    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true",
                        help="Print accuracy report instead of labelling")
    args = parser.parse_args()

    if args.report:
        compute_accuracy()
    else:
        run_labelling_session()