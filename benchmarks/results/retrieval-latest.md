# Retrieval eval: 12 questions

Run 2026-12-12 15:31 UTC. The right answer for each question is the set of tables its
reference SQL reads; the knowledge base holds one chunk per table.

| k | Recall@k | Precision@k | F1@k | Hit@k |
|---|---|---|---|---|
| 1 | 0.68 | 1.00 | 0.78 | 1.00 |
| 3 | 0.97 | 0.56 | 0.68 | 1.00 |
| 4 | 1.00 | 0.44 | 0.59 | 1.00 |
| 5 | 1.00 | 0.35 | 0.50 | 1.00 |

MRR: 1.00. Search time p50 237 ms, p95 310 ms.

Precision@k is capped by how many tables a question needs: a one-table question scores at most 1/k.
The app fetches k = 4 (RAG_TOP_K). A missed table breaks the SQL while an extra one only costs tokens,
so recall@4 matters more than F1@4 here.

Similarity of needed tables: lowest 0.64, median 0.81. Other retrieved tables: highest 0.71, median 0.59.
A RAG_MIN_SIMILARITY at or below 0.64 keeps every needed table in this set.

Threshold sweep at k = 4 (RAG_MIN_SIMILARITY; the best match is always kept):

| Threshold | Recall@4 | Precision@4 | Tables kept (avg) | Questions missing a table |
|---|---|---|---|---|
| off | 1.00 | 0.44 | 4.0 | 0 of 12 |
| 0.55 | 1.00 | 0.49 | 3.8 | 0 of 12 |
| 0.60 | 1.00 | 0.62 | 3.0 | 0 of 12 |
| 0.65 | 0.96 | 0.78 | 2.3 | 1 of 12 |
| 0.70 | 0.85 | 0.97 | 1.5 | 4 of 12 |
| 0.75 | 0.76 | 1.00 | 1.2 | 5 of 12 |
| 0.80 | 0.68 | 1.00 | 1.0 | 7 of 12 |

Precision here is over the tables actually kept, not over a fixed 4.

Keyword boost sweep at k = 4 (RAG_KEYWORD_WEIGHT; score = similarity + weight x keyword):

| Weight | Recall@4 | Precision@4 | MRR | Highest safe cut | Tables kept at that cut (avg) |
|---|---|---|---|---|---|
| 0.00 | 1.00 | 0.44 | 1.00 | 0.52 | 3.6 |
| 0.05 | 1.00 | 0.44 | 1.00 | 0.57 | 2.9 |
| 0.10 | 1.00 | 0.44 | 1.00 | 0.60 | 2.7 |
| 0.15 | 1.00 | 0.44 | 1.00 | 0.61 | 2.8 |
| 0.20 | 1.00 | 0.44 | 1.00 | 0.63 | 2.5 |
| 0.30 | 1.00 | 0.44 | 1.00 | 0.67 | 2.4 |

A higher safe cut with fewer tables kept means the boost pushes needed tables clear of the rest.

| Question | Needed tables | Top 5 retrieved (similarity) | Recall@5 |
|---|---|---|---|
| h01 | patients | patients (0.87), patient_insurance (0.64), invoices (0.59), vitals_log (0.59), appointments (0.58) | 1.00 |
| h02 | departments, doctors | departments (0.73), doctors (0.68), doctor_schedules (0.61), admissions (0.57), insurance_providers (0.54) | 1.00 |
| h03 | patients | patients (0.89), vitals_log (0.68), lab_tests (0.65), patient_insurance (0.62), diagnosis_codes (0.61) | 1.00 |
| h04 | appointments | appointments (0.84), appointment_diagnoses (0.60), lab_orders (0.58), invoices (0.57), prescriptions (0.56) | 1.00 |
| h05 | appointments, departments, doctors | appointments (0.83), departments (0.74), appointment_diagnoses (0.71), doctors (0.69), lab_orders (0.66) | 1.00 |
| h06 | medications, prescriptions | prescriptions (0.83), medications (0.70), diagnosis_codes (0.51), vitals_log (0.49), appointments (0.49) | 1.00 |
| h07 | departments, doctors | doctors (0.81), departments (0.64), wards (0.61), appointments (0.59), invoices (0.56) | 1.00 |
| h08 | admissions | admissions (0.86), patients (0.66), vitals_log (0.63), patient_insurance (0.63), invoices (0.59) | 1.00 |
| h09 | invoices | invoices (0.88), payments (0.66), insurance_claims (0.66), admissions (0.53), appointments (0.53) | 1.00 |
| h10 | insurance_claims, insurance_providers, patient_insurance | insurance_claims (0.85), patient_insurance (0.74), insurance_providers (0.71), invoices (0.55), appointment_diagnoses (0.51) | 1.00 |
| h11 | appointments, doctors | appointments (0.87), doctors (0.75), vitals_log (0.67), doctor_schedules (0.66), admissions (0.64) | 1.00 |
| h12 | lab_orders, lab_tests | lab_orders (0.87), lab_tests (0.76), vitals_log (0.59), invoices (0.57), diagnosis_codes (0.56) | 1.00 |
