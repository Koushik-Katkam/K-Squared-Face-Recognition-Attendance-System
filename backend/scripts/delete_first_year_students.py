"""
K² FRS — Cleanup Utility for Cohort Maintenance.
Deletes student records matching a caller-supplied roll prefix / academic year label.
"""

import argparse
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import SessionLocal
from app.domain.models.student import Student, EnrollmentSubmission
from app.domain.models.academic import User
from app.services.academic_service import AcademicService
from sqlalchemy import text


def _escape_like(val: str) -> str:
    return val.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def delete_cohort_students(admin_email: str, roll_prefix: str, academic_year: str | None) -> None:
    clean_prefix = roll_prefix.strip().upper()
    if not clean_prefix:
        raise SystemExit("--roll-prefix must be non-empty.")

    db = SessionLocal()
    try:
        actor = db.query(User).filter(User.email == admin_email.strip().lower()).first()
        if not actor:
            raise RuntimeError(f"Admin user '{admin_email}' not found")

        like_pattern = f"{_escape_like(clean_prefix)}%"
        sub_filter = EnrollmentSubmission.roll_number.like(like_pattern, escape="\\")
        if academic_year and academic_year.strip():
            sub_filter = sub_filter | (EnrollmentSubmission.academic_year == academic_year.strip())
        target_subs = db.query(EnrollmentSubmission).filter(sub_filter).all()
        target_rolls = {sub.roll_number for sub in target_subs}

        students = db.query(Student).filter(
            (Student.roll_number.in_(target_rolls)) | Student.roll_number.like(like_pattern, escape="\\")
        ).all()

        deleted_count = 0
        for s in students:
            AcademicService.delete_student(
                db=db,
                student_id=s.id,
                user=actor,
                correlation_id=f"purge-cohort-{s.id[:8]}",
            )
            deleted_count += 1

        if academic_year and academic_year.strip():
            db.execute(
                text(
                    "DELETE FROM enrollment_submissions WHERE academic_year = :ay OR roll_number LIKE :pat ESCAPE '\\'"
                ),
                {"ay": academic_year.strip(), "pat": like_pattern},
            )
        else:
            db.execute(
                text("DELETE FROM enrollment_submissions WHERE roll_number LIKE :pat ESCAPE '\\'"),
                {"pat": like_pattern},
            )
        db.commit()
        print(f"Purged {deleted_count} student records.")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clean up student cohort records.")
    parser.add_argument("--admin-email", default=os.environ.get("ADMIN_EMAIL", ""))
    parser.add_argument("--roll-prefix", required=True)
    parser.add_argument("--academic-year", default=None)
    args = parser.parse_args()
    if not args.admin_email:
        raise SystemExit("--admin-email or ADMIN_EMAIL environment variable is required.")
    delete_cohort_students(args.admin_email, args.roll_prefix, args.academic_year)
