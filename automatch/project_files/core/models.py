"""models.py: the local judge models on offer, lightest to heaviest.

Standard library only, because the setup wizard imports this before anything
else is installed. Heavier judges score more sharply but need more GPU and RAM;
only the chosen one is ever downloaded.
"""
# (name, tier, who it's for, approx download size)
JUDGE_TIERS = [
    ("llama3.1:8b",  "light",    "no graphics card, or a small one", "~4.9GB"),
    ("mistral-nemo", "balanced", "a graphics card with about 8GB",          "~7GB"),
    ("qwen2.5:14b",  "sharp",    "a graphics card with about 12GB",         "~9GB"),
    ("qwen2.5:32b",  "max",      "a graphics card with 24GB or more",       "~20GB"),
]
JUDGE_NAMES = [t[0] for t in JUDGE_TIERS]
# new jobs a run to recommend when the graphics card fits each tier; 0 = no limit
TIER_JOBS = (150, 300, 800, 0)
MIN_JOBS = 25           # the least the setup takes: fewer leave nothing to rank
FALLBACK_JUDGE = "mistral-nemo"   # when config.yaml can't be read during setup
