"""Create and fill the healthcare mock dataset in its own Postgres schema.

Usage (DATABASE_URL or DB_URL is read from the environment or from .env):

    python -m scripts.seed_healthcare               # create schema "healthcare" and load data
    python -m scripts.seed_healthcare --reset       # drop that schema first, then rebuild
    python -m scripts.seed_healthcare --dry-run     # generate rows and print counts, touch nothing

The data is synthetic and deterministic: the same --seed and run date give the same rows.
Appointments span the 18 months before the run date plus 30 days ahead, so questions
like "last month" or "next week" always have answers.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import random
import re
import sys
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = ROOT / "db" / "healthcare" / "schema.sql"
HINTS_JSON = ROOT / "data" / "healthcare_schema_hints.json"
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# --------------------------------------------------------------------------- reference data

FIRST_M = ["Aarav", "Vivaan", "Aditya", "Arjun", "Rohan", "Karan", "Rahul", "Vikram", "Siddharth", "Ishaan",
           "Kabir", "Ananya", "Dev", "Nikhil", "Pranav", "Rajesh", "Suresh", "Amit", "Manish", "Harsh",
           "Yash", "Varun", "Kunal", "Abhishek", "Imran", "Farhan", "Joseph", "Thomas", "Gurpreet", "Tenzin"]
FIRST_F = ["Aisha", "Priya", "Sneha", "Kavya", "Diya", "Meera", "Neha", "Pooja", "Riya", "Shreya",
           "Anjali", "Divya", "Isha", "Lakshmi", "Nandini", "Sara", "Tanvi", "Zoya", "Fatima", "Mary",
           "Harpreet", "Pema", "Radhika", "Swati", "Kriti", "Aditi", "Bhavna", "Simran", "Leela", "Gauri"]
LAST = ["Sharma", "Verma", "Gupta", "Iyer", "Nair", "Reddy", "Rao", "Patel", "Shah", "Mehta",
        "Khan", "Singh", "Das", "Bose", "Chatterjee", "Mukherjee", "Pillai", "Menon", "Joshi", "Kulkarni",
        "Deshpande", "Agarwal", "Malhotra", "Kapoor", "Fernandes", "D'Souza", "Ansari", "Qureshi", "Bhat", "Hegde"]
CITIES = [("Bengaluru", 30), ("Mumbai", 14), ("Delhi", 12), ("Chennai", 10), ("Hyderabad", 10), ("Pune", 8),
          ("Kolkata", 6), ("Mysuru", 4), ("Kochi", 3), ("Jaipur", 3)]
BLOOD = [("O+", 37), ("B+", 32), ("A+", 22), ("AB+", 7), ("O-", 1), ("A-", 0.5), ("B-", 0.5), ("AB-", 0.2)]

# name, floor, specialties
DEPARTMENTS = [
    ("General Medicine", 1, ["General Physician", "Internal Medicine"]),
    ("Cardiology", 3, ["Cardiologist", "Interventional Cardiologist"]),
    ("Orthopaedics", 2, ["Orthopaedic Surgeon", "Sports Medicine"]),
    ("Paediatrics", 4, ["Paediatrician", "Neonatologist"]),
    ("Obstetrics and Gynaecology", 4, ["Gynaecologist", "Obstetrician"]),
    ("Dermatology", 5, ["Dermatologist", "Cosmetologist"]),
    ("ENT", 5, ["ENT Surgeon"]),
    ("Neurology", 3, ["Neurologist", "Neurosurgeon"]),
    ("Pulmonology", 3, ["Pulmonologist"]),
    ("Endocrinology", 6, ["Endocrinologist", "Diabetologist"]),
    ("Gastroenterology", 6, ["Gastroenterologist"]),
    ("Psychiatry", 7, ["Psychiatrist"]),
    ("Ophthalmology", 5, ["Ophthalmologist"]),
    ("Emergency", 0, ["Emergency Physician"]),
]
QUALIFICATIONS = ["MBBS, MD", "MBBS, MS", "MBBS, DNB", "MBBS, MD, DM", "MBBS, MS, MCh", "MBBS, DM"]

# code, description, category, departments where it is common
DIAGNOSES = [
    ("I10", "Essential hypertension", "Circulatory", ["Cardiology", "General Medicine"]),
    ("I25.1", "Coronary artery disease", "Circulatory", ["Cardiology"]),
    ("I48", "Atrial fibrillation", "Circulatory", ["Cardiology"]),
    ("E11", "Type 2 diabetes mellitus", "Endocrine", ["Endocrinology", "General Medicine"]),
    ("E03.9", "Hypothyroidism", "Endocrine", ["Endocrinology"]),
    ("E78.5", "Hyperlipidaemia", "Endocrine", ["Cardiology", "Endocrinology"]),
    ("J06.9", "Acute upper respiratory infection", "Respiratory", ["General Medicine", "Paediatrics", "ENT"]),
    ("J45", "Asthma", "Respiratory", ["Pulmonology", "Paediatrics"]),
    ("J44", "Chronic obstructive pulmonary disease", "Respiratory", ["Pulmonology"]),
    ("J18.9", "Pneumonia", "Respiratory", ["Pulmonology", "Emergency"]),
    ("A90", "Dengue fever", "Infectious", ["General Medicine", "Emergency"]),
    ("A01.0", "Typhoid fever", "Infectious", ["General Medicine"]),
    ("B54", "Malaria", "Infectious", ["General Medicine", "Emergency"]),
    ("K21.9", "Gastro-oesophageal reflux disease", "Digestive", ["Gastroenterology"]),
    ("K29.7", "Gastritis", "Digestive", ["Gastroenterology", "General Medicine"]),
    ("K76.0", "Fatty liver", "Digestive", ["Gastroenterology"]),
    ("M54.5", "Low back pain", "Musculoskeletal", ["Orthopaedics"]),
    ("M17", "Osteoarthritis of knee", "Musculoskeletal", ["Orthopaedics"]),
    ("S82", "Fracture of lower leg", "Injury", ["Orthopaedics", "Emergency"]),
    ("S52", "Fracture of forearm", "Injury", ["Orthopaedics", "Emergency"]),
    ("G43", "Migraine", "Nervous system", ["Neurology"]),
    ("G40", "Epilepsy", "Nervous system", ["Neurology"]),
    ("I63", "Cerebral infarction (stroke)", "Circulatory", ["Neurology", "Emergency"]),
    ("L20", "Atopic dermatitis", "Skin", ["Dermatology"]),
    ("L70", "Acne", "Skin", ["Dermatology"]),
    ("L40", "Psoriasis", "Skin", ["Dermatology"]),
    ("H10", "Conjunctivitis", "Eye", ["Ophthalmology"]),
    ("H25", "Age-related cataract", "Eye", ["Ophthalmology"]),
    ("H66", "Otitis media", "Ear", ["ENT", "Paediatrics"]),
    ("J32", "Chronic sinusitis", "Respiratory", ["ENT"]),
    ("F32", "Depressive episode", "Mental health", ["Psychiatry"]),
    ("F41.1", "Generalised anxiety disorder", "Mental health", ["Psychiatry"]),
    ("O80", "Normal delivery", "Pregnancy", ["Obstetrics and Gynaecology"]),
    ("Z34", "Supervision of normal pregnancy", "Pregnancy", ["Obstetrics and Gynaecology"]),
    ("N39.0", "Urinary tract infection", "Genitourinary", ["General Medicine", "Obstetrics and Gynaecology"]),
    ("E55.9", "Vitamin D deficiency", "Endocrine", ["General Medicine", "Endocrinology"]),
    ("D50", "Iron deficiency anaemia", "Blood", ["General Medicine", "Obstetrics and Gynaecology"]),
    ("Z00.0", "General health check-up", "Preventive", ["General Medicine", "Paediatrics"]),
    ("R50.9", "Fever, unspecified", "Symptoms", ["General Medicine", "Paediatrics", "Emergency"]),
    ("T78.4", "Allergic reaction", "Injury", ["Emergency", "Dermatology"]),
]

# brand, generic, form, strength, unit price (INR), diagnosis codes it treats
MEDICATIONS = [
    ("Telma 40", "Telmisartan", "tablet", "40 mg", 9.5, ["I10"]),
    ("Amlong 5", "Amlodipine", "tablet", "5 mg", 3.2, ["I10"]),
    ("Ecosprin 75", "Aspirin", "tablet", "75 mg", 0.6, ["I25.1", "I63"]),
    ("Atorva 20", "Atorvastatin", "tablet", "20 mg", 11.0, ["E78.5", "I25.1"]),
    ("Eliquis 5", "Apixaban", "tablet", "5 mg", 72.0, ["I48"]),
    ("Glycomet 500", "Metformin", "tablet", "500 mg", 1.8, ["E11"]),
    ("Januvia 100", "Sitagliptin", "tablet", "100 mg", 45.0, ["E11"]),
    ("Thyronorm 50", "Levothyroxine", "tablet", "50 mcg", 1.4, ["E03.9"]),
    ("Azithral 500", "Azithromycin", "tablet", "500 mg", 22.0, ["J06.9", "J18.9", "A01.0"]),
    ("Augmentin 625", "Amoxicillin and clavulanate", "tablet", "625 mg", 20.0, ["J06.9", "H66", "J32", "J18.9"]),
    ("Dolo 650", "Paracetamol", "tablet", "650 mg", 2.0, ["R50.9", "A90", "J06.9", "B54"]),
    ("Calpol syrup", "Paracetamol", "syrup", "120 mg/5 ml", 0.4, ["R50.9", "J06.9"]),
    ("Asthalin inhaler", "Salbutamol", "inhaler", "100 mcg", 1.5, ["J45", "J44"]),
    ("Budecort inhaler", "Budesonide", "inhaler", "200 mcg", 2.5, ["J45", "J44"]),
    ("Pan 40", "Pantoprazole", "tablet", "40 mg", 7.5, ["K21.9", "K29.7"]),
    ("Udiliv 300", "Ursodeoxycholic acid", "tablet", "300 mg", 30.0, ["K76.0"]),
    ("Zerodol SP", "Aceclofenac and serratiopeptidase", "tablet", "100 mg", 9.0, ["M54.5", "M17", "S82", "S52"]),
    ("Shelcal 500", "Calcium and vitamin D3", "tablet", "500 mg", 6.0, ["M17", "S82", "S52", "E55.9"]),
    ("Uprise D3 60K", "Cholecalciferol", "capsule", "60000 IU", 32.0, ["E55.9"]),
    ("Livogen", "Ferrous fumarate and folic acid", "tablet", "152 mg", 4.0, ["D50", "Z34"]),
    ("Suminat 50", "Sumatriptan", "tablet", "50 mg", 38.0, ["G43"]),
    ("Levipil 500", "Levetiracetam", "tablet", "500 mg", 16.0, ["G40"]),
    ("Fluoxetine 20", "Fluoxetine", "capsule", "20 mg", 5.0, ["F32"]),
    ("Nexito 10", "Escitalopram", "tablet", "10 mg", 8.5, ["F32", "F41.1"]),
    ("Cetzine 10", "Cetirizine", "tablet", "10 mg", 1.9, ["T78.4", "L20", "J32"]),
    ("Clinsol gel", "Clindamycin", "ointment", "1%", 4.0, ["L70"]),
    ("Betnovate cream", "Betamethasone", "ointment", "0.1%", 3.0, ["L20", "L40"]),
    ("Moxicip eye drops", "Moxifloxacin", "syrup", "0.5%", 90.0, ["H10"]),
    ("Nitrofurantoin 100", "Nitrofurantoin", "capsule", "100 mg", 12.0, ["N39.0"]),
    ("Ceftriaxone 1g", "Ceftriaxone", "injection", "1 g", 55.0, ["J18.9", "A01.0", "N39.0"]),
    ("Artesunate 60", "Artesunate", "injection", "60 mg", 140.0, ["B54"]),
    ("Insulin Glargine", "Insulin glargine", "injection", "100 IU/ml", 450.0, ["E11"]),
]

# name, category, unit, normal low, normal high, price (INR), diagnosis codes it is ordered for
LAB_TESTS = [
    ("Complete blood count - haemoglobin", "Haematology", "g/dL", 12.0, 17.0, 350,
     ["D50", "A90", "R50.9", "Z00.0", "Z34"]),
    ("Platelet count", "Haematology", "10^3/uL", 150, 410, 250, ["A90", "B54"]),
    ("Fasting blood sugar", "Biochemistry", "mg/dL", 70, 100, 120, ["E11", "Z00.0"]),
    ("HbA1c", "Biochemistry", "%", 4.0, 5.6, 550, ["E11"]),
    ("Lipid profile - LDL", "Biochemistry", "mg/dL", 50, 130, 600, ["E78.5", "I25.1", "Z00.0"]),
    ("TSH", "Endocrinology", "mIU/L", 0.4, 4.0, 400, ["E03.9", "Z34"]),
    ("Serum creatinine", "Biochemistry", "mg/dL", 0.6, 1.2, 250, ["I10", "E11"]),
    ("SGPT (ALT)", "Biochemistry", "U/L", 7, 56, 250, ["K76.0", "A01.0"]),
    ("Vitamin D (25-OH)", "Biochemistry", "ng/mL", 30, 100, 1200, ["E55.9", "M17"]),
    ("CRP", "Immunology", "mg/L", 0, 5, 450, ["J18.9", "R50.9", "M17"]),
    ("Troponin I", "Cardiology", "ng/mL", 0, 0.04, 1100, ["I25.1", "I48"]),
    ("Dengue NS1 antigen", "Serology", "index", 0, 0.9, 800, ["A90"]),
    ("Widal titre", "Serology", "titre", 0, 80, 300, ["A01.0"]),
    ("Malaria antigen", "Serology", "index", 0, 0.9, 500, ["B54"]),
    ("Urine culture colony count", "Microbiology", "10^3 CFU/mL", 0, 10, 700, ["N39.0"]),
    ("Serum iron", "Biochemistry", "ug/dL", 60, 170, 450, ["D50"]),
]

PROVIDERS = [
    ("Star Health", "private", "gold"), ("HDFC ERGO", "private", "gold"), ("ICICI Lombard", "private", "silver"),
    ("Niva Bupa", "private", "silver"), ("Care Health", "private", "basic"),
    ("Ayushman Bharat PM-JAY", "government", "basic"), ("CGHS", "government", "silver"),
]

# name, department, type, beds, daily rate (INR)
WARDS = [
    ("General Ward A", "General Medicine", "general", 30, 1800),
    ("General Ward B", "General Medicine", "general", 30, 1800),
    ("Cardiac Care Unit", "Cardiology", "icu", 10, 12000),
    ("Medical ICU", "Emergency", "icu", 12, 11000),
    ("Ortho Ward", "Orthopaedics", "general", 20, 2500),
    ("Maternity Ward", "Obstetrics and Gynaecology", "private", 16, 4500),
    ("Paediatric Ward", "Paediatrics", "general", 18, 2200),
    ("Neuro Ward", "Neurology", "private", 10, 5000),
    ("Private Suites", "General Medicine", "private", 8, 8000),
]

REJECTIONS = ["Pre-existing condition not covered", "Policy expired on date of service",
              "Documents incomplete", "Room rent above policy limit", "Treatment not medically necessary"]


def money(value: float | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class Dataset:
    tables: dict[str, tuple[list[str], list[tuple]]] = field(default_factory=dict)

    def add(self, name: str, columns: list[str], rows: list[tuple]) -> None:
        self.tables[name] = (columns, rows)


# --------------------------------------------------------------------------- generation


def generate(seed: int, n_patients: int, n_doctors: int, today: dt.date) -> Dataset:  # noqa: C901
    rng = random.Random(seed)
    ds = Dataset()
    start = today - dt.timedelta(days=548)
    horizon = today + dt.timedelta(days=30)
    now = dt.datetime.combine(today, dt.time(9, 0))

    def weighted(pairs):
        items, weights = zip(*pairs, strict=True)
        return rng.choices(items, weights)[0]

    def person(gender: str) -> str:
        pool = FIRST_M if gender == "Male" else FIRST_F if gender == "Female" else FIRST_M + FIRST_F
        return f"{rng.choice(pool)} {rng.choice(LAST)}"

    # departments
    dept_ids = {name: i for i, (name, _, _) in enumerate(DEPARTMENTS, 1)}
    ds.add("departments", ["department_id", "name", "floor", "phone_extension"],
           [(i, name, floor, f"{2000 + i * 10}") for i, (name, floor, _) in enumerate(DEPARTMENTS, 1)])

    # doctors: every department gets at least two, the rest weighted to busy departments
    weights = {"General Medicine": 14, "Cardiology": 8, "Orthopaedics": 8, "Paediatrics": 8,
               "Obstetrics and Gynaecology": 8, "Emergency": 8}
    dept_names = [d[0] for d in DEPARTMENTS]
    doc_depts = [d for d in dept_names for _ in range(2)]
    while len(doc_depts) < n_doctors:
        doc_depts.append(rng.choices(dept_names, [weights.get(d, 4) for d in dept_names])[0])
    doctors = []
    for doc_id, dept in enumerate(doc_depts[:n_doctors], 1):
        gender = rng.choice(["Male", "Female"])
        years = rng.randint(2, 32)
        specialty = rng.choice(DEPARTMENTS[dept_ids[dept] - 1][2])
        fee = money(rng.choice([500, 600, 700, 800, 1000, 1200, 1500]) + (300 if years > 15 else 0))
        joined = today - dt.timedelta(days=rng.randint(200, 365 * min(years, 15) + 200))
        active = rng.random() > 0.05
        doctors.append((doc_id, f"Dr. {person(gender)}", gender, dept_ids[dept], specialty,
                        rng.choice(QUALIFICATIONS), years, fee, joined, active))
    ds.add("doctors", ["doctor_id", "full_name", "gender", "department_id", "specialty", "qualification",
                       "years_experience", "consultation_fee", "joined_on", "is_active"], doctors)
    doctor_dept = {d[0]: DEPARTMENTS[d[3] - 1][0] for d in doctors}
    doctor_fee = {d[0]: d[7] for d in doctors}
    active_doctors = [d[0] for d in doctors if d[9]]

    # weekly schedules: 4 to 6 working days, morning or afternoon blocks
    schedules, sched_id, doctor_days = [], 0, {}
    for doc_id, *_ in doctors:
        days = sorted(rng.sample(range(1, 7), rng.randint(4, 6)))
        if doctor_dept[doc_id] == "Emergency":
            days = list(range(1, 8))
        doctor_days[doc_id] = {}
        for day in days:
            start_h = rng.choice([8, 9, 10, 14, 16])
            block = (dt.time(start_h, 0), dt.time(min(start_h + rng.choice([4, 5, 6]), 21), 0))
            sched_id += 1
            room = f"{rng.randint(1, 7)}{rng.randint(1, 40):02d}"
            schedules.append((sched_id, doc_id, day, block[0], block[1], room))
            doctor_days[doc_id][day] = block
    ds.add("doctor_schedules", ["schedule_id", "doctor_id", "weekday", "start_time", "end_time", "room_number"],
           schedules)

    # patients
    patients = []
    for pid in range(1, n_patients + 1):
        gender = weighted([("Male", 49), ("Female", 49), ("Other", 2)])
        age_years = rng.choice([rng.randint(1, 17), rng.randint(18, 45), rng.randint(46, 85)])
        age_days = age_years * 365 + rng.randint(0, 364)
        dob = today - dt.timedelta(days=age_days)
        registered = start - dt.timedelta(days=rng.randint(0, 900)) if rng.random() < 0.5 else \
            start + dt.timedelta(days=rng.randint(0, 520))
        registered = max(registered, dob)
        patients.append((pid, person(gender), gender, dob, weighted(BLOOD),
                         f"+91 9{rng.randint(100000000, 999999999)}", weighted(CITIES), registered))
    ds.add("patients", ["patient_id", "full_name", "gender", "date_of_birth", "blood_group", "phone", "city",
                        "registered_on"], patients)
    patient_registered = {p[0]: p[7] for p in patients}
    patient_dob = {p[0]: p[3] for p in patients}

    # reference directories
    ds.add("insurance_providers", ["provider_id", "name", "provider_type", "network_tier"],
           [(i, *p) for i, p in enumerate(PROVIDERS, 1)])
    ds.add("diagnosis_codes", ["code", "description", "category"], [(c, d, cat) for c, d, cat, _ in DIAGNOSES])
    ds.add("medications", ["medication_id", "brand_name", "generic_name", "form", "strength", "unit_price"],
           [(i, b, g, f, s, money(p)) for i, (b, g, f, s, p, _) in enumerate(MEDICATIONS, 1)])
    ds.add("lab_tests", ["test_id", "name", "category", "unit", "normal_low", "normal_high", "price"],
           [(i, n, c, u, money(lo), money(hi), money(p)) for i, (n, c, u, lo, hi, p, _) in enumerate(LAB_TESTS, 1)])
    ds.add("wards", ["ward_id", "name", "department_id", "ward_type", "bed_count", "daily_rate"],
           [(i, n, dept_ids[d], t, b, money(r)) for i, (n, d, t, b, r) in enumerate(WARDS, 1)])

    # insurance policies: about 60 percent of patients hold one, some have lapsed
    policies, policy_of = [], {}
    for pid, *_ in patients:
        if rng.random() < 0.6:
            pol_id = len(policies) + 1
            prov = rng.randint(1, len(PROVIDERS))
            valid_from = start - dt.timedelta(days=rng.randint(0, 400))
            valid_to = valid_from + dt.timedelta(days=365 * rng.choice([1, 2, 3]))
            coverage = rng.choice([50, 60, 70, 80, 90, 100]) if PROVIDERS[prov - 1][1] == "private" else 100
            limit = money(rng.choice([300000, 500000, 1000000, 1500000]))
            policies.append((pol_id, pid, prov, f"POL-{prov:02d}-{100000 + pol_id}", coverage, limit,
                             valid_from, valid_to))
            policy_of[pid] = policies[-1]
    ds.add("patient_insurance", ["policy_id", "patient_id", "provider_id", "policy_number", "coverage_percent",
                                 "annual_limit", "valid_from", "valid_to"], policies)

    diag_by_dept: dict[str, list[str]] = {}
    for code, _, _, depts in DIAGNOSES:
        for d in depts:
            diag_by_dept.setdefault(d, []).append(code)
    meds_by_code: dict[str, list[int]] = {}
    for i, m in enumerate(MEDICATIONS, 1):
        for code in m[5]:
            meds_by_code.setdefault(code, []).append(i)
    tests_by_code: dict[str, list[int]] = {}
    for i, t in enumerate(LAB_TESTS, 1):
        for code in t[6]:
            tests_by_code.setdefault(code, []).append(i)
    diag_desc = {c: d for c, d, _, _ in DIAGNOSES}

    appointments, appt_diag, prescriptions, lab_orders, vitals = [], [], [], [], []
    admissions, invoices, claims, payments = [], [], [], []
    weight_of = {p[0]: rng.uniform(12, 30) if (today - p[3]).days < 365 * 12 else rng.uniform(45, 95) for p in patients}

    def slot(doc_id: int, day: dt.date) -> dt.datetime | None:
        block = doctor_days[doc_id].get(day.isoweekday())
        if not block:
            return None
        hours = block[1].hour - block[0].hour
        minute = rng.randrange(0, hours * 60, 15)
        return dt.datetime.combine(day, block[0]) + dt.timedelta(minutes=minute)

    def record_vitals(pid, when, appt_id=None, adm_id=None, sick=False):
        age = (when.date() - patient_dob[pid]).days / 365
        child = age < 12
        sys_bp = rng.randint(90, 115) if child else rng.randint(105, 165 if age > 45 else 140)
        vitals.append((len(vitals) + 1, pid, appt_id, adm_id, when, sys_bp, int(sys_bp * rng.uniform(0.6, 0.7)),
                       rng.randint(80, 130) if child else rng.randint(58, 110),
                       money(rng.uniform(38.0, 39.8) if sick else rng.uniform(36.2, 37.4)).quantize(Decimal("0.1")),
                       rng.randint(88, 95) if sick and rng.random() < 0.3 else rng.randint(95, 100),
                       money(weight_of[pid] + rng.uniform(-1.5, 1.5)).quantize(Decimal("0.1"))))

    def bill(pid, issued: dt.date, subtotal: Decimal, appt_id=None, adm_id=None):
        inv_id = len(invoices) + 1
        discount = money(subtotal * Decimal("0.1")) if rng.random() < 0.12 else money(0)
        total = subtotal - discount
        paid = Decimal(0)
        policy = policy_of.get(pid)
        if policy and policy[6] <= issued <= policy[7] and (adm_id or rng.random() < 0.35) and total >= 1000:
            claimed = money(total * policy[4] / 100)
            submitted = issued + dt.timedelta(days=rng.randint(0, 3))
            age = (today - submitted).days
            if age < 7:
                status, approved, decided, reason = "submitted", None, None, None
            else:
                status = weighted([("approved", 70), ("partially_approved", 18), ("rejected", 12)])
                decided = submitted + dt.timedelta(days=rng.randint(3, min(age, 25)))
                approved = claimed if status == "approved" else \
                    money(claimed * Decimal(str(rng.uniform(0.5, 0.9)))) if status == "partially_approved" else money(0)
                reason = rng.choice(REJECTIONS) if status == "rejected" else None
            claims.append((len(claims) + 1, inv_id, policy[0], submitted, claimed, approved, status, decided, reason))
            if approved:
                payments.append((len(payments) + 1, inv_id, decided, approved, "insurance", "insurance"))
                paid += approved
        remaining = total - paid
        if remaining > 0 and (today - issued).days > 0:
            roll = rng.random()
            if roll < 0.82:
                share = remaining
            elif roll < 0.92:
                share = money(remaining * Decimal(str(rng.uniform(0.3, 0.8))))
            else:
                share = Decimal(0)
            if share > 0:
                method = weighted([("upi", 48), ("card", 24), ("cash", 18), ("net_banking", 10)])
                pay_day = min(issued + dt.timedelta(days=rng.choice([0, 0, 0, 1, 3, 10, 20])), today)
                payments.append((len(payments) + 1, inv_id, pay_day, share, method, "patient"))
                paid += share
        status = "paid" if paid >= total else "partially_paid" if paid > 0 else "unpaid"
        invoices.append((inv_id, pid, appt_id, adm_id, issued, issued + dt.timedelta(days=15), subtotal, discount,
                         total, status))

    # appointments: each patient gets a pattern of visits, chronic patients come back to the same doctor
    for pid, *_ in patients:
        first_day = max(patient_registered[pid], start)
        if first_day >= horizon:
            continue
        n_visits = min(int(rng.expovariate(1 / 6)) + 1, 30)
        own_doctor = rng.choice(active_doctors)
        chronic = rng.random() < 0.3
        for _ in range(n_visits):
            doc_id = own_doctor if chronic or rng.random() < 0.4 else rng.choice(active_doctors)
            span = (horizon - first_day).days
            when = None
            for _try in range(10):
                when = slot(doc_id, first_day + dt.timedelta(days=rng.randint(0, span)))
                if when:
                    break
            if not when:
                continue
            dept = doctor_dept[doc_id]
            if when > now:
                status = "scheduled" if rng.random() < 0.95 else "cancelled"
            else:
                status = weighted([("completed", 82), ("cancelled", 10), ("no_show", 8)])
            visit_type = "emergency" if dept == "Emergency" else \
                weighted([("new", 30), ("follow_up", 50), ("teleconsult", 20)])
            codes = rng.sample(diag_by_dept[dept], k=min(len(diag_by_dept[dept]), rng.choice([1, 1, 1, 2])))
            appt_id = len(appointments) + 1
            reason = diag_desc[codes[0]] if visit_type != "follow_up" else f"Follow-up: {diag_desc[codes[0]]}"
            appointments.append((appt_id, pid, doc_id, when, rng.choice([15, 15, 20, 30]), visit_type, status, reason))
            if status != "completed":
                continue
            for k, code in enumerate(codes):
                appt_diag.append((appt_id, code, k == 0))
            if visit_type != "teleconsult":
                record_vitals(pid, when + dt.timedelta(minutes=5), appt_id=appt_id,
                              sick=codes[0] in {"A90", "A01.0", "B54", "R50.9", "J18.9"})
            for code in codes:
                for med in rng.sample(meds_by_code.get(code, []), k=min(2, len(meds_by_code.get(code, [])))):
                    days = rng.choice([3, 5, 7, 10, 14, 30, 90])
                    per_day = rng.choice([1, 2, 3])
                    form = MEDICATIONS[med - 1][2]
                    qty = 1 if form in {"syrup", "inhaler", "ointment"} else min(days * per_day, 270)
                    prescriptions.append((len(prescriptions) + 1, appt_id, med,
                                          "1 unit" if form != "syrup" else "5 ml",
                                          {1: "once daily", 2: "twice daily", 3: "three times daily"}[per_day],
                                          days, qty))
            lab_total = Decimal(0)
            for code in codes:
                for test in tests_by_code.get(code, []):
                    if rng.random() > 0.55:
                        continue
                    name, _, _, lo, hi, price, _ = LAB_TESTS[test - 1]
                    ordered = when + dt.timedelta(minutes=20)
                    pending = (now - ordered).days < 2 and rng.random() < 0.5
                    spread = (hi - lo) or 1
                    value = rng.choice([rng.uniform(lo, hi), rng.uniform(lo, hi),
                                        rng.uniform(hi, hi + spread * 0.6), rng.uniform(max(lo - spread * 0.3, 0), lo)])
                    flag = "normal" if lo <= value <= hi else "high" if value > hi else "low"
                    lab_orders.append((len(lab_orders) + 1, appt_id, test, ordered,
                                       "pending" if pending else "completed",
                                       None if pending else ordered + dt.timedelta(hours=rng.randint(2, 30)),
                                       None if pending else money(value), None if pending else flag))
                    lab_total += money(price)
            bill(pid, when.date(), doctor_fee[doc_id] + lab_total, appt_id=appt_id)

            # some serious visits end in an admission
            serious = codes[0] in {"I63", "J18.9", "A90", "B54", "S82", "I48", "O80", "J44"}
            if serious and rng.random() < 0.45 or rng.random() < 0.015:
                ward = next((i for i, w in enumerate(WARDS, 1) if w[1] == dept), None) or \
                    rng.choice([1, 2, 9])
                if codes[0] in {"I63", "I48"} and rng.random() < 0.5:
                    ward = 3 if codes[0] == "I48" else 4
                admitted = when + dt.timedelta(hours=rng.randint(1, 4))
                stay = dt.timedelta(days=rng.randint(1, 9), hours=rng.randint(0, 20))
                discharged = admitted + stay if admitted + stay < now else None
                adm_id = len(admissions) + 1
                admissions.append((adm_id, pid, ward, doc_id, admitted, discharged, diag_desc[codes[0]],
                                   None if discharged is None else
                                   weighted([("recovered", 88), ("referred", 7), ("left_against_advice", 5)])))
                day = admitted
                while day < (discharged or now):
                    record_vitals(pid, day + dt.timedelta(hours=2), adm_id=adm_id, sick=day == admitted)
                    day += dt.timedelta(days=1)
                if discharged:
                    nights = max((discharged - admitted).days, 1)
                    subtotal = money(WARDS[ward - 1][4]) * nights + money(rng.choice([2000, 5000, 15000, 40000]))
                    bill(pid, discharged.date(), subtotal, adm_id=adm_id)

    ds.add("appointments", ["appointment_id", "patient_id", "doctor_id", "scheduled_at", "duration_minutes",
                            "visit_type", "status", "reason"], appointments)
    ds.add("appointment_diagnoses", ["appointment_id", "code", "is_primary"], appt_diag)
    ds.add("prescriptions", ["prescription_id", "appointment_id", "medication_id", "dosage", "frequency",
                             "duration_days", "quantity"], prescriptions)
    ds.add("lab_orders", ["order_id", "appointment_id", "test_id", "ordered_at", "status", "resulted_at",
                          "result_value", "result_flag"], lab_orders)
    ds.add("admissions", ["admission_id", "patient_id", "ward_id", "attending_doctor_id", "admitted_at",
                          "discharged_at", "admission_reason", "discharge_status"], admissions)
    ds.add("vitals_log", ["vital_id", "patient_id", "appointment_id", "admission_id", "recorded_at", "systolic_bp",
                          "diastolic_bp", "heart_rate", "temperature_c", "spo2_percent", "weight_kg"], vitals)
    ds.add("invoices", ["invoice_id", "patient_id", "appointment_id", "admission_id", "issued_on", "due_on",
                        "subtotal", "discount", "total_amount", "status"], invoices)
    ds.add("insurance_claims", ["claim_id", "invoice_id", "policy_id", "submitted_on", "claimed_amount",
                                "approved_amount", "status", "decided_on", "rejection_reason"], claims)
    ds.add("payments", ["payment_id", "invoice_id", "paid_on", "amount", "method", "payer"],
           sorted(payments, key=lambda p: p[0]))
    return ds


# Insert order respects foreign keys.
LOAD_ORDER = ["departments", "doctors", "doctor_schedules", "patients", "insurance_providers", "diagnosis_codes",
              "medications", "lab_tests", "wards", "patient_insurance", "appointments", "appointment_diagnoses",
              "prescriptions", "lab_orders", "admissions", "vitals_log", "invoices", "insurance_claims", "payments"]


# --------------------------------------------------------------------------- database


def asyncpg_dsn(url: str) -> str:
    """asyncpg takes libpq URLs but rejects some libpq-only options (Neon adds channel_binding)."""
    parts = urlsplit(url)
    scheme = "postgresql" if parts.scheme in ("postgres", "postgresql", "postgresql+asyncpg") else parts.scheme
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "channel_binding"]
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def database_url() -> str:
    sys.path.insert(0, str(ROOT))
    from app.core.config import Settings  # reads the environment and .env, like the app does

    url = Settings().db_url
    if not url:
        sys.exit("DATABASE_URL (or DB_URL) is not set. Put it in .env or the environment.")
    return url


async def load(ds: Dataset, schema: str, reset: bool) -> None:
    import asyncpg

    conn = await asyncpg.connect(asyncpg_dsn(database_url()), timeout=30)
    try:
        exists = await conn.fetchval("SELECT count(*) FROM information_schema.tables WHERE table_schema = $1", schema)
        if exists and not reset:
            sys.exit(f'Schema "{schema}" already has {exists} tables. Re-run with --reset to rebuild it.')
        async with conn.transaction():
            if reset:
                await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            await conn.execute(f'SET LOCAL search_path TO "{schema}"')
            await conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
            for table in LOAD_ORDER:
                columns, rows = ds.tables[table]
                await conn.copy_records_to_table(table, records=rows, columns=columns, schema_name=schema)
                print(f"  {table:<22} {len(rows):>7,} rows")
            # identity columns were filled with explicit ids; move each sequence past the max
            for table in LOAD_ORDER:
                pk = ds.tables[table][0][0]
                if pk.endswith("_id") and table not in ("appointment_diagnoses",):
                    await conn.execute(
                        f"SELECT setval(pg_get_serial_sequence('\"{schema}\".{table}', '{pk}'), "
                        f"(SELECT COALESCE(MAX({pk}), 1) FROM \"{schema}\".{table}))"
                    )
            await apply_comments(conn, schema)
    finally:
        await conn.close()


async def apply_comments(conn, schema: str) -> None:
    """Store each column description in Postgres too, so any SQL client shows it."""
    for hint in json.loads(HINTS_JSON.read_text(encoding="utf-8")):
        text = hint["description"].replace("'", "''")
        await conn.execute(f'COMMENT ON COLUMN "{schema}".{hint["table"]}.{hint["column"]} IS \'{text}\'')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", default="healthcare", help="target Postgres schema (default: healthcare)")
    parser.add_argument("--reset", action="store_true", help="drop the target schema first")
    parser.add_argument("--dry-run", action="store_true", help="generate and print counts only")
    parser.add_argument("--patients", type=int, default=1200)
    parser.add_argument("--doctors", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    if not _IDENT.match(args.schema) or args.schema in {"public", "pg_catalog", "information_schema"}:
        sys.exit("--schema must be a new lowercase name such as healthcare, never public.")
    if args.doctors < 2 * len(DEPARTMENTS):
        sys.exit(f"--doctors must be at least {2 * len(DEPARTMENTS)}.")

    ds = generate(args.seed, args.patients, args.doctors, dt.date.today())
    total = sum(len(rows) for _, rows in ds.tables.values())
    print(f"Generated {total:,} rows across {len(ds.tables)} tables.")
    if args.dry_run:
        for table in LOAD_ORDER:
            print(f"  {table:<22} {len(ds.tables[table][1]):>7,} rows")
        return
    print(f'Loading into schema "{args.schema}"...')
    asyncio.run(load(ds, args.schema, args.reset))
    print(f'Done. Point the chatbot at it with DB_SCHEMA={args.schema} and '
          f"SCHEMA_HINTS_PATH=data/healthcare_schema_hints.json.")


if __name__ == "__main__":
    main()
