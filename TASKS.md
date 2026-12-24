# Project Task Checklist

**Project:** Comparateur intelligent des prix d’électroménager  
**Team:** Mohammed Bouloud and Maryam EL HAJJY

Organized around the six required CRISP-DM phases. Implementation steps below operationalize the assignment; they are not additional requirements imposed by the instructor.

## 1. Business Understanding

- [x] Write the note de cadrage: problem, users, objectives, scope, and success criteria.
- [x] Choose appliance categories and retailers to compare.
- [x] Define both targets: same-product matching and a price decrease of at least 10% within 15 days.
- [x] Specify price treatment: shipping, coupons, promotions, and retailer-specific versus cheapest cross-retailer price.

## 2. Data Collection and Understanding

- [x] Identify accessible sources across multiple retailers.
- [x] Build automated collection; topic 5 specifies daily scraping.
- [x] Collect 500–1,000 products with prices across retailers, not merely 500–1,000 price observations. **535 rule-validated multi-retailer products** (automated rule validation, 24 Dec 2026).
- [x] Obtain timestamped historical prices for retrospective price-drop prediction; verify provenance and sufficient coverage. **Moroccan `external15` panel: 16,395 rows, 19 products, 2018–2026, 15,997 complete 15-day windows.**
- [x] Collect relevant attributes: brand, model/reference, capacity, energy class, price, promotion information, source URL, observation date, and availability.
- [x] Obtain store locations for the map (verified location evidence plus approximate candidates).
- [x] Explore missing values, duplicates, category balance, source coverage, and historical depth.

Data phase completed 2026-12-24: 3,165 listings, 9,678 observations, 13 retailers (latest observation 2026-12-22).

## 3. Data Preparation

- [x] Normalize names, product references, brands, units, currencies, and dates.
- [x] Resolve duplicates and malformed records while preserving raw data.
- [x] Separate canonical products, retailer listings, timestamped price observations, and stores in the schema.
- [x] Annotate product pairs as same product / different product for matching (125 human-confirmed products plus 535 automated rule-validated groups; provenance disclosed separately).
- [x] Construct historical price-drop labels using the following 15 days; define the baseline and exact window boundaries (`external15` 15-day windows).
- [x] Treat incomplete outcome windows as unknown rather than no-drop labels.
- [x] Create training/evaluation partitions that prevent duplicate-product and future-data leakage.

## 4. Modeling

- [x] Implement the cross-retailer product matcher (`training_rule_based_535_v1`).
- [x] Implement the 15-day price-drop predictor (`external15_price_drop_v5`, MAD panel).
- [x] Compare at least three models, as required by the brief (TF-IDF / LR / HistGB matching; six price candidates + Dummy prior).
- [x] Tune selected models and save their preprocessing with the model artifacts.
- [ ] Clarify with the instructor whether three models means per task or overall; the brief does not explicitly resolve this. Evaluate both tasks regardless.

## 5. Evaluation and Interpretation

- [x] Perform cross-validation appropriate to each task, respecting time for price predictions and accounting for overlapping outcome windows.
- [x] Justify evaluation metrics for each task.
- [x] Compare results against simple baselines.
- [x] Analyze incorrect matches and incorrect price-drop predictions.
- [x] Explain model behavior through SHAP or feature importance, as appropriate (`interpretation_shipped_models_20261224.json`; historical SHAP kept).
- [x] Document limitations, including sparse histories and uncertain matches.

## 6. Application and Deployment

- [x] Enable appliance search/selection and comparison of matched retailer offers.
- [x] Display price-drop predictions separately from observed prices (product-page v5 block + replay).
- [x] Include at least one geospatial map in the deployed application.
- [x] For the brief's suggested store map, show nearby stores and product prices/availability only where supported by verified data (online-only disclaimer; no in-store stock claimed).
- [x] Deploy the application and document setup and usage.

## 7. Deliverables and Submission

- [x] Prepare the report, including the note de cadrage and all six CRISP-DM phases.
- [x] Provide the structured dataset (SQLite + derived CSVs + `run14_catalog/raw_tables/` + MAD external15 panel).
- [x] Provide the documented deployed application.
- [x] Put deliverables on GitHub and include the deployed application URL.
- [x] Prepare a 15-minute presentation (13-slide PDF + aligned editable PPTX).
- [ ] Have the team leader send the repository link through Teams to fadil@ehtp.ac.ma by December 18, 2026 (professor's extension reported by Mohammed on December 7; supersedes the original December 12 deadline).
- [ ] Prepare for the project presentation and course assessment on December 14, 2026.

## First Priority

Validate retailer data access and historical coverage before building the interface. These determine whether both modeling tasks can be completed credibly.

## References

- `instructions.md`: submission and presentation/course-assessment dates.
- `Capstone Project Data-Science GIS-v2026.pdf`: general requirements on PDF page 1; topic 5 on PDF page 2.
