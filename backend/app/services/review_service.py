"""
K² FRS — Cross-Photo Reconciliation & Faculty Proposal Review Service.
Consolidates sightings across multi-photo batches, enforces open-set uncertainty separation.
"""

from typing import List, Dict, Set
from collections import Counter
from sqlalchemy import select
from sqlalchemy.orm import selectinload, Session
from app.core.errors import BusinessRuleViolationError, PermissionDeniedError, ResourceNotFoundError, StateTransitionError
from app.domain.enums import AuditAction, EvidenceState, AttendanceStatus, SessionState
from app.domain.models.audit import AuditEvent
from app.domain.models.session import AttendanceSession, RosterSnapshot
from app.domain.models.capture import CaptureBatch, Frame, FaceEvidence
from app.schemas.events import EventMessage, RealtimeEventType
from app.schemas.review import (
    CandidateProposalItem,
    UnknownFaceItem,
    RecaptureHint,
    SessionProposalReviewResponse,
)


class ReviewService:

    @staticmethod
    def start_manual_review(
        db: Session, session_id: str, faculty_id: str, actor_id: str, correlation_id: str,
    ) -> SessionProposalReviewResponse:
        from app.services.academic_service import AcademicService
        from app.services.event_broadcaster import broadcaster

        session = db.scalar(select(AttendanceSession).where(
            AttendanceSession.id == session_id,
        ).with_for_update().execution_options(populate_existing=True))
        if session is None:
            raise ResourceNotFoundError("AttendanceSession", session_id)
        if session.faculty_id != faculty_id:
            raise PermissionDeniedError("Only the conducting faculty can start manual roll call.", "FACULTY_MISMATCH")
        AcademicService.verify_faculty_assignment(
            db, faculty_id, session.offering_id, session.class_group_id, session.session_date, session.slot_id,
        )
        AcademicService.require_open_term(db, session.offering_id)
        if session.state == SessionState.IN_REVIEW and session.manual_review:
            return ReviewService.generate_session_proposal(db, session_id)
        if session.state != SessionState.ROSTER_FROZEN or db.scalar(
            select(Frame.id).join(CaptureBatch, CaptureBatch.id == Frame.batch_id)
            .where(CaptureBatch.session_id == session_id).limit(1)
        ):
            raise StateTransitionError(
                "Start manual roll call before uploading any classroom photos.", session.state, SessionState.IN_REVIEW,
            )
        if session.snapshot is None or not session.snapshot.items:
            raise BusinessRuleViolationError("The frozen roster is empty.", "EMPTY_FROZEN_ROSTER")
        session.manual_review = True
        session.state = SessionState.IN_REVIEW
        db.add(AuditEvent(
            session_id=session_id, actor_id=actor_id, action=AuditAction.PROPOSAL_REVIEWED,
            reason="Faculty started photo-free roll call.", correlation_id=correlation_id,
        ))
        broadcaster.publish_sync(EventMessage(
            event_type=RealtimeEventType.SESSION_STATE_CHANGED,
            channel=f"session:{session_id}",
            payload={"session_id": session_id, "state": SessionState.IN_REVIEW, "manual_review": True},
        ), db=db)
        db.flush()
        return ReviewService.generate_session_proposal(db, session_id)

    @staticmethod
    def generate_session_proposal(
        db: Session,
        session_id: str,
    ) -> SessionProposalReviewResponse:
        """
        Reconciles evidence across all frames for a session and produces a candidate
        proposal for faculty review. Does NOT finalize attendance or decide absence.
        """
        session_stmt = (
            select(AttendanceSession)
            .options(
                selectinload(AttendanceSession.snapshot).selectinload(RosterSnapshot.items)
            )
            .where(AttendanceSession.id == session_id)
        )
        session = db.execute(session_stmt).scalar_one_or_none()
        if not session or not session.snapshot:
            raise ResourceNotFoundError("Session/RosterSnapshot", session_id)

        roster_items = session.snapshot.items
        total_eligible = len(roster_items)

        from app.services.consent_service import consenting_students
        from app.domain.models.student import Student
        roster_ids = {r.student_id for r in roster_items}
        consenting_ids = set() if session.manual_review else set(db.scalars(select(Student.id).where(
            Student.id.in_(roster_ids), Student.id.in_(consenting_students())
        )))

        frames_stmt = (
            select(Frame)
            .join(CaptureBatch, CaptureBatch.id == Frame.batch_id)
            .options(selectinload(Frame.faces))
            .where(CaptureBatch.session_id == session_id)
        )
        frames = list(db.execute(frames_stmt).scalars().all())

        sightings_by_student: Dict[str, List[FaceEvidence]] = {}
        unknown_faces: List[UnknownFaceItem] = []
        recapture_hints: List[RecaptureHint] = []

        for frame in frames:
            frame_faces = list(frame.faces)
            low_quality_faces = [f for f in frame_faces if f.quality_score is not None and f.quality_score < 0.5]
            if len(low_quality_faces) > 3 or (frame_faces and len(low_quality_faces) / len(frame_faces) > 0.4):
                recapture_hints.append(
                    RecaptureHint(
                        frame_id=frame.id,
                        issue="HIGH_BLUR_OR_LOW_CONTRAST",
                        recommendation="Frame has high blur or low illumination. Consider capturing an additional photo from a closer angle with stable lighting.",
                    )
                )

            for face in frame_faces:
                if (face.evidence_state in [EvidenceState.CANDIDATE, EvidenceState.REVIEW]) and face.candidate_student_id in consenting_ids:
                    sightings_by_student.setdefault(face.candidate_student_id, []).append(face)
                elif face.evidence_state == EvidenceState.UNKNOWN:
                    unknown_faces.append(
                        UnknownFaceItem(
                            evidence_id=face.id,
                            frame_id=frame.id,
                            box_x1=face.box_x1,
                            box_y1=face.box_y1,
                            box_x2=face.box_x2,
                            box_y2=face.box_y2,
                            quality_score=face.quality_score or 0.0,
                            reason=face.reason_code,
                        )
                    )

        # Classroom coverage analysis across sweep
        if frames and total_eligible > 0 and len(frames) >= 2:
            if len(sightings_by_student) < (total_eligible * 0.50):
                recapture_hints.append(
                    RecaptureHint(
                        frame_id=frames[-1].id,
                        issue="LOW_CLASSROOM_COVERAGE",
                        recommendation=f"Only {len(sightings_by_student)} of {total_eligible} enrolled students detected across {len(frames)} photos. Capture additional wide-angle sweeps covering back rows and room corners.",
                    )
                )

        candidate_proposals: List[CandidateProposalItem] = []
        proposed_present_count = 0
        uncertain_count = 0

        for roster_student in roster_items:
            student_id = roster_student.student_id
            sightings = sightings_by_student.get(student_id, [])

            if sightings:
                best_sighting = max(sightings, key=lambda s: (s.similarity_score or 0.0, s.quality_score or 0.0))
                highest_sim = best_sighting.similarity_score or 0.0
                best_margin = best_sighting.score_margin or 0.0
                sighted_frame_ids = sorted(list({s.frame_id for s in sightings if s.frame_id}))

                # Multi-photo conflict detection: multiple distinct faces in same frame claiming same identity
                frame_id_counts = Counter(s.frame_id for s in sightings if s.frame_id)
                has_same_frame_duplicate = any(count > 1 for count in frame_id_counts.values())

                if has_same_frame_duplicate:
                    proposal_status = None
                    evidence_state = EvidenceState.REVIEW
                    requires_manual = True
                    reason = "SAME_FRAME_MULTIPLE_DETECTIONS_CONFLICT"
                    uncertain_count += 1
                elif best_sighting.evidence_state == EvidenceState.REVIEW or best_margin < 0.10:
                    proposal_status = None
                    evidence_state = EvidenceState.REVIEW
                    requires_manual = True
                    reason = "LOW_MARGIN_AMBIGUOUS_CANDIDATE"
                    uncertain_count += 1
                elif highest_sim < 0.363:
                    proposal_status = None
                    evidence_state = EvidenceState.REVIEW
                    requires_manual = True
                    reason = "LOW_CONFIDENCE_BELOW_THRESHOLD"
                    uncertain_count += 1
                else:
                    proposal_status = AttendanceStatus.PRESENT_CONFIRMED
                    evidence_state = EvidenceState.CANDIDATE
                    requires_manual = False
                    reason = "HIGH_CONFIDENCE_MATCH"
                    proposed_present_count += 1

                candidate_proposals.append(
                    CandidateProposalItem(
                        student_id=student_id,
                        roll_number=roster_student.roll_number,
                        full_name=roster_student.full_name,
                        proposal_status=proposal_status,
                        evidence_state=evidence_state,
                        highest_similarity_score=round(highest_sim, 4),
                        sightings_count=len(sightings),
                        sighted_frame_ids=sighted_frame_ids,
                        requires_manual_attention=requires_manual,
                        uncertainty_reason=reason,
                        frame_id=best_sighting.frame_id,
                        detection_id=best_sighting.id,
                        match_threshold=0.363,
                        model_version=best_sighting.model_artifact_hash,
                        quality_score=round(best_sighting.quality_score, 4) if best_sighting.quality_score is not None else None,
                        is_simulated=best_sighting.model_artifact_hash == "baseline_mock" or "mock" in (best_sighting.model_artifact_hash or "").lower(),
                    )
                )
            else:
                # FRS P0.8 Invariant: Zero sightings must produce UNKNOWN / NO_CAMERA_SIGHTING, never automatic absence.
                # Blur/quality explanations must NEVER be attributed to an unsighted student.
                if session.manual_review:
                    zero_sighting_reason = "MANUAL_ROLL_CALL"
                elif student_id not in consenting_ids:
                    zero_sighting_reason = "NON_BIOMETRIC_ALTERNATIVE_REQUIRED (CONSENT WITHHELD)"
                else:
                    zero_sighting_reason = "NO_CAMERA_SIGHTING"
                candidate_proposals.append(
                    CandidateProposalItem(
                        student_id=student_id,
                        roll_number=roster_student.roll_number,
                        full_name=roster_student.full_name,
                        proposal_status=None,
                        evidence_state=EvidenceState.UNKNOWN,
                        highest_similarity_score=None,
                        sightings_count=0,
                        sighted_frame_ids=[],
                        requires_manual_attention=True,
                        uncertainty_reason=zero_sighting_reason,
                        frame_id=None,
                        detection_id=None,
                        match_threshold=None,
                        model_version=None,
                        quality_score=None,
                        is_simulated=False,
                    )
                )

        proposed_absent_count = sum(1 for c in candidate_proposals if c.proposal_status == AttendanceStatus.ABSENT_CONFIRMED)

        # Vision processing lifecycle contract: all frames must be in PROCESSED status
        is_processing_complete = True
        job_state = "PROPOSAL_READY"
        if frames and any(f.status != "PROCESSED" for f in frames):
            is_processing_complete = False
            job_state = "PROCESSING"

        return SessionProposalReviewResponse(
            session_id=session_id,
            total_eligible_students=total_eligible,
            proposed_present_count=proposed_present_count,
            proposed_absent_count=proposed_absent_count,
            uncertain_count=uncertain_count,
            unknown_faces_count=len(unknown_faces),
            is_processing_complete=is_processing_complete,
            job_state=job_state,
            candidates=candidate_proposals,
            unknown_faces=unknown_faces,
            recapture_hints=recapture_hints,
        )
