# DGCA scheduled domestic traffic

This offline intake accepts a reviewed transcription, **not a PDF or a live feed**. Obtain the month’s original from DGCA → Data & Reports → Domestic Air Transport → Air Traffic. Record the original URL, hash, page, publication/vintage and reviewer alongside the intake; the CSV alone is not proof of origin or permission to publish. Do not assume a redistribution licence for the report. No remote calls are made.

For example, the [March 2026 report](https://public-prd-dgca.s3.ap-south-1.amazonaws.com/InventoryList/dataReports/aviationDataStatistics/airTransport/domestic/airTraffic/TrafficDataMar26.pdf) page 1 shows current-year **MoM** 144.16 lakh; 437.31 lakh is cumulative and 145.42 lakh is the previous March. The count scales the rounded published observation; it does not recover unrounded underlying traffic. Page 1 PLF percentages are by airline, not a national PLF.

```csv
period_month,scope,basis,measure,value,unit
2026-03,scheduled_domestic_total,month,passengers_carried,144.16,lakh passengers
```

Only transcribe a PLF if the source explicitly labels a national monthly aggregate (measure `passenger_load_factor`, unit `percent`); otherwise omit it. Do not sum or average carrier PLFs. No OCR, airline-level data, weighted derivation or automatic publication is implemented.
