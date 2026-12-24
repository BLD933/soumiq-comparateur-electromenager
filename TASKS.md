# Project Task Checklist

**Project:** Comparateur intelligent des prix d’électroménager  
**Team:** Mohammed Bouloud and Maryam EL HAJJY

Organized around the six required CRISP-DM phases. Implementation steps below operationalize the assignment; they are not additional requirements imposed by the instructor.

## 1. Business Understanding

- [ ] Write the note de cadrage: problem, users, objectives, scope, and success criteria.
- [ ] Choose appliance categories and retailers to compare.
- [ ] Define both targets: same-product matching and a price decrease of at least 10% within 15 days.
- [ ] Specify price treatment: shipping, coupons, promotions, and retailer-specific versus cheapest cross-retailer price.

## 2. Data Collection and Understanding

- [ ] Identify accessible sources across multiple retailers.
- [ ] Build automated collection; topic 5 specifies daily scraping.
- [ ] Collect 500–1,000 products with prices across retailers, not merely 500–1,000 price observations.
- [ ] Obtain timestamped historical prices for retrospective price-drop prediction; verify provenance and sufficient coverage.
- [ ] Collect relevant attributes: brand, model/reference, capacity, energy class, price, promotion information, source URL, observation date, and availability.
- [ ] Obtain store locations for the map.
- [ ] Explore missing values, duplicates, category balance, source coverage, and historical depth.

Historical data removes the need to wait for new 15-day outcomes, but no historical source has been verified yet.

## 3. Data Preparation

- [ ] Normalize names, product references, brands, units, currencies, and dates.
- [ ] Resolve duplicates and malformed records while preserving raw data.
- [ ] Separate canonical products, retailer listings, timestamped price observations, and stores in the schema.
- [ ] Annotate product pairs as same product / different product for matching.
- [ ] Construct historical price-drop labels using the following 15 days; define the baseline and exact window boundaries.
- [ ] Treat incomplete outcome windows as unknown rather than no-drop labels.
- [ ] Create training/evaluation partitions that prevent duplicate-product and future-data leakage.

## 4. Modeling

- [ ] Implement the cross-retailer product matcher.
- [ ] Implement the 15-day price-drop predictor.
- [ ] Compare at least three models, as required by the brief.
- [ ] Tune selected models and save their preprocessing with the model artifacts.
- [ ] Clarify with the instructor whether three models means per task or overall; the brief does not explicitly resolve this. Evaluate both tasks regardless.

## 5. Evaluation and Interpretation

- [ ] Perform cross-validation appropriate to each task, respecting time for price predictions and accounting for overlapping outcome windows.
- [ ] Justify evaluation metrics for each task.
- [ ] Compare results against simple baselines.
- [ ] Analyze incorrect matches and incorrect price-drop predictions.
- [ ] Explain model behavior through SHAP or feature importance, as appropriate.
- [ ] Document limitations, including sparse histories and uncertain matches.

## 6. Application and Deployment

- [ ] Enable appliance search/selection and comparison of matched retailer offers.
- [ ] Display price-drop predictions separately from observed prices.
- [ ] Include at least one geospatial map in the deployed application.
- [ ] For the brief's suggested store map, show nearby stores and product prices/availability only where supported by verified data.
- [ ] Deploy the application and document setup and usage.

## 7. Deliverables and Submission

- [ ] Prepare the report, including the note de cadrage and all six CRISP-DM phases.
- [ ] Provide the structured dataset.
- [ ] Provide the documented deployed application.
- [ ] Put deliverables on GitHub and include the deployed application URL.
- [ ] Prepare a 15-minute presentation.
- [ ] Have the team leader send the repository link through Teams to fadil@ehtp.ac.ma by December 18, 2026 (professor's extension reported by Mohammed on December 7; supersedes the original December 12 deadline).
- [ ] Prepare for the project presentation and course assessment on December 14, 2026.

## First Priority

Validate retailer data access and historical coverage before building the interface. These determine whether both modeling tasks can be completed credibly.

## References

- `instructions.md`: submission and presentation/course-assessment dates.
- `Capstone Project Data-Science GIS-v2026.pdf`: general requirements on PDF page 1; topic 5 on PDF page 2.
