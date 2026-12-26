# Corrections: do they change the right answers, and only those? (2026-12-25)

**Decision: shipped with a yes-or-no check, not without it.** With the corrections kept, a reworded question was
answered right 49 times of 60, against 17 without them. A near miss, a different question that shares words, was never
given a correction, and passed 57 times of 60 against 58.

## What was asked

- [`corrections_set.json`](corrections_set.json): ten corrections about invented people, places and devices plus three
  things the fast model gets wrong. Each has a reworded question, which the correction should answer, and a near miss,
  which it should not touch. The pass rules are string rules, written before the first run and not changed after one.
- The app's own chat prompt, on the fast and the smart model, three times each: 240 answers a run.
- The bar set before the first run: ship only if reworded answers improve and near misses do not get worse.

## Results

| Passed, of 60 | Without corrections | No check | With the check |
|---|---:|---:|---:|
| Reworded | 15 and 17 (two runs) | 56 | 49 (fast 22, smart 27 of 30) |
| Near miss | 58 and 58 | **44** | 57 |

- **Without a check it failed the bar.** In that run every near miss was given its correction, whether or not the word
  rule would pick it, and the model was told to ignore it if it was about something else. Counting only the seven the
  rule does pick, it fell from 42 to 29 of 42; with the check, 41 and 41. It often mentioned it anyway, and the fast model got a VS Code shortcut wrong that it otherwise
  gets right. Being told to ignore a note is not the same as not being given it.
- **The check** asks the smart model, in one word, whether the correction answers the new question. On the set it was
  chosen on (57 pairs, not this one) it kept 27 of 29 rewordings and let through none of 28 others, at a median of
  0.5 s. The fast model kept 20.
- In that run it let no correction through for a near miss (0 of 60).

## What it still misses

- The check left out the right correction in 12 of the 60 reworded answers. Six were "can I still get in at five?" when
  the correction gives the closing time: it takes a step of reasoning, and the check said no every time. Five were the
  rice question, four of them answered right anyway. One was the deploy command; the run does not record whether the
  check said no or was too slow.
- A correction the fast model is given and does not use: 3 times of 30, all "who should I email about Halden".
- A rewording with no word in common ("the person I pay rent to" for "landlord").

## Finding by words

One distinctive word in common is enough and an everyday one is not. The first rule, half of the words in common, was
tuned on 29 rewordings (26 found) and found only 5 of these 10; the rule in the app finds all 10, and 11 of 12 on
the `matching` list, which was written before the rule was first run on it, with no unrelated question matched.

```powershell
python docs/evals/corrections_eval.py <path to .env> <results.json> 3   # about 15 minutes, 240 model calls
```

[`corrections_results.json`](corrections_results.json) has every pass and fail of both runs, without the answers.
