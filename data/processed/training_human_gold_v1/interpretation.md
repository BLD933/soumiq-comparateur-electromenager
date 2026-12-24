# Matching model interpretation (brief: "SHAP, importance des variables")

Artifact: `models/matcher_pipeline.joblib` (Logistic Regression selected by `scripts/train.py`).
Computed 2026-12-11 on the strict-gate artifact: standardized LR coefficients
(input = 29 pair features, no missing-indicator columns in fitted pipeline) and
permutation importance (F1 scoring, 5 repeats) on the 50 held-out test pairs
from `matching_evaluation.partitions.held_out.test_pair_indices`.

## Coefficients (largest absolute)

| Feature | Coefficient |
|---|---:|
| reference_equal | +2.694 |
| reference_char_jaccard | +1.859 |
| tfidf_cosine | +0.511 |
| finish_conflict | -0.382 |
| capacity_conflict | -0.279 |
| finish_equal | +0.240 |
| title_token_jaccard | +0.240 |
| capacity_equal | +0.228 |

## Permutation importance on test pairs (F1 drop)

| Feature | Importance |
|---|---:|
| reference_equal | 0.285 ± 0.049 |
| reference_char_jaccard | 0.010 ± 0.008 |
| all other features | ~0.000 |

## Interpretation

The selected model is dominated by exact full-reference equality. This explains
the perfect CV/test F1 (1.000): positives in this dataset share the full
normalized reference and negatives differ in reference by construction, so
`reference_equal` alone separates the classes. Shuffling any other feature
does not change predictions. These perfect scores must therefore not be
reported as general matching performance; they measure dataset construction.
TF-IDF cosine (test F1 0.690, no reference_equal feature) is the less trivial
signal. A harder evaluation needs negatives with the same reference but
different variant (capacity/finish/edition conflicts), which the current
negative set does not contain.
