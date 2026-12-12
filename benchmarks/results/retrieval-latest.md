# Retrieval eval: 12 questions

Run 2026-12-12 15:08 UTC. The right answer for each question is the set of tables its
reference SQL reads; the knowledge base holds one chunk per table (19 chunks, gemini-embedding-001 at 768
dimensions). Run against a Vercel preview through GET /api/eval/retrieval/{id}. The 3 refusal questions have no
reference SQL and are skipped.

| k | Recall@k | Precision@k | Hit@k |
|---|---|---|---|
| 1 | 0.68 | 1.00 | 1.00 |
| 3 | 0.97 | 0.56 | 1.00 |
| 5 | 1.00 | 0.35 | 1.00 |

MRR: 1.00. Search time p50 244 ms, p95 298 ms.

Precision@k is capped by how many tables a question needs: a one-table question scores at most 1/k.

| Question | Needed tables | Top 5 retrieved | Recall@5 |
|---|---|---|---|
| h01 | patients | patients, patient_insurance, doctors, diagnosis_codes, invoices | 1.00 |
| h02 | departments, doctors | doctors, departments, wards, doctor_schedules, diagnosis_codes | 1.00 |
| h03 | patients | patients, doctors, insurance_providers, departments, lab_orders | 1.00 |
| h04 | appointments | appointments, appointment_diagnoses, insurance_claims, lab_orders, invoices | 1.00 |
| h05 | appointments, departments, doctors | appointments, departments, appointment_diagnoses, doctors, lab_orders | 1.00 |
| h06 | medications, prescriptions | prescriptions, medications, diagnosis_codes, vitals_log, appointments | 1.00 |
| h07 | departments, doctors | doctors, wards, departments, lab_tests, medications | 1.00 |
| h08 | admissions | admissions, patients, wards, vitals_log, patient_insurance | 1.00 |
| h09 | invoices | invoices, payments, insurance_claims, lab_orders, admissions | 1.00 |
| h10 | insurance_claims, insurance_providers, patient_insurance | insurance_claims, insurance_providers, patient_insurance, invoices, appointment_diagnoses | 1.00 |
| h11 | appointments, doctors | appointments, doctors, doctor_schedules, patient_insurance, appointment_diagnoses | 1.00 |
| h12 | lab_orders, lab_tests | lab_orders, lab_tests, vitals_log, diagnosis_codes, prescriptions | 1.00 |
