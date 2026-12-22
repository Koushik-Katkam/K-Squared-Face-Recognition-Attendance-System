//! Exact Top-K cosine similarity retrieval (single and batched) with top1-top2 margin.

/// Computes dot product with 4-way accumulator unrolling to aid LLVM auto-vectorization
/// while remaining 100% safe Rust (`#![forbid(unsafe_code)]`).
#[inline]
fn dot_f32(a: &[f32], b: &[f32]) -> f32 {
    let len = a.len();
    let chunks = len / 4;
    let mut s0 = 0.0_f32;
    let mut s1 = 0.0_f32;
    let mut s2 = 0.0_f32;
    let mut s3 = 0.0_f32;
    for c in 0..chunks {
        let base = c * 4;
        s0 += a[base] * b[base];
        s1 += a[base + 1] * b[base + 1];
        s2 += a[base + 2] * b[base + 2];
        s3 += a[base + 3] * b[base + 3];
    }
    let mut total = (s0 + s1) + (s2 + s3);
    for d in (chunks * 4)..len {
        total += a[d] * b[d];
    }
    total
}

/// Searches `gallery` (`n` rows of length `dim`, contiguous row-major) for `query` (`dim`).
/// Returns `(top1_index, top1_score, top1_minus_top2_margin)`.
pub fn search_exact_roster(query: &[f32], gallery: &[f32], n: usize, dim: usize) -> Result<(usize, f32, f32), &'static str> {
    if n == 0 || dim == 0 {
        return Err("gallery must be non-empty");
    }
    if query.len() != dim || gallery.len() != n.checked_mul(dim).ok_or("gallery size overflow")? {
        return Err("shape mismatch");
    }
    let mut top1_idx = 0usize;
    let mut top1 = f32::NEG_INFINITY;
    let mut top2 = f32::NEG_INFINITY;

    for i in 0..n {
        let row = &gallery[i * dim..(i + 1) * dim];
        let dot = dot_f32(row, query);
        if !dot.is_finite() {
            return Err("non-finite similarity score");
        }
        if dot > top1 {
            top2 = top1;
            top1 = dot;
            top1_idx = i;
        } else if dot > top2 {
            top2 = dot;
        }
    }
    let margin = if n > 1 { top1 - top2 } else { top1 };
    if !margin.is_finite() {
        return Err("non-finite similarity margin");
    }
    Ok((top1_idx, top1, margin))
}

/// Batched zero-copy-ready exact roster search over contiguous row-major slices:
/// `queries`: `[q_count, dim]`, `gallery`: `[n, dim]`.
/// Returns `(top1_indices, top1_scores, margins)` of length `q_count`.
pub fn search_exact_roster_batch(
    queries: &[f32],
    q_count: usize,
    gallery: &[f32],
    n: usize,
    dim: usize,
) -> Result<(Vec<usize>, Vec<f32>, Vec<f32>), &'static str> {
    if n == 0 || dim == 0 {
        return Err("gallery must be non-empty");
    }
    let expected_g = n.checked_mul(dim).ok_or("gallery size overflow")?;
    if gallery.len() != expected_g {
        return Err("shape mismatch");
    }
    if q_count == 0 {
        if !queries.is_empty() {
            return Err("shape mismatch");
        }
        return Ok((Vec::new(), Vec::new(), Vec::new()));
    }
    let expected_q = q_count.checked_mul(dim).ok_or("query size overflow")?;
    if queries.len() != expected_q {
        return Err("shape mismatch");
    }

    let mut out_idx = Vec::with_capacity(q_count);
    let mut out_score = Vec::with_capacity(q_count);
    let mut out_margin = Vec::with_capacity(q_count);

    for qi in 0..q_count {
        let q = &queries[qi * dim..(qi + 1) * dim];
        let (idx, score, margin) = search_exact_roster(q, gallery, n, dim)?;
        out_idx.push(idx);
        out_score.push(score);
        out_margin.push(margin);
    }
    Ok((out_idx, out_score, out_margin))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_match_and_margin() {
        let q = [1.0_f32, 0.0];
        let g = [0.6_f32, 0.8, 1.0, 0.0, 0.0, 1.0];
        let (idx, score, margin) = search_exact_roster(&q, &g, 3, 2).unwrap();
        assert_eq!(idx, 1);
        assert!((score - 1.0).abs() < 1e-6);
        assert!((margin - 0.4).abs() < 1e-6);
    }

    #[test]
    fn batch_handles_empty_queries_and_matches_single() {
        let g = [0.6_f32, 0.8, 1.0, 0.0, 0.0, 1.0];
        let (empty_i, empty_s, empty_m) = search_exact_roster_batch(&[], 0, &g, 3, 2).unwrap();
        assert!(empty_i.is_empty() && empty_s.is_empty() && empty_m.is_empty());

        let qs = [1.0_f32, 0.0, 0.0, 1.0];
        let (bi, bs, bm) = search_exact_roster_batch(&qs, 2, &g, 3, 2).unwrap();
        assert_eq!(bi, vec![1, 2]);
        assert!((bs[0] - 1.0).abs() < 1e-6);
        assert!((bs[1] - 1.0).abs() < 1e-6);
        assert!((bm[0] - 0.4).abs() < 1e-6);
        assert!((bm[1] - 0.2).abs() < 1e-6);
    }

    #[test]
    fn rejects_empty_gallery_and_non_finite() {
        assert!(search_exact_roster(&[1.0, 0.0], &[], 0, 2).is_err());
        assert!(search_exact_roster(&[f32::NAN, 0.0], &[1.0, 0.0], 1, 2).is_err());
        assert!(search_exact_roster_batch(&[1.0], 1, &[1.0, 0.0], 1, 2).is_err());
        assert!(search_exact_roster_batch(&[], 0, &[], 1, 2).is_err());
        assert!(search_exact_roster_batch(&[], 0, &[1.0], 1, 2).is_err());
    }

    #[test]
    fn rejects_non_finite_similarity_margin_overflow() {
        let g = [f32::MAX, 0.0, -f32::MAX, 0.0];
        assert_eq!(search_exact_roster(&[1.0, 0.0], &g, 2, 2), Err("non-finite similarity margin"));
        assert_eq!(search_exact_roster(&[-1.0, 0.0], &g, 2, 2), Err("non-finite similarity margin"));
        assert_eq!(
            search_exact_roster_batch(&[1.0, 0.0, -1.0, 0.0], 2, &g, 2, 2),
            Err("non-finite similarity margin")
        );
    }
}

#[cfg(kani)]
mod kani_proofs {
    use super::*;

    #[kani::proof]
    fn proof_batch_rejects_malformed_gallery_when_empty_queries() {
        let n: usize = kani::any();
        let dim: usize = kani::any();
        let res = search_exact_roster_batch(&[], 0, &[1.0, 0.0], n, dim);
        if n == 0 || dim == 0 || n.checked_mul(dim) != Some(2) {
            assert!(res.is_err());
        } else {
            assert!(res.is_ok());
        }
    }

    #[kani::proof]
    #[kani::unwind(7)]
    fn proof_search_top1_index_in_bounds_and_margin_non_negative() {
        // Constrain to finite bounded floats so CBMC's strict NaN-on-arithmetic check
        // does not fire inside dot_f32 before search_exact_roster's post-dot is_finite()
        // check (NaN/Inf rejection is covered by unit, proptest, and Hypothesis tests).
        let bound = |v: f32| v.is_finite() && v >= -1e6 && v <= 1e6;
        let q0: f32 = kani::any();
        let q1: f32 = kani::any();
        kani::assume(bound(q0) && bound(q1));
        let g = [
            kani::any::<f32>(), kani::any::<f32>(),
            kani::any::<f32>(), kani::any::<f32>(),
            kani::any::<f32>(), kani::any::<f32>(),
        ];
        for v in g {
            kani::assume(bound(v));
        }
        let (idx, score, margin) = search_exact_roster(&[q0, q1], &g, 3, 2)
            .expect("bounded finite 3x2 dot products cannot be non-finite");
        assert!(idx < 3);
        assert!(score.is_finite());
        assert!(margin.is_finite() && margin >= 0.0);
    }

    #[kani::proof]
    #[kani::unwind(30)]
    fn proof_search_rejects_margin_overflow_over_full_finite_f32() {
        // With q=[1.0, 0.0] and zero second coordinate, dot products equal g0/g1 exactly
        // (no multiplication/addition overflow inside dot_f32), so CBMC symbolically checks
        // the `top1 - top2` margin overflow guard over the ENTIRE finite f32 domain.
        let g0: f32 = kani::any();
        let g1: f32 = kani::any();
        kani::assume(g0.is_finite() && g1.is_finite());
        match search_exact_roster(&[1.0, 0.0], &[g0, 0.0, g1, 0.0], 2, 2) {
            Ok((idx, score, margin)) => {
                assert!(idx < 2);
                assert!(score.is_finite());
                assert!(margin.is_finite() && margin >= 0.0);
            }
            Err(msg) => {
                assert_eq!(msg, "non-finite similarity margin");
                let (top1, top2) = if g1 > g0 { (g1, g0) } else { (g0, g1) };
                assert!(!(top1 - top2).is_finite());
            }
        }
    }
}
