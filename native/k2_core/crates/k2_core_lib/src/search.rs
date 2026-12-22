//! Exact Top-K cosine similarity retrieval with top1-top2 margin calculation.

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
        let mut dot = 0.0_f32;
        for d in 0..dim {
            dot += row[d] * query[d];
        }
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
    Ok((top1_idx, top1, margin))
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
}
