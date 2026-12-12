# Healthcare dataset: column reference

Every column of the mock hospital dataset (schema `healthcare`), with the description the chatbot
sees in its prompt. Generated from `data/healthcare_schema_hints.json` by
`python -m scripts.build_rag_index --write-column-docs`; edit the JSON, not this file.

## Table departments

- `department_id`: department id; departments are the hospital's clinical units.
- `name`: department name. Examples: Cardiology, Orthopaedics, General Medicine.
- `floor`: floor of the building, 0 is ground floor. Examples: 0, 3.
- `phone_extension`: internal phone extension. Examples: 2020.

## Table doctors

- `doctor_id`: doctor id; joins to appointments.doctor_id, doctor_schedules.doctor_id, admissions.attending_doctor_id.
- `full_name`: doctor's name, starts with 'Dr.'; use ILIKE '%text%' for partial matches. Examples: Dr. Priya Iyer.
- `gender`: Male or Female. Examples: Male, Female.
- `department_id`: department the doctor belongs to; joins to departments.department_id.
- `specialty`: doctor's specialty within the department. Examples: Cardiologist, Paediatrician.
- `qualification`: medical degrees. Examples: MBBS, MD.
- `years_experience`: years of clinical experience. Examples: 12.
- `consultation_fee`: fee per outpatient consultation in INR. Examples: 800.00.
- `joined_on`: date the doctor joined the hospital.
- `is_active`: false if the doctor no longer practises here. Examples: true, false.

## Table doctor_schedules

- `schedule_id`: schedule row id.
- `doctor_id`: joins to doctors.doctor_id.
- `weekday`: ISO weekday: 1 = Monday .. 7 = Sunday. Examples: 1, 6.
- `start_time`: shift start time. Examples: 09:00.
- `end_time`: shift end time. Examples: 14:00.
- `room_number`: consultation room. Examples: 304.

## Table patients

- `patient_id`: patient id; joins to appointments, admissions, invoices, vitals_log, patient_insurance.
- `full_name`: patient's name; use ILIKE '%text%' for partial matches. Examples: Aisha Khan.
- `gender`: Male, Female or Other. Examples: Male, Female, Other.
- `date_of_birth`: date of birth; age = date_part('year', age(date_of_birth)).
- `blood_group`: ABO and Rh blood group. Examples: O+, B+, AB-.
- `phone`: mobile number.
- `city`: city the patient lives in. Examples: Bengaluru, Mumbai, Delhi.
- `registered_on`: date the patient registered with the hospital.

## Table insurance_providers

- `provider_id`: insurer id.
- `name`: insurer name. Examples: Star Health, Ayushman Bharat PM-JAY.
- `provider_type`: private or government scheme. Examples: private, government.
- `network_tier`: hospital's network tier with this insurer. Examples: gold, silver, basic.

## Table patient_insurance

- `policy_id`: policy id; joins to insurance_claims.policy_id.
- `patient_id`: joins to patients.patient_id.
- `provider_id`: joins to insurance_providers.provider_id.
- `policy_number`: policy number. Examples: POL-03-100045.
- `coverage_percent`: share of a bill the insurer covers, 0 to 100. Examples: 80.
- `annual_limit`: maximum the insurer pays per year in INR. Examples: 500000.00.
- `valid_from`: policy start date.
- `valid_to`: policy end date; a policy is active when CURRENT_DATE is between valid_from and valid_to.

## Table appointments

- `appointment_id`: appointment id; joins to appointment_diagnoses, prescriptions, lab_orders, invoices, vitals_log.
- `patient_id`: joins to patients.patient_id.
- `doctor_id`: joins to doctors.doctor_id.
- `scheduled_at`: date and time of the consultation; future rows are upcoming appointments.
- `duration_minutes`: booked length in minutes. Examples: 15, 30.
- `visit_type`: new, follow_up, emergency or teleconsult. Examples: new, follow_up, emergency, teleconsult.
- `status`: scheduled (upcoming), completed, cancelled or no_show. Examples: completed, cancelled, no_show, scheduled.
- `reason`: reason for the visit as written at booking. Examples: Type 2 diabetes mellitus, Follow-up: Essential hypertension.

## Table diagnosis_codes

- `code`: ICD-10 style diagnosis code. Examples: E11, I10, A90.
- `description`: diagnosis name. Examples: Type 2 diabetes mellitus, Dengue fever.
- `category`: body system or group. Examples: Circulatory, Infectious, Endocrine.

## Table appointment_diagnoses

- `appointment_id`: joins to appointments.appointment_id; only completed appointments have diagnoses.
- `code`: joins to diagnosis_codes.code.
- `is_primary`: true for the main diagnosis of the visit. Examples: true, false.

## Table medications

- `medication_id`: medication id.
- `brand_name`: brand name. Examples: Dolo 650, Glycomet 500.
- `generic_name`: active ingredient. Examples: Paracetamol, Metformin.
- `form`: tablet, capsule, syrup, injection, inhaler or ointment. Examples: tablet, syrup.
- `strength`: strength per unit. Examples: 500 mg.
- `unit_price`: price per unit in INR. Examples: 1.80.

## Table prescriptions

- `prescription_id`: prescription line id.
- `appointment_id`: joins to appointments.appointment_id.
- `medication_id`: joins to medications.medication_id.
- `dosage`: amount per dose. Examples: 1 unit, 5 ml.
- `frequency`: how often per day. Examples: once daily, twice daily, three times daily.
- `duration_days`: days the course lasts. Examples: 5, 30.
- `quantity`: units dispensed. Examples: 10.

## Table lab_tests

- `test_id`: lab test id.
- `name`: test name. Examples: HbA1c, Platelet count, TSH.
- `category`: lab section. Examples: Biochemistry, Haematology, Serology.
- `unit`: unit of the result. Examples: mg/dL, %.
- `normal_low`: lower end of the normal range.
- `normal_high`: upper end of the normal range.
- `price`: price in INR. Examples: 550.00.

## Table lab_orders

- `order_id`: lab order id.
- `appointment_id`: joins to appointments.appointment_id.
- `test_id`: joins to lab_tests.test_id.
- `ordered_at`: when the test was ordered.
- `status`: pending or completed. Examples: pending, completed.
- `resulted_at`: when the result came back; NULL while pending.
- `result_value`: numeric result in the test's unit; NULL while pending.
- `result_flag`: low, normal or high against the normal range; NULL while pending. Examples: low, normal, high.

## Table wards

- `ward_id`: ward id.
- `name`: ward name. Examples: Cardiac Care Unit, General Ward A.
- `department_id`: joins to departments.department_id.
- `ward_type`: general, private or icu. Examples: general, private, icu.
- `bed_count`: number of beds. Examples: 30.
- `daily_rate`: bed charge per day in INR. Examples: 1800.00.

## Table admissions

- `admission_id`: inpatient admission id; joins to invoices.admission_id and vitals_log.admission_id.
- `patient_id`: joins to patients.patient_id.
- `ward_id`: joins to wards.ward_id.
- `attending_doctor_id`: doctor in charge; joins to doctors.doctor_id.
- `admitted_at`: admission time.
- `discharged_at`: discharge time; NULL means the patient is still admitted.
- `admission_reason`: main reason for admission. Examples: Pneumonia, Dengue fever.
- `discharge_status`: recovered, referred or left_against_advice; NULL while admitted. Examples: recovered, referred, left_against_advice.

## Table vitals_log

- `vital_id`: vitals reading id.
- `patient_id`: joins to patients.patient_id.
- `appointment_id`: set when taken at an outpatient visit; joins to appointments.
- `admission_id`: set when taken on a ward round; joins to admissions.
- `recorded_at`: time of the reading.
- `systolic_bp`: systolic blood pressure, mmHg; 140 or above counts as high. Examples: 128.
- `diastolic_bp`: diastolic blood pressure, mmHg. Examples: 82.
- `heart_rate`: pulse, beats per minute. Examples: 76.
- `temperature_c`: body temperature in Celsius; 38.0 or above is fever. Examples: 37.1.
- `spo2_percent`: oxygen saturation percent; below 95 is low. Examples: 98.
- `weight_kg`: body weight in kg. Examples: 68.4.

## Table invoices

- `invoice_id`: invoice id; joins to payments and insurance_claims.
- `patient_id`: joins to patients.patient_id.
- `appointment_id`: set for an outpatient bill (consultation fee plus lab tests).
- `admission_id`: set for an inpatient bill (ward days plus procedures).
- `issued_on`: invoice date.
- `due_on`: payment due date.
- `subtotal`: amount before discount in INR.
- `discount`: discount in INR. Examples: 0.00.
- `total_amount`: amount billed after discount in INR; revenue is the sum of this.
- `status`: paid, partially_paid or unpaid. Examples: paid, partially_paid, unpaid.

## Table insurance_claims

- `claim_id`: claim id.
- `invoice_id`: joins to invoices.invoice_id.
- `policy_id`: joins to patient_insurance.policy_id.
- `submitted_on`: date the claim was sent to the insurer.
- `claimed_amount`: amount claimed in INR.
- `approved_amount`: amount the insurer approved; NULL while submitted, 0 if rejected.
- `status`: submitted, approved, partially_approved or rejected. Examples: approved, rejected, submitted.
- `decided_on`: date the insurer decided; NULL while submitted.
- `rejection_reason`: why a claim was rejected. Examples: Documents incomplete.

## Table payments

- `payment_id`: payment id.
- `invoice_id`: joins to invoices.invoice_id.
- `paid_on`: payment date.
- `amount`: amount received in INR; cash collected is the sum of this.
- `method`: upi, card, cash, net_banking or insurance. Examples: upi, card, insurance.
- `payer`: patient or insurance. Examples: patient, insurance.
