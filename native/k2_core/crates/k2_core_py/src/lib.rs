//! Thin PyO3 wrapper around the pure safe `k2_core_lib` crate.

use k2_core_lib::embedding::validate_unit_embedding;
use k2_core_lib::fusion::fuse_scores;
use k2_core_lib::reconcile::{reconcile_candidates, MatchCandidate};
use k2_core_lib::search::{search_exact_roster, search_exact_roster_batch};
use k2_core_lib::timetable::{find_conflicts, TimetableSlot};
use numpy::{IntoPyArray, PyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[pyfunction]
fn py_validate_unit_embedding(vec: Vec<f32>, expected_dim: usize, norm_tol: f32) -> PyResult<bool> {
    match validate_unit_embedding(&vec, expected_dim, norm_tol) {
        Ok(()) => Ok(true),
        Err(_) => Ok(false),
    }
}

#[pyfunction]
fn py_fuse_scores(score_a: f32, score_b: f32, weight_a: f32, weight_b: f32) -> PyResult<f32> {
    fuse_scores(score_a, score_b, weight_a, weight_b).map_err(PyValueError::new_err)
}

#[pyfunction]
fn py_search_exact_roster(query: Vec<f32>, gallery_flat: Vec<f32>, n: usize, dim: usize) -> PyResult<(usize, f32, f32)> {
    search_exact_roster(&query, &gallery_flat, n, dim).map_err(PyValueError::new_err)
}

/// EXPERIMENTAL ONLY — NOT FOR PRODUCTION (NumPy BLAS remains the production cosine-search baseline).
/// Batched roster search over C-contiguous float32 NumPy arrays with a defensible buffer-ownership contract:
/// - Non-writeable buffers (`flags.writeable == False`): borrowed zero-copy; GIL released via `py.allow_threads`.
/// - Writeable buffers:
///   - `strict_readonly=True`: fails closed with `ValueError`.
///   - `copy_if_writable=True` (default): copies writable buffer(s) into private Rust-owned `Vec<f32>`
///     while holding the GIL, then releases the GIL with zero shared mutable aliasing.
///   - `copy_if_writable=False`: borrows while holding the GIL (never releases GIL on writable memory).
#[pyfunction]
#[pyo3(signature = (queries, gallery, strict_readonly=false, copy_if_writable=true))]
fn py_search_exact_roster_batch_numpy<'py>(
    py: Python<'py>,
    queries: PyReadonlyArray2<'py, f32>,
    gallery: PyReadonlyArray2<'py, f32>,
    strict_readonly: bool,
    copy_if_writable: bool,
) -> PyResult<(Bound<'py, PyArray1<usize>>, Bound<'py, PyArray1<f32>>, Bound<'py, PyArray1<f32>>)> {
    let q_shape = queries.shape();
    let g_shape = gallery.shape();
    let (q_count, q_dim) = (q_shape[0], q_shape[1]);
    let (n, g_dim) = (g_shape[0], g_shape[1]);
    if q_dim != g_dim {
        return Err(PyValueError::new_err("query and gallery embedding dimensions must match"));
    }
    if !queries.is_c_contiguous() {
        return Err(PyValueError::new_err("queries array must be C-contiguous float32"));
    }
    if !gallery.is_c_contiguous() {
        return Err(PyValueError::new_err("gallery array must be C-contiguous float32"));
    }
    let q_writeable: bool = queries.as_any().getattr("flags")?.getattr("writeable")?.extract()?;
    let g_writeable: bool = gallery.as_any().getattr("flags")?.getattr("writeable")?.extract()?;
    let both_immutable = !q_writeable && !g_writeable;
    if strict_readonly && !both_immutable {
        return Err(PyValueError::new_err(
            "strict_readonly=True requires non-writeable NumPy buffers (setflags(write=False)) before releasing the GIL",
        ));
    }
    let q_slice = queries
        .as_slice()
        .map_err(|_| PyValueError::new_err("queries array must be C-contiguous float32"))?;
    let g_slice = gallery
        .as_slice()
        .map_err(|_| PyValueError::new_err("gallery array must be C-contiguous float32"))?;

    let (idx, scores, margins) = if both_immutable {
        py.allow_threads(|| search_exact_roster_batch(q_slice, q_count, g_slice, n, g_dim))
            .map_err(PyValueError::new_err)?
    } else if copy_if_writable {
        let q_owned: Vec<f32> = if q_writeable { q_slice.to_vec() } else { Vec::new() };
        let g_owned: Vec<f32> = if g_writeable { g_slice.to_vec() } else { Vec::new() };
        let q_ref: &[f32] = if q_writeable { &q_owned } else { q_slice };
        let g_ref: &[f32] = if g_writeable { &g_owned } else { g_slice };
        py.allow_threads(|| search_exact_roster_batch(q_ref, q_count, g_ref, n, g_dim))
            .map_err(PyValueError::new_err)?
    } else {
        search_exact_roster_batch(q_slice, q_count, g_slice, n, g_dim).map_err(PyValueError::new_err)?
    };
    Ok((idx.into_pyarray(py), scores.into_pyarray(py), margins.into_pyarray(py)))
}

#[pyfunction]
fn py_reconcile_candidates(
    candidates: Vec<(String, f32, usize, usize)>,
    min_score: f32,
) -> PyResult<Vec<(String, f32, usize, usize)>> {
    let parsed = candidates
        .into_iter()
        .map(|(student_id, score, photo_index, face_index)| MatchCandidate {
            student_id,
            score,
            photo_index,
            face_index,
        })
        .collect();
    let out = reconcile_candidates(parsed, min_score)
        .into_iter()
        .map(|c| (c.student_id, c.score, c.photo_index, c.face_index))
        .collect();
    Ok(out)
}

#[pyfunction]
fn py_find_timetable_conflicts(slots: Vec<(String, u8, u16, u16, String)>) -> PyResult<Vec<(String, String)>> {
    let parsed: Vec<TimetableSlot> = slots
        .into_iter()
        .map(|(slot_id, day, start_min, end_min, resource_id)| TimetableSlot {
            slot_id,
            day,
            start_min,
            end_min,
            resource_id,
        })
        .collect();
    Ok(find_conflicts(&parsed))
}

#[pymodule]
fn k2_core_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(py_validate_unit_embedding, m)?)?;
    m.add_function(wrap_pyfunction!(py_fuse_scores, m)?)?;
    m.add_function(wrap_pyfunction!(py_search_exact_roster, m)?)?;
    m.add_function(wrap_pyfunction!(py_search_exact_roster_batch_numpy, m)?)?;
    m.add_function(wrap_pyfunction!(py_reconcile_candidates, m)?)?;
    m.add_function(wrap_pyfunction!(py_find_timetable_conflicts, m)?)?;
    Ok(())
}
