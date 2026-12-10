# Licence for the item files of hu-morph-minimal-pairs

The files in this directory (`pairs-v1.0.jsonl`, `review-v1.0.tsv`, `manifest-v1.0.json`) are licensed under the

**Creative Commons Attribution-ShareAlike 4.0 International Licence (CC BY-SA 4.0)**
<https://creativecommons.org/licenses/by-sa/4.0/>

This is an **exception** to the CC BY 4.0 licence that covers the rest of the repository's non-code
content ([LICENSE-DATA.md](../../../LICENSE-DATA.md)). The item file is an adaptation of a ShareAlike
source, so adaptations of it must be shared under the same terms.

Copyright (c) 2026 K3Net Kft. (<https://k3.hu>) — DocAI (<https://docai.hu>), for the selection,
the wrong forms, the carrier sentences and the review.

## Attribution of the sources

- The lemmas and the correct inflected forms come from **UniMorph** `hun`
  (<https://github.com/unimorph/hun>), licensed under CC BY-SA 3.0, itself derived from **English
  Wiktionary** (<https://en.wiktionary.org>), © Wiktionary contributors, CC BY-SA. CC BY-SA 3.0
  permits adaptations under a later version of the licence.
  Kirov, C. et al. (2018). UniMorph 2.0: Universal Morphology. *LREC 2018*.
  Batsuren, K. et al. (2022). UniMorph 4.0: Universal Morphology. *LREC 2022*.
- The form counts (`counts`, `lemma_count`, `lemma_pmw`, frequency bands) were computed from the
  **Hungarian Wikipedia** dump of 2023-11-01. No Wikipedia text is included.
- The Hayes & Londe (2006) web counts were used as a filter and to set the direction of class H2;
  they are not included.

## How to attribute

> **hu-morph-minimal-pairs v1.0** — DocAI Evals, DocAI by K3Net Kft., <https://docai.hu> — CC BY-SA 4.0;
> based on UniMorph `hun` (Kirov et al. 2018; Batsuren et al. 2022) from English Wiktionary, CC BY-SA.

The code in [`../tools/`](../tools/) is MIT-licensed like the rest of the repository's code
([LICENSE](../../../LICENSE)).
