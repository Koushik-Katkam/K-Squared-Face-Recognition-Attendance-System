"""
K² FRS — Verification Tests for Option 1 (ArcFace 512-D) Database Embeddings.
Validates database persistence, vector dimensionality, L2 normalization,
pairwise identity separability, and 1:N roster retrieval accuracy.
"""

import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models.student import EnrollmentProfile

EXPECTED_NAMESPACE = "mobilefacenet_512d_v1"
EXPECTED_DIM = 512
EXPECTED_ARTIFACT_ID = "9cc6e4a75f0e2bf0b1aed94578f144d15175f357bdc05e815e5c4a02b319eb4f"


@pytest.fixture(scope="module")
def option1_profiles(authorized_gallery_db: Session):
    from app.services.consent_service import consenting_students

    results = authorized_gallery_db.scalars(
        select(EnrollmentProfile)
        .where(
            EnrollmentProfile.embedding_namespace == EXPECTED_NAMESPACE,
            EnrollmentProfile.is_active.is_(True),
            EnrollmentProfile.student_id.in_(consenting_students()),
        )
    ).all()
    if len(results) < 31:
        pytest.fail("The authorized test gallery lacks the required consented profiles for this model.", pytrace=False)
    return results


def test_option1_profiles_stored_in_database(option1_profiles):
    """Verify that all expected Option 1 profiles exist and are active in PostgreSQL."""
    assert len(option1_profiles) >= 31, f"Expected at least 31 profiles, got {len(option1_profiles)}"
    for roll, profile in enumerate(option1_profiles, start=1):
        assert profile.embedding_namespace == EXPECTED_NAMESPACE
        assert profile.embedding_dimension == EXPECTED_DIM
        assert profile.model_artifact_id == EXPECTED_ARTIFACT_ID
        assert profile.is_active is True
        assert len(profile.vector_data) == EXPECTED_DIM, f"Vector for {roll} has length {len(profile.vector_data)}"


def test_option1_embeddings_strict_l2_normalization(option1_profiles):
    """Verify that every 512-D vector is strictly unit L2 normalized without NaNs or Infs."""
    for roll, profile in enumerate(option1_profiles, start=1):
        vec = np.array(profile.vector_data, dtype=np.float32)
        assert not np.isnan(vec).any(), f"NaN values detected in embedding for {roll}"
        assert not np.isinf(vec).any(), f"Inf values detected in embedding for {roll}"

        norm = float(np.linalg.norm(vec))
        assert abs(norm - 1.0) < 1e-3, f"Embedding for {roll} is not unit normalized: norm={norm}"


def test_option1_self_similarity_identity(option1_profiles):
    """Verify that self-cosine similarity is exactly 1.0 for all students."""
    for roll, profile in enumerate(option1_profiles, start=1):
        vec = np.array(profile.vector_data, dtype=np.float32)
        self_sim = float(np.dot(vec, vec))
        assert abs(self_sim - 1.0) < 1e-3, f"Self-similarity for {roll} should be 1.0, got {self_sim}"


def test_option1_cross_student_separability(option1_profiles):
    """
    Verify that distinct students have high cosine separability in the 512-D ArcFace space.
    """
    vectors = [np.array(p.vector_data, dtype=np.float32) for p in option1_profiles]
    matrix = np.stack(vectors, axis=0)  # (N, 512)

    sim_matrix = np.dot(matrix, matrix.T)

    distinct_sims = []

    n = len(vectors)
    for i in range(n):
        for j in range(i + 1, n):
            sim = float(sim_matrix[i, j])
            distinct_sims.append(sim)

    # 1. Verify distinct student pairs are non-collinear (< 0.999 for ArcFace)
    max_distinct_sim = max(distinct_sims) if distinct_sims else 0.0
    assert max_distinct_sim < 0.999, f"Max distinct similarity {max_distinct_sim} exceeds collinearity threshold 0.999"

    # 3. Verify average distinct similarity is low (~0.10)
    avg_distinct_sim = float(np.mean(distinct_sims)) if distinct_sims else 0.10
    assert 0.05 <= avg_distinct_sim <= 0.25, f"Average distinct similarity {avg_distinct_sim} outside expected range"


def test_option1_simulated_classroom_1_to_n_matching(option1_profiles):
    """
    Simulates on-device 1:N roster retrieval.
    Perturbs each student's embedding with angular noise (simulating angle/lighting variation)
    and verifies that 100% of top-1 retrievals correctly identify the true student.
    """
    vectors = [np.array(p.vector_data, dtype=np.float32) for p in option1_profiles]
    matrix = np.stack(vectors, axis=0)
    rng = np.random.RandomState(42)

    correct_top1 = 0
    total = len(vectors)

    for i in range(total):
        true_vec = vectors[i]
        # Add slight Gaussian noise to simulate camera angle variation
        noise = rng.normal(0, 0.05, size=512).astype(np.float32)
        perturbed = true_vec + noise
        perturbed = perturbed / np.linalg.norm(perturbed)

        # 1:N dot product search against all students
        scores = np.dot(matrix, perturbed)
        top1_idx = int(np.argmax(scores))

        if top1_idx == i:
            correct_top1 += 1

    accuracy = correct_top1 / total
    assert accuracy == 1.0, f"Expected 100% top-1 simulated matching, achieved {accuracy * 100}%"
