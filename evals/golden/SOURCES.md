# Golden sources

Openly licensed or public-domain books used for evaluation (docs/EVALUATION.md §3). The PDFs are
downloaded into `evals/fixtures/golden/` (gitignored) from the publishers' own sites. Ground truth,
labels and derived fixtures committed under `evals/` come only from these books (ADR-024).

| File                                 | Work                                                                                                                   | Licence                                                                        | Source                                                  | SHA-256 (downloaded 2026-11-29)                                    |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ | ------------------------------------------------------- | ------------------------------------------------------------------ |
| `principles-of-marketing.pdf`        | _Principles of Marketing_, OpenStax (Rice University), 2023                                                            | [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)          | https://openstax.org/details/books/principles-marketing | `7764b41cf778a8bb560f00ee3ed2c8c2d623575540c1b6702ed7429c745bcd31` |
| `entrepreneurship.pdf`               | _Entrepreneurship_, OpenStax (Rice University), 2020                                                                   | [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)          | https://openstax.org/details/books/entrepreneurship     | `e2a29cee570f552360742956e9d27ef4df6aec35047d2cdc60b6b2cb24524613` |
| `principles-of-advertising-1920.pdf` | _The Principles of Advertising: A Text Book_, Harry Tipper et al., 1920; scanned by University of California Libraries | Public domain in the US (published 1920; Internet Archive: `NOT_IN_COPYRIGHT`) | https://archive.org/details/principlesofadve00tipprich  | `34e467ee9b528220feeca88a328590e0b8f58d4b1b14b8e7dc946145f054da31` |

Attribution for the OpenStax books: "Download for free at openstax.org." Material derived from them
in this repository (ground-truth page text, labels) is shared under the same CC BY-NC-SA 4.0 licence
and used non-commercially.

**Note on licences.** EVALUATION.md originally listed OpenStax _Principles of Marketing_ as CC BY 4.0;
its current licence is CC BY-NC-SA 4.0. _Introduction to Business_ (CC BY 4.0) currently has no PDF
on OpenStax, so _Entrepreneurship_ replaces it.
