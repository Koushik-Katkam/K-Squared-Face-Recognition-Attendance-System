"""
K² FRS — Batch Enrollment Script for Civil Engineering First-Year Students.
Enrolls 39 students into B.Tech CIVIL Class of 2030 (First Year I/IV):
- Validates image and face detection
- Uploads photo directly to Cloudinary
- Computes ArcFace 512-D, SFace 128-D, and Fine-Tuned 128-D embeddings
- Links to Cohort and generates unique institutional email
"""

import os
import sys
from pathlib import Path

# Add backend directory to path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.core.database import SessionLocal
from app.domain.models.academic import Cohort, Department
from app.domain.models.student import Student, EnrollmentProfile
from app.services.enrollment_service import EnrollmentService

# Student definition mapping: (suffix, name, filename, gender_group)
STUDENTS_DATA = [
    (i, f"Demo Candidate {i:02d}", f"demo_{i:02d}.jpeg", "Cohort A" if i % 2 == 0 else "Cohort B")
    for i in range(1, 40)
]


def format_roll(num: int) -> str:
    return f"26567T00{num:02d}"


def generate_email(name: str, num: int) -> str:
    clean = "".join(c for c in name.lower() if c.isalnum())
    return f"{clean}.{num:02d}@kucet.ac.in"


def run_batch_enrollment(soundharya_roll: int = 7):
    db = SessionLocal()
    try:
        civil_dept = db.query(Department).filter(Department.code == "CIVIL").first()
        if not civil_dept:
            print("ERROR: CIVIL department not found!")
            return

        cohort = db.query(Cohort).filter(
            Cohort.department_id == civil_dept.id,
            Cohort.admission_year == 2026,
            Cohort.graduation_year == 2030,
        ).first()

        if not cohort:
            print("ERROR: Cohort B.Tech CIVIL Class of 2030 not found!")
            return

        print(f"Target Cohort: {cohort.id} | {cohort.name}")
        students_dir = Path(__file__).resolve().parent.parent.parent / "students"

        total = len(STUDENTS_DATA)
        success_count = 0
        skipped_count = 0
        failed_count = 0

        for i, (num, name, filename) in enumerate(STUDENTS_DATA):
            actual_num = soundharya_roll if name == "Soundharyao" else num
            roll = format_roll(actual_num)
            email = generate_email(name, actual_num)
            filepath = students_dir / filename

            # Check if student already exists and enrolled
            existing = db.query(Student).filter(Student.roll_number == roll).first()
            if existing:
                profiles_count = db.query(EnrollmentProfile).filter(EnrollmentProfile.student_id == existing.id).count()
                if profiles_count >= 3:
                    print(f"[{i+1}/{total}] SKIP: {roll} ({name}) already enrolled with {profiles_count} profiles.")
                    skipped_count += 1
                    continue

            if not filepath.exists():
                print(f"[{i+1}/{total}] FAIL: File {filepath} does not exist for {name} ({roll})")
                failed_count += 1
                continue

            with open(filepath, "rb") as f:
                img_bytes = f.read()

            try:
                res = EnrollmentService.direct_enroll_student(
                    db=db,
                    roll_number=roll,
                    full_name=name,
                    department="CIVIL",
                    academic_year="2026-2030 (First Year)",
                    institutional_email=email,
                    cohort_id=cohort.id,
                    file_bytes=img_bytes,
                )
                print(f"[{i+1}/{total}] OK: {roll} | {name:25s} | Models: {len(res.get('models_enrolled', []))} | Photo: {res.get('cloudinary_photo_url')[:60]}...")
                success_count += 1
            except Exception as e:
                print(f"[{i+1}/{total}] ERROR for {roll} ({name}): {e}")
                failed_count += 1

        print(f"\nEnrollment Complete: {success_count} succeeded, {skipped_count} skipped (already present), {failed_count} failed.")

    finally:
        db.close()


if __name__ == "__main__":
    roll_choice = 7
    if len(sys.argv) > 1:
        roll_choice = int(sys.argv[1])
    run_batch_enrollment(soundharya_roll=roll_choice)
