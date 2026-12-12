# Retrieval eval: 12 questions

Run 2026-12-12 15:16 UTC. The right answer for each question is the set of tables its
reference SQL reads; the knowledge base holds one chunk per table.

| k | Recall@k | Precision@k | F1@k | Hit@k |
|---|---|---|---|---|
| 1 | 0.68 | 1.00 | 0.78 | 1.00 |
| 3 | 0.97 | 0.56 | 0.68 | 1.00 |
| 4 | 1.00 | 0.44 | 0.59 | 1.00 |
| 5 | 1.00 | 0.35 | 0.50 | 1.00 |

MRR: 1.00. Search time p50 214 ms, p95 256 ms.

Precision@k is capped by how many tables a question needs: a one-table question scores at most 1/k.
The app fetches k = 4 (RAG_TOP_K). A missed table breaks the SQL while an extra one only costs tokens,
so recall@4 matters more than F1@4 here.

Similarity of needed tables: lowest 0.53, median 0.63. Other retrieved tables: highest 0.60, median 0.56.
A RAG_MIN_SIMILARITY at or below 0.53 keeps every needed table in this set.

Threshold sweep at k = 4 (RAG_MIN_SIMILARITY; the best match is always kept):

| Threshold | Recall@4 | Precision@4 | Tables kept (avg) | Questions missing a table |
|---|---|---|---|---|
| off | 1.00 | 0.44 | 4.0 | 0 of 12 |
| 0.55 | 0.96 | 0.57 | 3.2 | 1 of 12 |
| 0.60 | 0.83 | 0.88 | 1.7 | 4 of 12 |
| 0.65 | 0.68 | 1.00 | 1.0 | 7 of 12 |
| 0.70 | 0.68 | 1.00 | 1.0 | 7 of 12 |
| 0.75 | 0.68 | 1.00 | 1.0 | 7 of 12 |
| 0.80 | 0.68 | 1.00 | 1.0 | 7 of 12 |

Precision here is over the tables actually kept, not over a fixed 4.

Reading the sweep: the lowest-scoring needed table is departments for h02 at 0.528, and unneeded tables score
as high as 0.60, so the two ranges overlap and no single cut separates them. Any value above 0.528 starts
dropping needed tables. Finer steps below 0.55 keep recall at 1.00 up to 0.52 (3.6 tables kept on average) and
lose h02 from 0.53. RAG_MIN_SIMILARITY is left at 0 (off) so recall stays at 1.00.

| Question | Needed tables | Top 5 retrieved (similarity) | Recall@5 |
|---|---|---|---|
| h01 | patients | patients (0.67), patient_insurance (0.59), doctors (0.57), diagnosis_codes (0.56), vitals_log (0.55) | 1.00 |
| h02 | departments, doctors | doctors (0.57), departments (0.53), wards (0.50), doctor_schedules (0.49), diagnosis_codes (0.48) | 1.00 |
| h03 | patients | patients (0.69), doctors (0.60), insurance_providers (0.59), departments (0.59), lab_orders (0.59) | 1.00 |
| h04 | appointments | appointments (0.64), appointment_diagnoses (0.55), insurance_claims (0.55), lab_orders (0.55), invoices (0.54) | 1.00 |
| h05 | appointments, departments, doctors | appointments (0.63), departments (0.61), appointment_diagnoses (0.60), doctors (0.58), lab_orders (0.57) | 1.00 |
| h06 | medications, prescriptions | prescriptions (0.63), medications (0.61), diagnosis_codes (0.51), vitals_log (0.49), appointments (0.49) | 1.00 |
| h07 | departments, doctors | doctors (0.61), departments (0.56), wards (0.56), lab_tests (0.55), medications (0.53) | 1.00 |
| h08 | admissions | admissions (0.66), patients (0.60), wards (0.59), vitals_log (0.59), patient_insurance (0.57) | 1.00 |
| h09 | invoices | invoices (0.68), payments (0.58), insurance_claims (0.57), lab_orders (0.53), admissions (0.52) | 1.00 |
| h10 | insurance_claims, insurance_providers, patient_insurance | insurance_claims (0.65), insurance_providers (0.59), patient_insurance (0.59), invoices (0.52), appointment_diagnoses (0.51) | 1.00 |
| h11 | appointments, doctors | appointments (0.67), doctors (0.65), doctor_schedules (0.60), patient_insurance (0.60), appointment_diagnoses (0.60) | 1.00 |
| h12 | lab_orders, lab_tests | lab_orders (0.67), lab_tests (0.64), vitals_log (0.58), diagnosis_codes (0.56), prescriptions (0.56) | 1.00 |
