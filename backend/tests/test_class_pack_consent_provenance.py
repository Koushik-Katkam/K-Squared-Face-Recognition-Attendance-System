from sqlalchemy import delete
from app.domain.models.student import BiometricConsentRevision, EnrollmentProfile
from app.services.academic_service import AcademicService
from app.services.consent_service import record_consent
from app.services.model_registry_service import ModelRegistryService
from app.worker.adapters.recognizer_adapter import RecognizerAdapter


def test_pack_requires_latest_individual_consent_and_exact_verified_model(db_session, seed_data):
    db = db_session
    admin = seed_data["admin_user"]
    student, missing, withdrawn = seed_data["students"]
    ModelRegistryService.seed_default_registry(db)
    db.execute(delete(BiometricConsentRevision).where(BiometricConsentRevision.student_id == missing.id))
    revoked = record_consent(db, withdrawn.id, False, admin.id, "TEST_WITHDRAWAL")
    vector = [1.0] + [0.0] * 127
    for owner, version, digest, namespace, dim, values, verified in (
        (student, 1, RecognizerAdapter.DEFAULT_MODEL_HASH, RecognizerAdapter.DEFAULT_NAMESPACE, 128, vector, True),
        (student, 2, RecognizerAdapter.FINETUNED_HASH, RecognizerAdapter.DEFAULT_NAMESPACE, 128, vector, True),
        (student, 3, RecognizerAdapter.DEFAULT_MODEL_HASH, "foreign", 128, vector, True),
        (student, 4, RecognizerAdapter.DEFAULT_MODEL_HASH, RecognizerAdapter.DEFAULT_NAMESPACE, 512, vector, True),
        (student, 5, RecognizerAdapter.DEFAULT_MODEL_HASH, RecognizerAdapter.DEFAULT_NAMESPACE, 128, [1], True),
        (student, 6, RecognizerAdapter.DEFAULT_MODEL_HASH, RecognizerAdapter.DEFAULT_NAMESPACE, 128, vector, False),
        (missing, 1, RecognizerAdapter.DEFAULT_MODEL_HASH, RecognizerAdapter.DEFAULT_NAMESPACE, 128, vector, True),
        (withdrawn, 1, RecognizerAdapter.DEFAULT_MODEL_HASH, RecognizerAdapter.DEFAULT_NAMESPACE, 128, vector, True),
    ):
        db.add(EnrollmentProfile(student_id=owner.id, profile_version=version, model_artifact_id=digest,
                                 embedding_namespace=namespace, embedding_dimension=dim, vector_data=values,
                                 provenance_verified=verified))
    db.flush()
    pack = AcademicService.get_offering_class_pack(db, seed_data["offering"].id, admin)
    assert pack["embeddings_count"] == 1
    by_id = {entry["student_id"]: entry for entry in pack["students"]}
    assert by_id[student.id]["embeddings"] == {RecognizerAdapter.DEFAULT_NAMESPACE: vector}
    assert by_id[student.id]["profile_version"] == 1
    assert by_id[missing.id]["consent_revision"] == 0
    assert by_id[withdrawn.id]["consent_revision"] == revoked.revision
    for owner in (missing, withdrawn):
        assert not by_id[owner.id]["biometric_consent_active"]
        assert by_id[owner.id]["embeddings"] == {}
