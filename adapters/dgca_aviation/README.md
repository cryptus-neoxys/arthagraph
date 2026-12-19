# DGCA scheduled domestic traffic

This offline intake accepts a reviewed transcription, **not a PDF or a live feed**. Obtain the month’s original from DGCA → Data & Reports → Domestic Air Transport → Air Traffic. Record the original URL, hash, page, publication/vintage and reviewer alongside the intake; the CSV alone is not proof of origin or permission to publish. Do not assume a redistribution licence for the report. No remote calls are made.

For example, the [March 2026 report](https://public-prd-dgca.s3.ap-south-1.amazonaws.com/InventoryList/dataReports/aviationDataStatistics/airTransport/domestic/airTraffic/TrafficDataMar26.pdf) page 1 shows current-year **MoM** 144.16 lakh; 437.31 lakh is cumulative and 145.42 lakh is the previous March. The count scales the rounded published observation; it does not recover unrounded underlying traffic. Page 1 PLF percentages are by airline, not a national PLF.

```csv
period_month,scope,basis,measure,value,unit
2026-03,scheduled_domestic_total,month,passengers_carried,144.16,lakh passengers
```

Only transcribe a PLF if the source explicitly labels a national monthly aggregate (measure `passenger_load_factor`, unit `percent`); otherwise omit it. Do not sum or average carrier PLFs. No OCR, airline-level data, weighted derivation or automatic publication is implemented.

### Terms recorded in the release contract

`DGCA-Website-Attributed-Reuse` is ArthaGraph’s identifier for the [DGCA website copyright policy](https://www.dgca.gov.in/digigov-portal/jsp/dgca/footerLink/WebsitePolicy.jsp), not an SPDX license or GODL-India. For DGCA-owned material, acknowledge DGCA as the source, reproduce it accurately, and do not present it in a derogatory or misleading context. Material identified as third-party copyright is excluded; obtain the copyright holder’s permission separately. If ownership or report-specific terms are unclear, keep the observation out of the release. Link the specific report and page with the figure. The identifier alone neither clears a report nor enables publication, and it does not apply to PPAC.
