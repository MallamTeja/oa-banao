# Returns risk: call, don't hold

**To:** Ritu Deshpande, Head of D2C Operations (cc Farhan, Meenal, Tanmay)

## The decision

Do not hold flagged orders. Call them instead.

The tool is built and works. But two parts of the ask would cost money as written.

**95% accuracy is the wrong target.** About 1 order in 9 comes back. A "model" that says *nothing will come back* is already 88.5% accurate and catches zero returns. In your data, the only way to reach 99% was to read the return pickup booking. That booking is made *after* the customer asks to return, so it is useless at dispatch. A 95% figure would have been fake. I judged the tool on two things instead: does it put real returns at the top of the list, and does acting on that list make money.

**Holding costs more than it saves.** Your policy says 12% of orders held over a day get cancelled, and most flagged orders are good orders.

## The number

Tested on the 2,126 most recent orders (April to June 2026), which the tool had never seen:

- It flags just under a third of orders.
- Of every 10 orders it flags, about 2.5 come back, against about 1 in 9 overall.
- It catches 2 of every 3 returns (164 of 245).
- It misses customers with a clean history who return anyway. Nothing in the data warns about them.

## The rupees

| Plan | Per month (about 700 orders) |
|---|---|
| **Call flagged orders** (about 220 calls at Rs 45) | **+Rs 12,000 net**, about Rs 1.44 lakh a year |
| Call every order | +Rs 1,000 net |
| Hold flagged orders | Saves about Rs 7,500 in returns; puts about **Rs 2.2 lakh** of good orders' revenue at risk |

Holding would also delay about 90 Shield members a month, Meenal's best customers.

For Farhan: the tool costs **Rs 0 per order**. It runs on a laptop with no paid outside service. The only cost that grows with volume is the calls, already counted above.

## What to do next week

1. **Start calls on flagged orders next week, as a fair test.** Call a random half of flagged orders and leave the other half alone. About 220 orders a month get flagged, so a reliable answer needs roughly three months (about 330 orders in each half). Check after two weeks only that the calls run smoothly, not whether they work. This measures the real effect of a call, our biggest unknown (the 35% comes from a small pilot).
2. **Shield members: call, never hold.** The screen says this on every Shield order.
3. **Fix the payment gateway.** October festive orders were stored 100 times too high (paise, not rupees). I corrected the data; the gateway still needs fixing.
4. **Keep a dispatch-day copy of each order.** The service system overwrites status after a return starts. That is what made a "99% model" possible on paper.
5. **Review in two weeks for operations, and at three months for the money:** then widen or narrow the list.
