//! Thin PyO3 wrapper around the pure safe `k2_core_lib` crate.

use k2_core_lib::embedding::validate_unit_embedding;
use k2_core_lib::fusion::fuse_scores;
use k2_core_lib::reconcile::{reconcile_candidates, MatchCandidate};
use k2_core_lib::search::search_exact_roster;
use k2_core_lib::timetable::{find_conflicts, TimetableSlot};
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
    m.add_function(wrap_pyfunction!(py_reconcile_candidates, m)?)?;
    m.add_function(wrap_pyfunction!(py_find_timetable_conflicts, m)?)?;
    Ok(())
}
