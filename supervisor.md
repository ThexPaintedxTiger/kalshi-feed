# Supervisor report
Checked 2027-01-02 12:27 UTC · pretend money only

## STARTING
It is running. Results this small are mostly luck, good or bad.

## The goal (v2)
**Find out, with pretend money only, whether buying likely sports outcomes at 80-95 cents makes money after fees.**

- **Done when:** 300 settled paper bets over at least 30 days, with profit still above zero after allowing for luck.
- **Not the goal:** Winning often, betting more, or reaching a dollar target. No real money until the owner approves it.

## Progress
| | Now | Target | |
|---|---|---|---|
| Settled bets | 0 | 300 | ░░░░░░░░░░ |
| Days with results | 0 | 30 | ░░░░░░░░░░ |
| Wins | 0 | 0.0 to break even so far | |
| Return after fees | - | likely range above 0% | - to - |
| Pretend money | $10.17 | stops at $5.00 | 11 bets open |

Too early to estimate a finish date.

What old games say: This same rule on 12,677 old games (late November to January 2) returned -1.9% after fees, likely range -2.6% to -1.2%. Replaying 300-bet tests on those games, about 1 in 1,000 passed and 7 in 10 hit the $5 stop first.

## The team
| Bot | Job | On the same goal? | Last seen |
|---|---|---|---|
| Trader | places paper bets from the $10 | yes | 1 min ago |
| Practice tester | same rule, outside the $10: 13 settled, +11.2% | yes | 1 min ago |
| Supervisor | checks, flags, pauses, restarts | yes | now |
| Kalshi data feed | separate research, supplies the sports list | separate goal | 22 min ago |
| Old Paper Desk (crypto) | retired: it lost $24.43 in pretend money | no | off |

## Flags
- None.

## Practice tests (separate, never touch the $10)
| Practice test | Orders waiting | Bets open | Settled | Won | Needed to break even | Return after fees | Likely range | Status |
|---|---|---|---|---|---|---|---|---|
| Wait for a better price | 55 | 0 | 0 | 0 | 0.0 | - | - to - | just started (mostly luck) |
| Fight favorites, one cent better | 0 | 0 | 0 | 0 | 0.0 | - | - to - | just started (mostly luck) |

Details: [paper_tests.md](paper_tests.md)

## Were bets settled correctly?
No settled bet is 12 hours old yet, so none has had its second look.

## Fixed this check
- Nothing needed fixing.

## Why the last run skipped bets
too thin: 9620, same game: 146, wide price gap: 30.
