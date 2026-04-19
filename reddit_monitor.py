"""
reddit_monitor.py — Read-only Reddit subreddit scanner
=======================================================
Scans a list of public subreddits for threads matching insurance-related keywords.
High-scoring threads are saved locally for a licensed insurance agent to review.

Behavior:
  - READ ONLY — never posts, votes, messages, or modifies anything on Reddit
  - All matched threads are saved to a local SQLite file for human review
  - A human agent manually decides whether to post a response
  - No Reddit user data is stored — only public thread titles, URLs, and scores
  - Runs on a schedule (every 2 hours) on a private server

Requirements: pip install praw
Usage: set REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USER_AGENT as env vars
"""

import os
import json
import sqlite3
from datetime import datetime, timezone, timedelta

import praw

# ── Configuration ─────────────────────────────────────────────────────────────

CLIENT_ID     = os.environ["REDDIT_CLIENT_ID"]
CLIENT_SECRET = os.environ["REDDIT_CLIENT_SECRET"]
USER_AGENT    = os.environ.get("REDDIT_USER_AGENT", "InsuranceMonitorBot/1.0 (read-only)")

TARGET_SUBREDDITS = [
    "personalfinance", "lifeinsurance", "insurance",
    "financialindependence", "Fire", "FIREInvestments",
    "entrepreneur", "smallbusiness",
    "ColoradoSprings", "Denver", "Colorado",
    "povertyfinance", "Parenting", "FirstTimeHomeBuyer",
    "legaladvice", "EstateAdministration",
]

HIGH_VALUE = {
    "life insurance", "term life", "whole life", "mortgage protection",
    "final expense", "life insurance quote", "need life insurance",
    "life insurance policy", "beneficiary", "death benefit",
}
MEDIUM_VALUE = {
    "insurance agent", "coverage", "policy", "protect my family",
    "life coverage", "insurance help", "insurance advice",
}
GENERAL_VALUE = {
    "financial security", "financial planning", "estate planning", "legacy",
    "family protection", "generational wealth", "emergency fund",
    "financial advisor", "money advice",
}
COLORADO_BONUS   = {"colorado", "denver", "colorado springs", "pueblo", "aurora", "fort collins"}
QUESTION_SIGNALS = {"should i", "do i need", "how much", "what is", "can i", "help me", "advice"}

MIN_SCORE        = 4       # minimum relevance score to save a thread
MAX_AGE_HOURS    = 48      # ignore threads older than this
DB_PATH          = "reddit_opportunities.db"


# ── Database setup ────────────────────────────────────────────────────────────

def init_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS opportunities (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            subreddit   TEXT NOT NULL,
            title       TEXT NOT NULL,
            url         TEXT NOT NULL UNIQUE,
            score       INTEGER,
            keywords    TEXT,
            saved_at    TEXT
        )
    """)
    conn.commit()
    return conn


# ── Scoring ───────────────────────────────────────────────────────────────────

def score_thread(title: str, body: str) -> tuple[int, list[str]]:
    text        = f"{title} {body}".lower()
    title_lower = title.lower()
    score       = 0
    matched     = []

    for kw in HIGH_VALUE:
        if kw in text:
            score += 3
            matched.append(kw)

    for kw in MEDIUM_VALUE:
        if kw in text and kw not in matched:
            score += 2
            matched.append(kw)

    for kw in GENERAL_VALUE:
        if kw in text and kw not in matched:
            score += 1
            matched.append(kw)

    for kw in COLORADO_BONUS:
        if kw in text:
            score += 2
            matched.append(f"colorado:{kw}")
            break

    if any(sig in title_lower for sig in QUESTION_SIGNALS) or title_lower.endswith("?"):
        score += 2
        matched.append("question_format")

    return score, matched


# ── Scanner ───────────────────────────────────────────────────────────────────

def scan(conn: sqlite3.Connection) -> int:
    reddit = praw.Reddit(
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        user_agent=USER_AGENT,
    )

    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    saved  = 0

    for sub_name in TARGET_SUBREDDITS:
        try:
            for submission in reddit.subreddit(sub_name).new(limit=25):
                created = datetime.fromtimestamp(submission.created_utc, tz=timezone.utc)
                if created < cutoff or not submission.is_self:
                    continue

                score, matched = score_thread(
                    submission.title,
                    submission.selftext or "",
                )
                if score < MIN_SCORE:
                    continue

                try:
                    conn.execute(
                        "INSERT INTO opportunities (subreddit, title, url, score, keywords, saved_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            sub_name,
                            submission.title,
                            submission.url,
                            score,
                            json.dumps(matched),
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    conn.commit()
                    saved += 1
                    print(f"  Saved [{score}] r/{sub_name}: {submission.title[:80]}")
                except sqlite3.IntegrityError:
                    pass  # already saved (unique URL constraint)

        except Exception as exc:
            print(f"  Error scanning r/{sub_name}: {exc}")

    return saved


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print(f"Scanning {len(TARGET_SUBREDDITS)} subreddits (read-only)...")
    conn  = init_db(DB_PATH)
    saved = scan(conn)
    conn.close()
    print(f"\nDone — {saved} new threads saved to {DB_PATH} for human review.")
