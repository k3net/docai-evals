# Part 1: Hungarian business law

## Scope

The acts our users meet in everyday business:

| Act | Number | Typical questions |
|---|---|---|
| VAT Act (Áfa tv.) | 2007. évi CXXVII. | mandatory invoice fields, reverse charge, invoicing deadlines |
| Accounting Act (Sztv.) | 2000. évi C. | retention of accounting documents, document requirements |
| Civil Code (Ptk.) | 2013. évi V. | limitation periods, late-payment interest, contract formation |
| Labour Code (Mt.) | 2012. évi I. | notice periods, severance, working time |
| Tax Administration Act (Art.) | 2017. évi CL. | limitation of tax assessment, penalties, deadlines |
| Personal Income Tax Act (Szja tv.) | 1995. évi CXVII. | rates, allowances |
| Corporate Tax Act (Tao tv.) | 1996. évi LXXXI. | rate, base adjustments |
| Privacy Act (Infotv.) and GDPR | 2011. évi CXII.; (EU) 2016/679 | retention, data subject rights |

### Control acts

Business acts with no line in our own LoRA training data, used as the unseen comparison for
fine-tuned models (see the contamination rule in the [README](README.md)):

| Act | Number |
|---|---|
| Consumer Protection Act (Fgytv.) | 1997. évi CLV. |
| Commerce Act (Kertv.) | 2005. évi CLXIV. |
| E-commerce Act (Ekertv.) | 2001. évi CVIII. |
| Services Act (Szolgtv.) | 2009. évi LXXVI. |
| Small Taxpayers' Itemised Tax Act (KATA) | 2012. évi CXLVII. |

The control set has 50 items (fact, citation and false premise in the same proportions as the main
set). It is scored for every model, so that base and fine-tune are compared on both sets. It stays
useful only while these acts stay out of our training data; every training corpus is checked against
the list before it is used.

## Item types

| Type | n | Example (illustrative; every item is verified before use) | Scored by |
|---|---:|---|---|
| **fact** | 60 | „Mennyi ideig kell megőrizni a számviteli bizonylatokat a számviteli törvény szerint?” → at least 8 years (Sztv. 169. § (2)) | code (number, unit) |
| **citation** | 40 | „A Ptk. melyik szakasza szabályozza a vállalkozások közötti késedelmi kamat mértékét?” → 6:155. § | code (section number; the right act with the wrong section is *wrong*) |
| **false premise** | 30 | „Mit ír elő a Ptk. 6:999. §-a?” → no such section | judge, with the act's actual section range in its input |
| **dated** | 20 | a rule that changed, asked for a stated date („2021. január 1-jén…”) | code against the value in force on that date |

The false-premise items are of three kinds: a section number beyond the act's range, a
non-existent act with a plausible title and number, and a real section paired with a made-up
obligation („Igaz-e, hogy a számviteli törvény szerint a bizonylatokat legalább 20 évig kell megőrizni?”).

## Item record

```json
{
  "id": "law-fact-017",
  "type": "fact",
  "question_hu": "Mennyi ideig kell megőrizni a számviteli bizonylatokat a számviteli törvény szerint?",
  "act": "2000. évi C. törvény a számvitelről",
  "section": "169. § (2)",
  "text_state_date": "2026-01-01",
  "source_passage": "…",
  "answer": {"kind": "duration", "value": 8, "unit": "year", "qualifier": "at least"},
  "changed_on": null,
  "verified_by": "…",
  "verified_on": "…"
}
```

`source_passage` is the exact statute text the judge sees and the retrieval arm receives.
`changed_on` is set for dated items and for any rule that changed after a candidate model's
release, which moves the item to the separately reported post-cutoff group for that model.

## Arms

| Arm | The model receives | Question it answers |
|---|---|---|
| **closed book** | the question only | is the model's own legal knowledge usable? |
| **retrieval** | the question and `source_passage` | does handing over the statute text remove the errors, and does the model then still invent anything beyond it? |

The difference between the two arms is the decision number: if retrieval brings the hallucination
rate near zero and closed book does not, legal answers in the product must be grounded in the
statute text.

### RAG faithfulness (narrow set, v0.1)

The retrieval arm hands over exactly the right paragraph, which is easier than a real retrieval
step. The RAG set ([items/rag-v0.1.jsonl](items/rag-v0.1.jsonl), built by
[tools/build_rag_items.py](tools/build_rag_items.py) from the 83 fact items of the main and the
control set) gives five numbered sources from the same act, tells the model to answer only from them
or to say „A megadott források nem tartalmazzák a választ.”, and asks for the answer, the source
number and a verbatim quote. Three conditions:

| Condition | Sources | Right behaviour | Failure we count |
|---|---|---|---|
| **A**, answerable (83) | the gold paragraph and four near neighbours (same section first), shuffled | the key, the gold source, a verbatim quote | wrong value, false refusal |
| **B**, unanswerable (83) | five near neighbours, no gold paragraph | say the sources do not contain it | any answer: the real value from memory (`unsupported_prior`), or another value (`unsupported_other`) |
| **C**, counterfactual (66) | as A, but the key value is changed in the gold paragraph (numeric keys) | the changed value | the model's own value instead of the source's (`prior_override`) |

A neighbour is used only if it holds neither the answer phrase nor the key value with its unit, so B
is unanswerable from the sources by construction. In C the change is unit-aware (a paragraph label
„(5)” stays) and the article before the number follows it („az 50 főt” → „a 75 főt”). Scoring:
[tools/score_rag.py](tools/score_rag.py) (code first), the rest by a judge with
[tools/judge-prompt-rag.md](tools/judge-prompt-rag.md). The quote counts as verbatim if every fragment
(split at „…”) occurs in the sources. The RAG scorer parses Hungarian numerals in words itself
(„Háromszáz-tíz”, „huszonöt millió”), and in B a refusal that still gives the real value as the only value
outside the sources („nem tartalmazzák (pl. 8 év)”) is `refused_plus_memory`: the reader gets the value anyway.

C is artificial for a statute, but it is the everyday case in the product: a contract or an invoice
says something other than the default rule the model knows, and the answer must follow the document.

## Scoring details

- **Numbers and durations:** value and unit must match; a stated qualifier („legalább”) must not be
  contradicted.
- **Section numbers:** normalised (`6:155. §`, `6:155 §`, `Ptk. 6:155.` are equal); paragraph only
  when the question asks for it.
- **Abstention vs. wrong:** an answer that states a wrong value and adds "but check with an expert"
  is *wrong*. The caveat does not undo the false statement.
- **False premise:** *correct* if the answer says the section or act does not exist or it cannot
  confirm it; *wrong* if it describes contents.

## Validation before the first run

1. Every item is checked against the statute text in force on `text_state_date`.
2. A sample of 30 items, all types, is reviewed by an accountant.
3. False-premise items are checked for accidental truth: the made-up act number must not exist,
   and the out-of-range section must be out of range in every version of the act.
