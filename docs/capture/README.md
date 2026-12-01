# Capture-recapture: how many bugs are left

Two teams hunt bugs apart in copies of the repository at the same commit, with the same brief
(`brief.md`): a fresh Claude subagent and Gemini. A bug both find is a recapture. If the teams
hunt independently, the share of A's bugs that B also found estimates the share of all bugs B
finds, so the bugs there are: Chapman's N = (n1 + 1)(n2 + 1) / (m + 1) - 1, with a 95 %
interval from Chao's log-normal form (`estimate.py`). Bugs hard for every hunter make N too low:
it is a floor on what is left, not a count.

Each round: every finding reproduced, then fixed with a test that fails first (`../bugs.md`),
then the next round on the fixed commit. `rounds.csv` holds the counts; `round<k>/` the teams'
findings and the matching.

    python3 docs/capture/estimate.py
