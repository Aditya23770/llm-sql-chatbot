# The mock hospital dataset

A generated dataset for a multi-specialty hospital in India, built to test the chatbot on realistic,
connected data. It lives in its own Postgres schema, `healthcare`, next to the demo store. Amounts are in
Indian rupees (INR). Names and cities are Indian. Everything is synthetic.

## Size

19 tables, 1,200 patients, 100 doctors, 14 departments and about 53,000 rows in all. The largest tables are
prescriptions (about 10,000 rows), vitals_log (about 8,200), appointments (about 7,700) and
appointment_diagnoses (about 7,200).

## Directories (reference data)

- departments: the clinical units, such as Cardiology, Orthopaedics and General Medicine.
- doctors: each doctor's department, specialty, years of experience and consultation fee.
- doctor_schedules: which days and hours each doctor sees patients.
- patients: demographics, city, blood group and registration date.
- insurance_providers and patient_insurance: insurers and each patient's policy and coverage.
- diagnosis_codes: ICD-10 style codes and descriptions.
- medications: the formulary with unit prices.
- lab_tests: the test catalogue with prices and turnaround times.
- wards: wards with bed counts and daily rates.

## Logbooks (events)

- appointments: every visit, with status scheduled, completed, cancelled or no_show.
- appointment_diagnoses: diagnoses recorded at completed visits, one marked primary.
- prescriptions: medicines prescribed at completed visits.
- lab_orders: tests ordered, with results and status.
- admissions: in-patient stays, with ward, attending doctor and discharge date (empty while admitted).
- vitals_log: blood pressure, pulse, temperature and oxygen readings.

## Ledgers (money)

- invoices: one bill per completed appointment or admission, with status paid, partially paid or unpaid.
- insurance_claims: claims against invoices, with approved amounts; a claim never exceeds its invoice.
- payments: money received from patients or insurers, by method.

## How it was generated

A seeded Python generator (`scripts/seed_healthcare.py`, seed 42) produces the same data on every run, with
dates anchored to the day it runs, so "last month" questions always have answers. Business rules hold
across tables: appointments fall between a patient's registration date and today, only completed visits
have diagnoses and bills, and invoice status matches the payments received. Unit tests check these rules.
