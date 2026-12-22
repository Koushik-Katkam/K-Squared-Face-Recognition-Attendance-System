//! Deterministic dual-model cosine score fusion bounded strictly to [-1.0, 1.0].

/// Computes weighted score fusion clamped to `[-1.0, 1.0]`.
/// Fails closed if any input is non-finite or weights sum to zero / are negative.
pub fn fuse_scores(score_a: f32, score_b: f32, weight_a: f32, weight_b: f32) -> Result<f32, &'static str> {
    if !score_a.is_finite() || !score_b.is_finite() || !weight_a.is_finite() || !weight_b.is_finite() {
        return Err("non-finite fusion input");
    }
    if weight_a < 0.0 || weight_b < 0.0 {
        return Err("negative fusion weight");
    }
    let w_sum = (weight_a as f64) + (weight_b as f64);
    if w_sum <= 0.0 {
        return Err("fusion weights must sum to a positive value");
    }
    let fused = ((score_a as f64) * (weight_a as f64) + (score_b as f64) * (weight_b as f64)) / w_sum;
    Ok(fused.clamp(-1.0, 1.0) as f32)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn golden_fusion_vectors() {
        assert!((fuse_scores(0.8, 0.6, 0.65, 0.35).unwrap() - 0.73).abs() < 1e-6);
        assert_eq!(fuse_scores(1.2, 1.1, 0.5, 0.5).unwrap(), 1.0);
        assert_eq!(fuse_scores(-1.5, -1.2, 0.5, 0.5).unwrap(), -1.0);
        assert!((fuse_scores(0.42, 0.58, 0.5, 0.5).unwrap() - 0.5).abs() < 1e-6);
        assert!(fuse_scores(f32::NAN, 0.5, 0.5, 0.5).is_err());
        assert!(fuse_scores(0.5, 0.5, -0.1, 0.5).is_err());
        assert!(fuse_scores(0.5, 0.5, 0.0, 0.0).is_err());
    }
}

#[cfg(kani)]
mod kani_proofs {
    use super::*;

    #[kani::proof]
    fn proof_fuse_scores_always_finite_and_bounded() {
        let sa: f32 = kani::any();
        let sb: f32 = kani::any();
        let wa: f32 = kani::any();
        let wb: f32 = kani::any();
        if let Ok(out) = fuse_scores(sa, sb, wa, wb) {
            assert!(out.is_finite());
            assert!(out >= -1.0 && out <= 1.0);
        }
    }
}
