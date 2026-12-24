# Mohammed Bouloud — Project Tasks

**Project:** Comparateur intelligent des prix d’électroménager

**Lead areas:** retailer collection, historical prices, price-drop prediction, and deployment.

Task IDs follow the order of the 41 checkboxes in `TASKS.md`. Each task has one primary owner across this file and `Maryam_EL_HAJJY.md`; ownership means coordinating completion, not doing all shared work alone. The master checklist remains the scope reference.

## 1. Scope and Collection

- [ ] **T02:** Choose appliance categories and retailers with Maryam, based on verified data access.
- [ ] **T04:** Specify shipping, coupon, promotion, availability, and retailer-specific versus cross-retailer price treatment; agree the rules with Maryam.
- [ ] **T05:** Identify accessible sources across multiple retailers and record provenance/access limitations.
- [ ] **T06:** Build automated collection; topic 5 specifies daily scraping. Preserve source context for collection failures.
- [ ] **T07:** Collect 500–1,000 products with prices across retailers, not merely that many price observations.
- [ ] **T08:** Obtain timestamped historical prices and verify provenance, observation frequency, and sufficient 15-day outcome coverage. Do not claim history is available until verified.
- [ ] **T09:** Collect brand, model/reference, capacity, energy class, price, promotion information, source URL, observation date, and availability where available.

**Handoff:** give Maryam a small representative sample early, followed by raw observations and a field dictionary. Do not wait for the entire collection before she starts normalization and matching.

## 2. Storage and Historical Labels

- [ ] **T13:** Resolve duplicates and malformed records while preserving raw observations. Use Maryam's normalization rules rather than creating a second implementation.
- [ ] **T14:** Define the schema for canonical products, retailer listings, price observations, and stores with Maryam. Keep stable identifiers and source traceability.
- [ ] **T16:** Construct historical price-drop labels using the following 15 days; document the baseline and exact window boundaries.
- [ ] **T17:** Treat incomplete outcome windows as unknown rather than negative labels; document adequate observation coverage.

**Handoff:** supply label audit examples and price histories keyed to stable listing IDs. Maryam supplies canonical-product assignments; retailer histories must remain distinguishable after matching.

## 3. Price-Drop Modeling and Shared Evaluation

- [ ] **T20:** Implement the 15-day price-drop predictor using only information available at prediction time.
- [ ] **T22:** Tune the price model and package its preprocessing; integrate Maryam's tuned matching model/preprocessing into reproducible saved artifacts.
- [ ] **T24:** Coordinate cross-validation for both tasks: implement chronological validation with overlapping-window safeguards for price prediction; include Maryam's product-grouped matching validation.
- [ ] **T28:** Explain price-model behavior through SHAP or feature importance as appropriate; combine Maryam's matching interpretation into the evaluation outputs.
- [ ] **T29:** Document limitations with Maryam, including historical coverage, observation gaps, uncertain matches, and leakage risks.

**Support Maryam:** provide price-model comparisons, justified metrics, baseline results, and error examples for T21, T25–T27 and the report. Both tasks need evaluation; model comparison is not solely Maryam's modeling workload.

## 4. Deployment and Delivery

- [ ] **T34:** Deploy the integrated application and document setup/usage with Maryam. Verify collection/training need not run on every UI interaction.
- [ ] **T36:** Provide the structured dataset, field dictionary, provenance, and a clear distinction between raw and derived data.
- [ ] **T37:** Package the documented deployed application as a final deliverable; verify the URL and reproducible setup instructions.
- [ ] **T38:** Put deliverables on GitHub and include the application URL; check that credentials are excluded.
- [ ] **T40:** Coordinate submission of the repository link by the actual team leader through Teams to fadil@ehtp.ac.ma **before December 12, 2026**. This coordination assignment does not designate the team leader.
- [ ] **T41:** Coordinate preparation for the presentation and course assessment on **December 14, 2026**; both teammates rehearse and understand the complete pipeline.

**Support Maryam:** write the collection, schema, price-model, evaluation, and deployment sections for her report assembly; contribute slides and present your work during the shared 15-minute presentation.

## Integration Agreement

Agree the schema before full implementation: stable product/listing/store IDs, timestamps/timezone, currency, missing-value semantics, label definition, and model input/output formats. Maryam's interface needs observed prices, timestamps, matching results, prediction scores, and explicit unknown states. Do not silently substitute fabricated history, store stock, or prediction outputs when data is missing.
