"""
K² FRS — Deterministic Vision Orchestration State Machine & Worker Processor.
Processes queued frames, enforces per-face evidence routing, and prepares candidate proposals.
"""

from datetime import datetime, timezone
import io
import logging
import os
import time
import threading
from typing import Dict, List
import numpy as np
import cv2
from PIL import Image

Image.MAX_IMAGE_PIXELS = 40_000_000

logger = logging.getLogger("app.worker")
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload, Session
from app.domain.enums import EvidenceState, SessionState
from app.domain.models.session import AttendanceSession, RosterSnapshot
from app.domain.models.capture import CaptureBatch, Frame, FaceEvidence
from app.domain.models.student import EnrollmentProfile
from app.domain.models.job import VisionJob, WorkerHeartbeat
from app.domain.models.model_registry import PolicyVersion
from app.services.queue_service import QueueService
from app.services.storage_service import CloudinaryStorageService
from app.core.telemetry import flush_langfuse, shutdown_langfuse, trace_attributes, trace_observation
from app.worker.preprocessor import Preprocessor
from app.worker.adapters.detector_adapter import DetectorAdapter
from app.worker.adapters.recognizer_adapter import RecognizerAdapter
from app.worker.adapters.pad_adapter import PadAdapter


class VisionWorker:

    def __init__(self, worker_id: str = "vision_worker_01"):
        self.worker_id = worker_id
        self.detector = DetectorAdapter()
        self.recognizer = RecognizerAdapter()
        self.pad = PadAdapter()
        self.models_verified = bool(
            getattr(self.detector, "_detector", None) is not None
            and (
                getattr(self.recognizer, "_recognizer", None) is not None
                or getattr(self.recognizer, "_ort_session", None) is not None
            )
        )

    def record_heartbeat(
        self,
        db: Session,
        status: str = "ACTIVE",
        processed_delta: int = 0,
    ) -> WorkerHeartbeat:
        """Upserts persistent worker heartbeat telemetry for honest readiness and metrics."""
        hb = db.get(WorkerHeartbeat, self.worker_id)
        now = datetime.now(timezone.utc)
        if not hb:
            hb = WorkerHeartbeat(
                worker_id=self.worker_id,
                status=status,
                last_heartbeat_at=now,
                models_verified=self.models_verified,
                detector_hash=getattr(self.detector, "MODEL_HASH", None),
                recognizer_hash=getattr(self.recognizer, "model_hash", None),
                processed_jobs_count=max(0, processed_delta),
            )
            db.add(hb)
        else:
            hb.status = status
            hb.last_heartbeat_at = now
            hb.models_verified = self.models_verified
            hb.detector_hash = getattr(self.detector, "MODEL_HASH", None)
            hb.recognizer_hash = getattr(self.recognizer, "model_hash", None)
            if processed_delta > 0:
                hb.processed_jobs_count += processed_delta
        db.flush()
        return hb

    def process_batch(self, db: Session, limit: int = 5) -> int:
        """Claims and executes a bounded batch of queued vision jobs."""
        jobs = QueueService.claim_jobs(db, self.worker_id, limit=limit)
        processed_count = 0

        for job in jobs:
            job_id, lease_token = job.id, job.lease_token
            try:
                with db.begin_nested():
                    self.process_job(db, job, lease_token)
                processed_count += 1
            except Exception as e:
                try:
                    QueueService.record_job_failure(
                        db,
                        job_id,
                        error_message=str(e),
                        retryable=True,
                        worker_id=self.worker_id,
                        lease_token=lease_token,
                    )
                except ValueError as fence_exc:
                    logger.warning("Skipping failure record for fenced job %s: %s", job.id, fence_exc)

        return processed_count

    def process_job(self, db: Session, job: VisionJob, lease_token: str):
        """Processes a single vision job through the fenced state machine pipeline."""
        self.execute_job(db, job, lease_token)
        QueueService.complete_job(db, job.id, self.worker_id, success=True, lease_token=lease_token)

    def execute_job(self, db: Session, job: VisionJob, lease_token: str):
        """Executes full pipeline for one classroom frame."""
        frame = db.get(Frame, job.frame_id)
        if not frame:
            raise ValueError(f"Frame {job.frame_id} not found")

        # 1. Fetch session and enrolled templates
        session_stmt = (
            select(AttendanceSession)
            .options(
                selectinload(AttendanceSession.snapshot).selectinload(RosterSnapshot.items)
            )
            .where(AttendanceSession.id == job.session_id)
        )
        session = db.execute(session_stmt).scalar_one_or_none()
        if not session or not session.snapshot:
            raise ValueError(f"Session {job.session_id} lacks frozen roster snapshot")

        eligible_student_ids = [item.student_id for item in session.snapshot.items]

        # Fetch active operational policy bound to session
        policy = db.get(PolicyVersion, session.policy_version_id) if session.policy_version_id else None
        match_thresh = policy.match_cosine_threshold if policy else 0.363
        margin_thresh = policy.margin_threshold if policy else 0.10
        min_size = policy.min_face_size_pixels if policy else 24
        pad_mandatory = policy.pad_mandatory if policy else True
        pad_thresh = policy.pad_threshold if policy else 0.85

        # Fetch enrolled profile vectors for eligible students (BIO-01: strict namespace & dimension invariant)
        from app.services.consent_service import consenting_students, lock_consent_revisions
        profiles_stmt = select(EnrollmentProfile).where(
            EnrollmentProfile.student_id.in_(consenting_students()),
            EnrollmentProfile.model_artifact_id == self.recognizer.model_hash,
            EnrollmentProfile.student_id.in_(eligible_student_ids),
            EnrollmentProfile.is_active == True,
            EnrollmentProfile.embedding_dimension == self.recognizer.embedding_dim,
            EnrollmentProfile.embedding_namespace == self.recognizer.namespace,
        )
        profiles = list(db.execute(profiles_stmt).scalars().all())
        profile_by_student = {profile.student_id: profile for profile in profiles}
        roster_gallery: Dict[str, List[float]] = {
            student_id: profile.vector_data for student_id, profile in profile_by_student.items()
        }

        prepared_roster = RecognizerAdapter.prepare_roster(roster_gallery)

        # 2. Open frame image from Cloudinary or shared storage
        try:
            frame_bytes = CloudinaryStorageService.load_image_bytes(frame.storage_path)
            image = Image.open(io.BytesIO(frame_bytes))
        except Exception as e:
            raise FileNotFoundError(
                f"Frame image not found at storage path: {frame.storage_path}. Error: {e}"
            )

        evidence = []
        with trace_observation(
            "process-classroom-frame",
            as_type="span",
            input={
                "job_id": job.id,
                "frame_id": frame.id,
                "eligible_roster_count": len(eligible_student_ids),
                "enrolled_profiles_count": len(roster_gallery),
                "frame_width": image.width,
                "frame_height": image.height,
                "match_threshold": match_thresh,
                "margin_threshold": margin_thresh,
                "pad_mandatory": pad_mandatory,
            },
            metadata={
                "worker_id": self.worker_id,
                "recognizer_namespace": self.recognizer.namespace,
                "embedding_dim": self.recognizer.embedding_dim,
            },
        ) as root_obs:
            with trace_attributes(
                session_id=str(job.session_id),
                tags=["vision-worker", f"model:{self.recognizer.namespace}"],
            ):
                # 3. Detect faces
                t_det_start = time.perf_counter()
                with trace_observation(
                    "detect-faces",
                    as_type="span",
                    model=getattr(self.detector, "DEFAULT_FILENAME", "face_detection_yunet_2023mar.onnx"),
                    model_parameters={"img_width": image.width, "img_height": image.height},
                    input={"frame_width": image.width, "frame_height": image.height},
                ) as det_obs:
                    detections = self.detector.detect_faces(image)
                    det_ms = round((time.perf_counter() - t_det_start) * 1000.0, 2)
                    avg_det_conf = (
                        round(sum(float(d.score) for d in detections) / len(detections), 4)
                        if detections
                        else 0.0
                    )
                    det_obs.update(
                        output={
                            "detection_count": len(detections),
                            "avg_detection_score": avg_det_conf,
                            "latency_ms": det_ms,
                        }
                    )

                usable_items: List[Dict[str, object]] = []
                rejected_reasons: Dict[str, int] = {}
                align_fallbacks = 0
                matched_scores: List[float] = []
                state_counts: Dict[str, int] = {}
                pad_counts: Dict[str, int] = {"PASS": 0, "FAIL": 0, "UNCERTAIN": 0, "ERROR": 0}

                with trace_observation(
                    "evaluate-face-quality",
                    as_type="guardrail",
                    input={"faces_detected": len(detections), "min_variance": 50.0, "min_size_px": min_size},
                ) as q_obs:
                    for det in detections:
                        crop = Preprocessor.extract_face_crop(image, det.box)
                        quality = self.recognizer.assess_quality(crop, min_variance=50.0, min_size=min_size)
                        if not quality.is_usable:
                            rejected_reasons[quality.reason_code] = rejected_reasons.get(quality.reason_code, 0) + 1
                            state_counts[EvidenceState.INSUFFICIENT_EVIDENCE.value] = (
                                state_counts.get(EvidenceState.INSUFFICIENT_EVIDENCE.value, 0) + 1
                            )
                            evidence.append(
                                FaceEvidence(
                                    frame_id=frame.id,
                                    box_x1=det.box[0],
                                    box_y1=det.box[1],
                                    box_x2=det.box[2],
                                    box_y2=det.box[3],
                                    detection_score=det.score,
                                    quality_score=quality.score,
                                    quality_reason=quality.reason_code,
                                    evidence_state=EvidenceState.INSUFFICIENT_EVIDENCE,
                                    reason_code=quality.reason_code,
                                    model_artifact_hash=det.detector_model_hash,
                                )
                            )
                        else:
                            usable_items.append({"det": det, "crop": crop, "quality": quality})
                    q_obs.update(
                        output={
                            "usable_faces": len(usable_items),
                            "rejected_faces": len(detections) - len(usable_items),
                            "rejection_reasons": rejected_reasons,
                        }
                    )

                usable_faces = len(usable_items)
                if usable_items:
                    with trace_observation(
                        "extract-face-embeddings",
                        as_type="embedding",
                        model=self.recognizer.namespace,
                        model_parameters={"embedding_dim": self.recognizer.embedding_dim},
                        usage_details={"faces": usable_faces},
                        input={"usable_faces": usable_faces},
                    ) as emb_obs:
                        cv_img = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
                        for item in usable_items:
                            det = item["det"]
                            crop = item["crop"]
                            if det.raw_face is not None:
                                try:
                                    item["emb"] = self.recognizer.align_and_compute_embedding(cv_img, det.raw_face)
                                except (cv2.error, ValueError, RuntimeError) as align_exc:
                                    align_fallbacks += 1
                                    logger.warning(
                                        "5-landmark alignment failed for frame %s; falling back to bbox crop: %s",
                                        frame.id,
                                        align_exc,
                                    )
                                    item["emb"] = self.recognizer.compute_embedding(crop)
                            else:
                                item["emb"] = self.recognizer.compute_embedding(crop)
                        emb_obs.update(output={"extracted_count": usable_faces, "alignment_fallbacks": align_fallbacks})

                    with trace_observation(
                        "search-enrolled-roster",
                        as_type="retriever",
                        input={
                            "query_count": usable_faces,
                            "gallery_size": len(roster_gallery),
                            "match_threshold": match_thresh,
                            "margin_threshold": margin_thresh,
                        },
                    ) as ret_obs:
                        for item in usable_items:
                            det = item["det"]
                            emb = item["emb"]
                            face_w = int(round((det.box[2] - det.box[0]) * image.width)) if len(det.box) >= 4 else 0
                            eff_match_thresh = (match_thresh + 0.02) if (0 < face_w < 50) else match_thresh
                            candidate = self.recognizer.search_exact_roster(
                                query_vector=emb.vector,
                                enrolled_profiles=prepared_roster,
                                match_threshold=eff_match_thresh,
                                margin_threshold=margin_thresh,
                            )
                            item["candidate"] = candidate
                            if candidate.is_matched:
                                matched_scores.append(float(candidate.similarity_score))
                        mean_sim = round(sum(matched_scores) / len(matched_scores), 4) if matched_scores else 0.0
                        ret_obs.update(output={"candidate_matches": len(matched_scores), "mean_matched_similarity": mean_sim})

                    with trace_observation(
                        "verify-face-liveness",
                        as_type="guardrail",
                        input={"mandatory": pad_mandatory, "threshold": pad_thresh, "faces_checked": usable_faces},
                    ) as pad_obs:
                        for item in usable_items:
                            det = item["det"]
                            crop = item["crop"]
                            quality = item["quality"]
                            emb = item["emb"]
                            candidate = item["candidate"]

                            sec = self.pad.verify_liveness(crop, mandatory=pad_mandatory, threshold=pad_thresh)
                            if sec.status in pad_counts:
                                pad_counts[sec.status] += 1
                            else:
                                pad_counts["PASS"] += 1

                            if sec.status in ["FAIL", "UNCERTAIN", "ERROR"]:
                                pad_state = (
                                    EvidenceState.SECURITY_FAIL if sec.status == "FAIL"
                                    else (EvidenceState.SECURITY_UNCERTAIN if sec.status == "UNCERTAIN" else EvidenceState.PIPELINE_ERROR)
                                )
                                state_counts[pad_state.value] = state_counts.get(pad_state.value, 0) + 1
                                evidence.append(
                                    FaceEvidence(
                                        frame_id=frame.id,
                                        box_x1=det.box[0],
                                        box_y1=det.box[1],
                                        box_x2=det.box[2],
                                        box_y2=det.box[3],
                                        detection_score=det.score,
                                        quality_score=quality.score,
                                        quality_reason=quality.reason_code,
                                        candidate_student_id=candidate.student_id if candidate.is_matched else None,
                                        similarity_score=candidate.similarity_score,
                                        score_margin=candidate.margin_to_second,
                                        evidence_state=pad_state,
                                        reason_code=sec.reason_code or f"PAD_{sec.status}",
                                        model_artifact_hash=emb.recognizer_model_hash,
                                    )
                                )
                                continue

                            if candidate.is_matched:
                                state = EvidenceState.CANDIDATE
                            elif candidate.reason_code == "AMBIGUOUS_LOOKALIKE_CONFLICT":
                                state = EvidenceState.REVIEW
                            else:
                                state = EvidenceState.UNKNOWN
                            state_counts[state.value] = state_counts.get(state.value, 0) + 1

                            evidence.append(
                                FaceEvidence(
                                    frame_id=frame.id,
                                    box_x1=det.box[0],
                                    box_y1=det.box[1],
                                    box_x2=det.box[2],
                                    box_y2=det.box[3],
                                    detection_score=det.score,
                                    quality_score=quality.score,
                                    quality_reason=quality.reason_code,
                                    candidate_student_id=candidate.student_id if (candidate.is_matched or state == EvidenceState.REVIEW) else None,
                                    similarity_score=candidate.similarity_score,
                                    score_margin=candidate.margin_to_second,
                                    evidence_state=state,
                                    reason_code=candidate.reason_code,
                                    model_artifact_hash=emb.recognizer_model_hash,
                                )
                            )
                        pad_obs.update(output={"counts": pad_counts})

                root_obs.update(
                    output={
                        "detections": len(detections),
                        "usable_faces": usable_faces,
                        "state_counts": state_counts,
                    }
                )

        # 10. Re-verify active worker lease fence before persisting evidence or updating frame/session state (NEW-57)
        QueueService.assert_active_lease(db, job.id, self.worker_id, lease_token=lease_token)

        # A consent revision may have changed while the model was running.
        candidate_ids = {face.candidate_student_id for face in evidence if face.candidate_student_id}
        if candidate_ids:
            lock_consent_revisions(db, candidate_ids, exclusive=False)
            consulted_profiles = {
                profile_by_student[student_id].id for student_id in candidate_ids
                if student_id in profile_by_student
            }
            still_granted = set(db.scalars(
                profiles_stmt.with_only_columns(EnrollmentProfile.student_id)
                .where(EnrollmentProfile.id.in_(consulted_profiles))
            ))
            for face in evidence:
                if face.candidate_student_id and face.candidate_student_id not in still_granted:
                    face.candidate_student_id = None
                    face.similarity_score = None
                    face.score_margin = None
                    if face.evidence_state in (EvidenceState.CANDIDATE, EvidenceState.REVIEW):
                        face.evidence_state = EvidenceState.UNKNOWN
                        face.reason_code = "BIOMETRIC_CONSENT_WITHDRAWN"

        db.add_all(evidence)

        # Serialize the final frame count so simultaneous completions cannot each
        # see the other as pending and leave a finished session in PROCESSING.
        session = db.scalars(
            select(AttendanceSession).where(AttendanceSession.id == session.id)
            .with_for_update().execution_options(populate_existing=True)
        ).one()
        frame.status = "PROCESSED"

        # R14: Verify batch completion: check if other sweep frames remain pending for this session
        pending_frames_stmt = (
            select(func.count(Frame.id))
            .join(CaptureBatch, CaptureBatch.id == Frame.batch_id)
            .where(
                CaptureBatch.session_id == session.id,
                Frame.id != frame.id,
                Frame.status.in_(["QUEUED", "PROCESSING", "PENDING"]),
            )
        )
        remaining_pending = db.execute(pending_frames_stmt).scalar() or 0

        # Only transition session to IN_REVIEW when all queued sweep frames in the batch are processed
        if remaining_pending == 0:
            if session.state in [SessionState.ROSTER_FROZEN, SessionState.CAPTURING, SessionState.PROCESSING]:
                session.state = SessionState.IN_REVIEW
        else:
            if session.state in [SessionState.ROSTER_FROZEN, SessionState.CAPTURING]:
                session.state = SessionState.PROCESSING

        from app.schemas.events import EventMessage, RealtimeEventType
        from app.services.event_broadcaster import broadcaster

        broadcaster.publish_sync(EventMessage(
            channel=f"session:{session.id}",
            event_type=RealtimeEventType.FRAME_PROCESSED,
            payload={"frame_id": frame.id, "session_id": session.id, "state": session.state},
        ), db=db)
        db.flush()

    def process_committed_claim(self, db, job, token, session_factory, *, renewal_interval=None):
        """Renew a committed claim in its own DB session while inference uses the original one."""
        from app.core.config import settings
        from app.core.database import set_rls_session_context

        done = threading.Event()
        job_id = job.id
        interval = renewal_interval or min(10.0, settings.JOB_LEASE_TIMEOUT_SECONDS / 3)

        def renew():
            while not done.wait(interval):
                try:
                    with session_factory() as lease_db:
                        set_rls_session_context(lease_db, user_id=self.worker_id, role="WORKER")
                        if not QueueService.heartbeat(lease_db, job_id, self.worker_id, token):
                            return
                        self.record_heartbeat(lease_db, status="ACTIVE")
                        lease_db.commit()
                except SQLAlchemyError:
                    # Final publication still checks this exact, unexpired claim.
                    logger.warning("Could not renew worker claim for job %s", job_id)

        thread = threading.Thread(target=renew, name="vision-lease-renewal", daemon=True)
        thread.start()
        try:
            self.process_job(db, job, token)
            self.record_heartbeat(db, status="ACTIVE", processed_delta=1)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            # Release result locks before joining a heartbeat waiting on the same row.
            done.set()
            thread.join()


def run_worker_loop(worker_id: str | None = None, poll_interval_seconds: float = 2.0):
    """
    Continuous queue processing daemon for VisionWorker.
    Handles graceful termination on SIGINT/SIGTERM.
    Leases and executes vision inference jobs.
    """
    import signal
    import sys
    import time
    import uuid
    from datetime import datetime, timezone
    from app.core.database import SessionLocal, set_rls_session_context
    from app.services.queue_service import QueueService

    worker_id = worker_id or f"vision-worker-{uuid.uuid4().hex[:8]}"
    logger.info(f"Starting FRS Vision Worker [{worker_id}]...")

    worker = VisionWorker(worker_id=worker_id)
    running = True

    def handle_signal(sig, frame):
        nonlocal running
        logger.warning(f"Received termination signal ({sig}). Initiating graceful worker shutdown...")
        running = False

    try:
        signal.signal(signal.SIGINT, handle_signal)
        signal.signal(signal.SIGTERM, handle_signal)
    except (ValueError, AttributeError):
        # When running in threads or environments where signal handling is restricted
        pass

    logger.info(f"Vision Worker [{worker_id}] initialized. Listening for queued capture frames...")

    last_purge_ts = 0.0
    purge_interval_sec = float(os.getenv("RETENTION_PURGE_INTERVAL_SECONDS", "3600"))
    retention_days = int(os.getenv("RAW_FRAME_RETENTION_DAYS", "7"))
    last_deletion_ts = 0.0
    deletion_interval_sec = float(os.getenv("BIOMETRIC_DELETION_INTERVAL_SECONDS", "60"))

    while running:
        db = SessionLocal()
        try:
            set_rls_session_context(db, user_id=worker_id, role="WORKER")
            worker.record_heartbeat(db, status="ACTIVE")
            db.commit()

            now_mono = time.monotonic()
            if now_mono - last_purge_ts >= purge_interval_sec:
                try:
                    from app.services.governance_service import GovernanceService
                    from app.schemas.governance import PurgeRequest
                    from app.domain.enums import UserRole
                    from app.domain.models.academic import User

                    sys_admin = db.execute(
                        select(User).where(User.role == UserRole.SUPER_ADMIN)
                    ).scalars().first()
                    if sys_admin is not None:
                        purge_res = GovernanceService.purge_raw_frames(
                            db=db,
                            request=PurgeRequest(retention_days=retention_days),
                            user=sys_admin,
                            correlation_id=f"worker-purge-{uuid.uuid4().hex[:8]}",
                        )
                        db.commit()
                        if purge_res.purged_frames_count > 0:
                            logger.info(
                                f"Scheduled retention purge removed {purge_res.purged_frames_count} expired frames ({purge_res.freed_bytes} bytes)."
                            )
                except Exception as purge_exc:
                    db.rollback()
                    logger.warning(f"Scheduled retention purge skipped/failed: {purge_exc}")
                last_purge_ts = now_mono

            if now_mono - last_deletion_ts >= deletion_interval_sec:
                try:
                    from app.services.governance_service import GovernanceService
                    from app.core.slo import slo_registry

                    del_res = GovernanceService.process_pending_biometric_deletions(db=db, limit=50)
                    db.commit()
                    if del_res.get("processed", 0) > 0:
                        slo_registry.record_event(
                            "biometric_retention_purge",
                            is_bad=(del_res.get("failed", 0) > 0),
                        )
                    if del_res.get("confirmed", 0) > 0 or del_res.get("failed", 0) > 0:
                        logger.info(
                            f"Periodic biometric deletion sweep: confirmed={del_res.get('confirmed')}, failed={del_res.get('failed')}"
                        )
                except Exception as del_exc:
                    db.rollback()
                    logger.warning(f"Periodic biometric deletion sweep failed: {del_exc}")
                last_deletion_ts = now_mono

            reaped = QueueService.reap_expired_exhausted_jobs(db)
            if reaped > 0:
                db.commit()

            claimed_jobs = QueueService.claim_jobs(db, worker_id=worker_id, limit=1)
            if claimed_jobs:
                claims = [(job, job.id, job.lease_token) for job in claimed_jobs]
                db.commit()
                from app.core.slo import slo_registry
                for job, job_id, lease_token in claims:
                    if not running:
                        break
                    logger.info(f"Processing vision job {job.id} (type={job.job_type}, frame={job.frame_id})...")
                    t_job_start = time.monotonic()
                    try:
                        worker.process_committed_claim(db, job, lease_token, SessionLocal)
                        elapsed_ms = (time.monotonic() - t_job_start) * 1000.0
                        slo_registry.record_event("sweep_latency_p95", is_bad=(elapsed_ms > 2500.0))
                        logger.info(f"Job {job.id} SUCCEEDED in {elapsed_ms:.1f}ms.")
                    except Exception as exc:
                        db.rollback()
                        elapsed_ms = (time.monotonic() - t_job_start) * 1000.0
                        slo_registry.record_event("sweep_latency_p95", is_bad=True)
                        logger.error(f"Job {job.id} FAILED: {exc}")
                        try:
                            QueueService.record_job_failure(
                                db,
                                job_id,
                                str(exc),
                                retryable=True,
                                worker_id=worker_id,
                                lease_token=lease_token,
                            )
                            db.commit()
                        except ValueError as fence_exc:
                            db.rollback()
                            logger.warning("Skipping failure update for fenced job %s: %s", job.id, fence_exc)
                flush_langfuse()
            else:
                db.rollback()
                time.sleep(poll_interval_seconds)
        except Exception as exc:
            db.rollback()
            logger.error(f"Worker queue polling error: {exc}")
            time.sleep(poll_interval_seconds)
        finally:
            try:
                db.close()
            except SQLAlchemyError as close_exc:
                logger.debug("Worker DB session close error: %s", close_exc)

    # Mark worker stopped cleanly on shutdown
    stop_db = SessionLocal()
    try:
        set_rls_session_context(stop_db, user_id=worker_id, role="WORKER")
        worker.record_heartbeat(stop_db, status="STOPPED")
        stop_db.commit()
    except SQLAlchemyError as stop_exc:
        stop_db.rollback()
        logger.warning("Failed to record worker shutdown heartbeat: %s", stop_exc)
    finally:
        stop_db.close()

    shutdown_langfuse()
    logger.info(f"Vision Worker [{worker_id}] stopped cleanly.")


if __name__ == "__main__":
    run_worker_loop()
