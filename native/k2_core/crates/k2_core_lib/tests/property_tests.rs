//! Property-based tests for k2_core_lib: empty inputs, duplicates, malformed values,
//! and exact equivalence across the 64-element reconciliation boundary.

use std::collections::BTreeSet;

use k2_core_lib::embedding::validate_unit_embedding;
use k2_core_lib::fusion::fuse_scores;
use k2_core_lib::reconcile::{reconcile_candidates, select_unique_indices, MatchCandidate};
use k2_core_lib::search::{search_exact_roster, search_exact_roster_batch};
use k2_core_lib::timetable::{find_conflicts, slots_overlap, TimetableSlot};
use proptest::prelude::*;

fn reference_unique<K: Ord + Copy>(keys: &[(K, (usize, usize))]) -> Vec<usize> {
    let mut seen_s = BTreeSet::new();
    let mut seen_f = BTreeSet::new();
    let mut out = Vec::new();
    for (i, &(s, f)) in keys.iter().enumerate() {
        if seen_s.insert(s) {
            if seen_f.insert(f) {
                out.push(i);
            } else {
                seen_s.remove(&s);
            }
        }
    }
    out
}

fn any_weird_f32() -> impl Strategy<Value = f32> {
    prop_oneof![
        -2.0f32..2.0f32,
        Just(f32::NAN),
        Just(f32::INFINITY),
        Just(f32::NEG_INFINITY),
        Just(0.0f32),
        Just(-0.0f32),
        Just(f32::MIN_POSITIVE),
    ]
}

#[test]
fn empty_and_malformed_inputs_fail_closed_or_return_empty() {
    assert!(reconcile_candidates(vec![], 0.5).is_empty());
    assert!(select_unique_indices::<u8>(&[]).is_empty());
    assert!(find_conflicts(&[]).is_empty());
    assert!(validate_unit_embedding(&[], 0, 1e-5).is_err());
    assert!(validate_unit_embedding(&[], 4, 1e-5).is_err());
    assert!(validate_unit_embedding(&[1.0, 0.0], 2, f32::NAN).is_err());
    assert!(validate_unit_embedding(&[1.0, 0.0], 2, -0.1).is_err());
    assert!(validate_unit_embedding(&[0.0, 0.0], 2, 1e-5).is_err());
    assert!(search_exact_roster(&[], &[], 0, 0).is_err());
    assert!(search_exact_roster_batch(&[], 0, &[], 0, 4).is_err());
    assert!(search_exact_roster_batch(&[], 0, &[], 1, 2).is_err());
    assert!(search_exact_roster_batch(&[], 0, &[1.0], 1, 2).is_err());

    let malformed_cands = vec![
        MatchCandidate { student_id: "".into(), score: 0.99, photo_index: 0, face_index: 0 },
        MatchCandidate { student_id: "S1".into(), score: f32::NAN, photo_index: 0, face_index: 1 },
        MatchCandidate { student_id: "S2".into(), score: f32::INFINITY, photo_index: 0, face_index: 2 },
        MatchCandidate { student_id: "S3".into(), score: f32::NEG_INFINITY, photo_index: 0, face_index: 3 },
    ];
    assert!(reconcile_candidates(malformed_cands.clone(), 0.1).is_empty());
    assert!(reconcile_candidates(malformed_cands, f32::NAN).is_empty());
    assert!(reconcile_candidates(
        vec![MatchCandidate { student_id: "S1".into(), score: 0.9, photo_index: 0, face_index: 0 }],
        f32::INFINITY,
    )
    .is_empty());

    let dup_cands = vec![
        MatchCandidate { student_id: "S1".into(), score: 0.85, photo_index: 0, face_index: 0 },
        MatchCandidate { student_id: "S1".into(), score: 0.85, photo_index: 0, face_index: 0 },
        MatchCandidate { student_id: "S1".into(), score: 0.85, photo_index: 0, face_index: 0 },
    ];
    assert_eq!(reconcile_candidates(dup_cands, 0.5).len(), 1);

    let inverted = TimetableSlot { slot_id: "X".into(), day: 1, start_min: 600, end_min: 600, resource_id: "R1".into() };
    let normal = TimetableSlot { slot_id: "Y".into(), day: 1, start_min: 590, end_min: 610, resource_id: "R1".into() };
    assert!(!slots_overlap(&inverted, &normal));
    assert!(find_conflicts(&[inverted, normal]).is_empty());
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(250))]

    #[test]
    fn prop_fusion_finite_bounded_or_rejected(
        sa in any_weird_f32(),
        sb in any_weird_f32(),
        wa in any_weird_f32(),
        wb in any_weird_f32(),
    ) {
        if let Ok(out) = fuse_scores(sa, sb, wa, wb) {
            prop_assert!(out.is_finite());
            prop_assert!((-1.0..=1.0).contains(&out));
        }
    }

    #[test]
    fn prop_select_unique_matches_reference_across_64_boundary(
        keys in prop::collection::vec((0u16..24, (0usize..4, 0usize..20)), 0..=140)
    ) {
        let got = select_unique_indices(&keys);
        let expected = reference_unique(&keys);
        prop_assert_eq!(&got, &expected);

        let mut s_seen = BTreeSet::new();
        let mut f_seen = BTreeSet::new();
        for idx in got {
            prop_assert!(s_seen.insert(keys[idx].0));
            prop_assert!(f_seen.insert(keys[idx].1));
        }
    }

    #[test]
    fn prop_reconcile_exact_64_boundary_invariants(
        raw in prop::collection::vec((0u16..30, any_weird_f32(), 0usize..5, 0usize..15), 60..=70),
        min_score in any_weird_f32(),
    ) {
        let cands: Vec<MatchCandidate> = raw
            .into_iter()
            .map(|(sid, score, p, f)| MatchCandidate {
                student_id: if sid == 0 { String::new() } else { format!("S{sid:02}") },
                score,
                photo_index: p,
                face_index: f,
            })
            .collect();
        let mut reversed = cands.clone();
        reversed.reverse();

        let out_a = reconcile_candidates(cands, min_score);
        let out_b = reconcile_candidates(reversed, min_score);
        prop_assert_eq!(&out_a, &out_b);

        let mut seen_s = BTreeSet::new();
        let mut seen_f = BTreeSet::new();
        for c in &out_a {
            prop_assert!(min_score.is_finite());
            prop_assert!(c.score.is_finite() && c.score >= min_score);
            prop_assert!(!c.student_id.is_empty());
            prop_assert!(seen_s.insert(c.student_id.clone()));
            prop_assert!(seen_f.insert((c.photo_index, c.face_index)));
        }
    }

    #[test]
    fn prop_timetable_overlap_symmetric_and_irreflexive_for_empty(
        day_a in 0u8..3,
        day_b in 0u8..3,
        s1 in 0u16..1440,
        e1 in 0u16..1440,
        s2 in 0u16..1440,
        e2 in 0u16..1440,
        same_room in any::<bool>(),
    ) {
        let a = TimetableSlot { slot_id: "A".into(), day: day_a, start_min: s1, end_min: e1, resource_id: "R1".into() };
        let b = TimetableSlot {
            slot_id: "B".into(),
            day: day_b,
            start_min: s2,
            end_min: e2,
            resource_id: if same_room { "R1" } else { "R2" }.into(),
        };
        prop_assert_eq!(slots_overlap(&a, &b), slots_overlap(&b, &a));
        if s1 >= e1 || s2 >= e2 || day_a != day_b || !same_room {
            prop_assert!(!slots_overlap(&a, &b));
        }
    }

    #[test]
    fn prop_search_batch_matches_single_and_enforces_invariants(
        q_count in 0usize..=6,
        n in 1usize..=8,
        dim in 1usize..=16,
        q_vals in prop::collection::vec(-2.0f32..2.0f32, 0..=96),
        g_vals in prop::collection::vec(-2.0f32..2.0f32, 1..=128),
    ) {
        let q_len = q_count * dim;
        let g_len = n * dim;
        if q_vals.len() < q_len || g_vals.len() < g_len {
            return Ok(());
        }
        let queries = &q_vals[..q_len];
        let gallery = &g_vals[..g_len];

        let (b_idx, b_scores, b_margins) = search_exact_roster_batch(queries, q_count, gallery, n, dim).unwrap();
        prop_assert_eq!(b_idx.len(), q_count);
        prop_assert_eq!(b_scores.len(), q_count);
        prop_assert_eq!(b_margins.len(), q_count);

        for r in 0..q_count {
            let row = &queries[r * dim..(r + 1) * dim];
            let (s_idx, s_score, s_margin) = search_exact_roster(row, gallery, n, dim).unwrap();
            prop_assert_eq!(b_idx[r], s_idx);
            prop_assert_eq!(b_scores[r].to_bits(), s_score.to_bits());
            prop_assert_eq!(b_margins[r].to_bits(), s_margin.to_bits());
            prop_assert!(b_idx[r] < n);
            prop_assert!(b_scores[r].is_finite());
            prop_assert!(b_margins[r].is_finite());
            if n >= 2 {
                prop_assert!(b_margins[r] >= 0.0);
            }
        }
    }

    #[test]
    fn prop_search_extreme_finite_values_never_return_non_finite_margin(
        g0 in prop_oneof![Just(f32::MAX), Just(-f32::MAX), Just(f32::MAX * 0.5), Just(-f32::MAX * 0.5), -1e38f32..1e38f32],
        g1 in prop_oneof![Just(f32::MAX), Just(-f32::MAX), Just(f32::MAX * 0.5), Just(-f32::MAX * 0.5), -1e38f32..1e38f32],
    ) {
        let g = [g0, 0.0, g1, 0.0];
        if let Ok((idx, score, margin)) = search_exact_roster(&[1.0, 0.0], &g, 2, 2) {
            prop_assert!(idx < 2);
            prop_assert!(score.is_finite());
            prop_assert!(margin.is_finite());
            prop_assert!(margin >= 0.0);
        }
        if let Ok((bi, bs, bm)) = search_exact_roster_batch(&[1.0, 0.0], 1, &g, 2, 2) {
            prop_assert_eq!(bi.len(), 1);
            prop_assert!(bi[0] < 2 && bs[0].is_finite() && bm[0].is_finite() && bm[0] >= 0.0);
        }
    }

    #[test]
    fn prop_search_batch_empty_queries_rejects_bad_gallery_shape(
        n in 0usize..=8,
        dim in 0usize..=8,
        g_len in 0usize..=16,
    ) {
        let gallery = vec![1.0f32; g_len];
        let res = search_exact_roster_batch(&[], 0, &gallery, n, dim);
        if n == 0 || dim == 0 || n.checked_mul(dim) != Some(g_len) {
            prop_assert!(res.is_err());
        } else {
            prop_assert_eq!(res.unwrap(), (Vec::new(), Vec::new(), Vec::new()));
        }
    }
}
