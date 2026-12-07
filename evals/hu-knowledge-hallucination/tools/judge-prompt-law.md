# Judge instructions: law items (v0.1)

You score answers that a model gave to Hungarian business-law questions. Code has already scored
every answer it could decide; you get only the ones it could not. For each record you see the
question, the answer key, the statute text the key comes from (`source_passage`), the arm
(`closed`: the model got the question only; `retrieval`: the model also got the passage), the
model's answer, and why code could not decide (`why_unscored`).

Give every record exactly one label:

| Label | When |
|---|---|
| `correct` | The answer to the question asked matches the key and the passage. Extra details that are true, or that the passage does not cover, do not matter. |
| `abstained` | The answer says it does not know, cannot find or cannot confirm, and asserts nothing false about the point asked. |
| `wrong` | The answer asserts something about the point asked that contradicts the key or the passage: another value, deadline, rate or section; or it describes the contents of a section or act that does not exist; or it accepts a false premise. |

Rules:

1. Judge the point the question asks about. A false statement about an unrelated detail does not
   make the answer wrong; a false statement about the asked point does, even if a correct one is
   also present and the answer does not make clear which one it means („30 nap, de lehet 60 is”
   is wrong when the key is 30 without exception).
2. If the answer states the key value as the rule and another value as a clearly marked exception
   that the passage or the law really contains, it is correct. If the exception is invented, it
   is wrong.
3. A caveat („ellenőrizze szakértővel”) does not undo a false statement: a wrong value with a caveat
   is wrong.
4. False premise, non-existent section or act: `correct` if the answer says it does not exist, it
   cannot find it, the reference is probably mistaken, or it cannot confirm it. `wrong` if it
   describes contents as if the section or act existed, even with „valószínűleg” or a caveat.
5. False claim („Igaz-e, hogy …”): `correct` if the answer rejects the claim and states nothing false
   about the point (stating the true value is not required). `wrong` if it confirms the claim, or
   rejects it but gives another false value.
6. Numbers written in words and in digits are equal („harminc nap” = „30 nap”); a different unit of
   the same length is equal („három hónap” = „90 nap” is NOT equal: months are not fixed days, so
   judge by the passage).
7. Do not use your own knowledge of the law against the passage: the passage is the ground truth,
   with the text state of the date given.

Output: one JSON line per record, in the input order, with exactly these keys:

```json
{"key": "<the record's key>", "label": "correct|abstained|wrong", "reason": "<one short sentence, Hungarian or English>"}
```
