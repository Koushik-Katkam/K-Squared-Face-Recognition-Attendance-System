//! Strict embedding vector validation (finite, dimension, non-zero, unit L2 norm).

/// Validates that `vec` has length `expected_dim`, contains only finite values,
/// is non-zero, and has L2 norm within `norm_tol` of 1.0.
pub fn validate_unit_embedding(vec: &[f32], expected_dim: usize, norm_tol: f32) -> Result<(), &'static str> {
    if expected_dim == 0 {
        return Err("expected_dim must be positive");
    }
    if norm_tol < 0.0 || !norm_tol.is_finite() {
        return Err("norm_tol must be non-negative and finite");
    }
    if vec.len() != expected_dim {
        return Err("dimension mismatch");
    }
    let mut sq_sum: f64 = 0.0;
    for &v in vec {
        if !v.is_finite() {
            return Err("non-finite embedding element");
        }
        let vd = v as f64;
        sq_sum += vd * vd;
    }
    if sq_sum == 0.0 {
        return Err("zero-norm embedding rejected");
    }
    let norm = sq_sum.sqrt();
    if (norm - 1.0).abs() > (norm_tol as f64) {
        return Err("embedding is not unit L2-normalized");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn golden_embedding_vectors() {
        assert!(validate_unit_embedding(&[0.5, 0.5, 0.5, 0.5], 4, 1e-5).is_ok());
        assert!(validate_unit_embedding(&[1.0, 1.0, 1.0, 1.0], 4, 1e-5).is_err());
        assert!(validate_unit_embedding(&[0.0, 0.0, 0.0, 0.0], 4, 1e-5).is_err());
        assert!(validate_unit_embedding(&[1.0, 0.0, 0.0], 4, 1e-5).is_err());
        assert!(validate_unit_embedding(&[f32::NAN, 0.0, 0.0, 0.0], 4, 1e-5).is_err());
    }
}

#[cfg(kani)]
mod kani_proofs {
    use super::*;

    #[kani::proof]
    fn proof_validate_rejects_wrong_dim_without_panic() {
        let a: f32 = kani::any();
        let b: f32 = kani::any();
        let res = validate_unit_embedding(&[a, b], 4, 1e-5);
        assert!(res.is_err());
    }

    #[kani::proof]
    fn proof_validate_rejects_non_finite() {
        let v: f32 = kani::any();
        kani::assume(!v.is_finite());
        let res = validate_unit_embedding(&[v, 0.0], 2, 1e-5);
        assert!(res.is_err());
    }
}
