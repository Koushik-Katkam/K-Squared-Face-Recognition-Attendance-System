//! Deterministic multi-photo reconciliation guaranteeing zero duplicate student IDs
//! and zero duplicate `(photo_index, face_index)` assignments.

use std::collections::BTreeSet;

#[derive(Debug, Clone, PartialEq)]
pub struct MatchCandidate {
    pub student_id: String,
    pub score: f32,
    pub photo_index: usize,
    pub face_index: usize,
}

/// Returns true iff a candidate passes finite-score, threshold, and non-empty ID checks.
#[inline]
pub fn is_eligible_candidate(score: f32, min_score: f32, student_id: &str) -> bool {
    min_score.is_finite() && score.is_finite() && score >= min_score && !student_id.is_empty()
}

/// Linear-scan greedy uniqueness selector (used for `<= 64` items in production).
fn select_unique_linear<K: Eq + Copy>(keys: &[(K, (usize, usize))]) -> Vec<usize> {
    let mut kept = Vec::with_capacity(keys.len());
    for (idx, &(student_key, face_key)) in keys.iter().enumerate() {
        let duplicate = kept.iter().any(|&prev: &usize| {
            keys[prev].0 == student_key || keys[prev].1 == face_key
        });
        if !duplicate {
            kept.push(idx);
        }
    }
    kept
}

/// BTreeSet-backed greedy uniqueness selector (used for `> 64` items in production).
fn select_unique_btree<K: Ord + Copy>(keys: &[(K, (usize, usize))]) -> Vec<usize> {
    let mut kept = Vec::with_capacity(keys.len());
    let mut seen_students: BTreeSet<K> = BTreeSet::new();
    let mut seen_faces: BTreeSet<(usize, usize)> = BTreeSet::new();
    for (idx, &(student_key, face_key)) in keys.iter().enumerate() {
        if seen_students.contains(&student_key) || seen_faces.contains(&face_key) {
            continue;
        }
        seen_students.insert(student_key);
        seen_faces.insert(face_key);
        kept.push(idx);
    }
    kept
}

/// Pure greedy assignment rule executed by `reconcile_candidates`.
/// Accepts indices in input order iff neither the student key `K` nor the
/// `(photo_index, face_index)` key has already been accepted.
/// Uses an L1-friendly linear scan for small batches (`<= 64`) and `BTreeSet` for larger ones.
pub fn select_unique_indices<K: Ord + Copy>(keys: &[(K, (usize, usize))]) -> Vec<usize> {
    if keys.len() <= 64 {
        select_unique_linear(keys)
    } else {
        select_unique_btree(keys)
    }
}

/// Filters candidates below `min_score` (or non-finite), sorts deterministically by
/// descending score then `(photo_index, face_index, student_id)`, and greedily assigns
/// at most one face per student and at most one student per `(photo_index, face_index)`.
pub fn reconcile_candidates(mut candidates: Vec<MatchCandidate>, min_score: f32) -> Vec<MatchCandidate> {
    if !min_score.is_finite() {
        return Vec::new();
    }
    candidates.retain(|c| is_eligible_candidate(c.score, min_score, &c.student_id));
    candidates.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then_with(|| a.photo_index.cmp(&b.photo_index))
            .then_with(|| a.face_index.cmp(&b.face_index))
            .then_with(|| a.student_id.cmp(&b.student_id))
    });

    let keys: Vec<(&str, (usize, usize))> = candidates
        .iter()
        .map(|c| (c.student_id.as_str(), (c.photo_index, c.face_index)))
        .collect();
    let kept = select_unique_indices(&keys);
    let mut slots: Vec<Option<MatchCandidate>> = candidates.into_iter().map(Some).collect();
    kept.into_iter().filter_map(|i| slots[i].take()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn golden_reconciliation_vectors() {
        let c1 = vec![
            MatchCandidate { student_id: "S01".into(), score: 0.72, photo_index: 0, face_index: 0 },
            MatchCandidate { student_id: "S01".into(), score: 0.88, photo_index: 1, face_index: 2 },
            MatchCandidate { student_id: "S02".into(), score: 0.65, photo_index: 0, face_index: 1 },
        ];
        let out1 = reconcile_candidates(c1, 0.5);
        assert_eq!(out1.len(), 2);
        assert_eq!(out1[0].student_id, "S01");
        assert!((out1[0].score - 0.88).abs() < 1e-6);
        assert_eq!(out1[1].student_id, "S02");

        let c2 = vec![
            MatchCandidate { student_id: "S01".into(), score: 0.41, photo_index: 0, face_index: 0 },
            MatchCandidate { student_id: "S02".into(), score: 0.50, photo_index: 0, face_index: 1 },
        ];
        let out2 = reconcile_candidates(c2, 0.5);
        assert_eq!(out2.len(), 1);
        assert_eq!(out2[0].student_id, "S02");

        let c3 = vec![
            MatchCandidate { student_id: "S01".into(), score: 0.61, photo_index: 0, face_index: 0 },
            MatchCandidate { student_id: "S02".into(), score: 0.79, photo_index: 0, face_index: 0 },
        ];
        let out3 = reconcile_candidates(c3, 0.5);
        assert_eq!(out3.len(), 1);
        assert_eq!(out3[0].student_id, "S02");
    }

    #[test]
    fn linear_and_btree_match_around_64_boundary() {
        for len in [0usize, 1, 2, 62, 63, 64, 65, 66, 128] {
            let keys: Vec<(u16, (usize, usize))> = (0..len)
                .map(|i| (((i * 7) % 31) as u16, ((i / 11), (i * 5) % 29)))
                .collect();
            let lin = select_unique_linear(&keys);
            let bt = select_unique_btree(&keys);
            assert_eq!(lin, bt, "mismatch at len={len}");
            assert_eq!(select_unique_indices(&keys), bt, "dispatch mismatch at len={len}");
        }
    }
}

#[cfg(kani)]
mod kani_proofs {
    use super::*;

    #[kani::proof]
    fn proof_eligibility_rejects_non_finite_or_below_threshold() {
        let score: f32 = kani::any();
        let min_score: f32 = kani::any();
        let empty_id: bool = kani::any();
        let id = if empty_id { "" } else { "S01" };
        if is_eligible_candidate(score, min_score, id) {
            assert!(min_score.is_finite());
            assert!(score.is_finite());
            assert!(score >= min_score);
            assert!(!id.is_empty());
        }
    }

    #[kani::proof]
    #[kani::unwind(6)]
    fn proof_no_duplicate_student_or_face_for_three_candidates() {
        let keys: [(u8, (usize, usize)); 3] = [
            (kani::any(), (kani::any(), kani::any())),
            (kani::any(), (kani::any(), kani::any())),
            (kani::any(), (kani::any(), kani::any())),
        ];
        let kept = select_unique_indices(&keys);
        let mut i = 0;
        while i < kept.len() {
            let mut j = i + 1;
            while j < kept.len() {
                assert_ne!(keys[kept[i]].0, keys[kept[j]].0);
                assert_ne!(keys[kept[i]].1, keys[kept[j]].1);
                j += 1;
            }
            i += 1;
        }
    }
}
